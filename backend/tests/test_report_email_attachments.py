"""P2-3 + P2-2: report delivery e-mails carry the run's stored figures as CSV/XLSX, within every e-mail safeguard.

No real e-mail is sent: the SMTP sender is a fake that records what it was asked to send (or raises like a refusing
server). "Sent" and the attachment record are only ever written after that sender returned (= SMTP acceptance)."""

from __future__ import annotations

import csv
import hashlib
import io
import smtplib
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import NotificationDelivery, Report, ReportRun, TeamMember
from app.services import live_report_delivery, mailer, notifications, saved_live_reports
from app.services.mailer import Attachment, AttachmentRejected, check_attachments

from .conftest import DEV_WORKSPACE, make_settings
from .test_dashboard_accuracy import _fb_day, _page
from .test_isolation import OTHER, other_workspace  # noqa: F401 — fixture
from .test_live_data_isolation import OWNER_MEMBER, make_live
from .test_live_report_delivery import NOW, deliveries, email_settings, factory, opt_in, runs, tick
from .test_live_reports_migration import live_report as live_report_row

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


class FakeSMTP:
    """Stands in for mailer.send_email. ``fail`` = how many calls raise before one is accepted."""

    def __init__(self, fail: int = 0):
        self.fail, self.calls, self.accepted = fail, [], []

    def __call__(self, settings, *, to, subject, text, html_body=None, raise_errors=False, attachments=None):
        self.calls.append({"to": to, "subject": subject, "text": text, "attachments": list(attachments or [])})
        if attachments:
            check_attachments(attachments, settings.report_attachment_max_bytes)  # the real sender's check
        if self.fail:
            self.fail -= 1
            raise smtplib.SMTPServerDisconnected("refused")
        self.accepted.append(self.calls[-1])
        return True


def _seed_week(connection) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        _page(s, "fbp_att", "Synthetic Page")
        for i in range(7):
            _fb_day(s, "fbp_att", date(2026, 12, 14) + timedelta(days=i), engagements=10, impressions=20)
        s.commit()


def _queued(connection, db_url, *, fmt: str | None = "both", recipients: list[str] | None = None, report_id: str = "rep_att"):
    """A ready scheduled run whose e-mail to the (opted-in) owner is queued in the outbox."""
    make_live(connection)
    _seed_week(connection)
    opt_in(connection)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(live_report_row(report_id, code=f"#{report_id}", schedule="weekly", attachment_format=fmt,
                              recipients=recipients or [], created_at=NOW - timedelta(days=20)))
        s.commit()
    settings = email_settings(db_url)
    tick(connection, settings=settings)
    [run] = runs(connection, report_id)
    [mail] = deliveries(connection)
    assert run.status == "ready" and run.figures_sha256 and mail.status == "pending"
    return run, settings


def _send(connection, settings, sender, *, minutes: int = 1) -> dict:
    return notifications.deliver_due_emails(factory(connection), settings, sender=sender, now=NOW + timedelta(minutes=minutes))


def _expected_files(connection, run: ReportRun) -> tuple[str, bytes]:
    with Session(bind=connection) as s:
        bind_workspace(s, DEV_WORKSPACE)
        csv_text, _ = saved_live_reports.run_csv(s, run.report_id, run.id)
        xlsx, _ = saved_live_reports.run_xlsx(s, run.report_id, run.id)
    return csv_text, xlsx


def test_accepted_email_carries_the_stored_run_as_csv_and_xlsx(connection, db_url):
    run, settings = _queued(connection, db_url)
    smtp = FakeSMTP()
    assert _send(connection, settings, smtp) == {"sent": 1}
    [call] = smtp.accepted
    names = [a.filename for a in call["attachments"]]
    assert names[0].endswith("-2026-12-14-2026-12-20.csv") and names[1] == names[0].removesuffix(".csv") + ".xlsx"
    by_type = {a.content_type: a for a in call["attachments"]}
    csv_text, xlsx = _expected_files(connection, run)
    assert by_type["text/csv"].data.decode("utf-8") == csv_text  # the stored figures, exactly the download
    sheet = load_workbook(io.BytesIO(by_type[mailer.XLSX_TYPE].data))["Report"]
    assert [["" if v is None else str(v) for v in r] for r in sheet.iter_rows(values_only=True)] == list(csv.reader(io.StringIO(csv_text)))
    assert "Attached: " in call["text"] and "interactions 70" in call["text"]
    [mail] = deliveries(connection)
    assert mail.status == "sent" and mail.attachment_note is None
    assert mail.attachments == [{"name": a.filename, "bytes": len(a.data), "sha256": hashlib.sha256(a.data).hexdigest()}
                                for a in call["attachments"]]
    with Session(bind=connection) as s:  # the run page reports only what the server accepted
        bind_workspace(s, DEV_WORKSPACE)
        email = saved_live_reports.run_email(s, run.id)
    assert (email.sent, email.attachments_sent, email.pending, email.failed) == (1, 1, 0, 0)


@pytest.mark.parametrize("fmt, types", [("csv", ["text/csv"]), ("xlsx", [mailer.XLSX_TYPE]), (None, [])])
def test_only_the_chosen_format_is_attached(connection, db_url, fmt, types):
    _, settings = _queued(connection, db_url, fmt=fmt)
    smtp = FakeSMTP()
    _send(connection, settings, smtp)
    assert [a.content_type for a in smtp.accepted[0]["attachments"]] == types
    assert ("Attached: " in smtp.accepted[0]["text"]) is bool(types)
    recorded = deliveries(connection)[0].attachments
    assert [a["name"].rsplit(".", 1)[1] for a in recorded or []] == [{"text/csv": "csv"}.get(t, "xlsx") for t in types]
    assert recorded is None or all(a["bytes"] > 0 and len(a["sha256"]) == 64 for a in recorded)


def test_refused_sends_record_no_attachment_retry_identically_and_stop_at_the_limit(connection, db_url):
    run, settings = _queued(connection, db_url)
    smtp = FakeSMTP(fail=1)
    assert _send(connection, settings, smtp) == {"pending": 1}
    [mail] = deliveries(connection)
    assert (mail.status, mail.attempts, mail.attachments, mail.sent_at, mail.last_error) == ("pending", 1, None, None, "SMTPServerDisconnected")
    assert _send(connection, settings, smtp, minutes=5) == {"sent": 1}  # after the 1 min backoff
    first, second = smtp.calls
    assert [a.data for a in first["attachments"]][0] == [a.data for a in second["attachments"]][0]  # same stored CSV
    assert hashlib.sha256(second["attachments"][1].data).hexdigest() == deliveries(connection)[0].attachments[1]["sha256"]
    assert _send(connection, settings, smtp, minutes=60) == {}  # never sent again
    assert len(smtp.accepted) == 1


def test_a_send_that_always_fails_ends_failed_after_the_bounded_attempts(connection, db_url):
    _, settings = _queued(connection, db_url)
    settings = settings.model_copy(update={"notifications_email_max_attempts": 2})
    smtp = FakeSMTP(fail=99)
    _send(connection, settings, smtp)
    _send(connection, settings, smtp, minutes=5)
    _send(connection, settings, smtp, minutes=60)
    [mail] = deliveries(connection)
    assert (mail.status, mail.attempts, mail.attachments, mail.sent_at) == ("failed", 2, None, None)
    assert len(smtp.calls) == 2 and smtp.accepted == []


def test_smtp_gone_or_email_switched_off_at_send_time_sends_nothing(connection, db_url):
    _, settings = _queued(connection, db_url)
    smtp = FakeSMTP()
    _send(connection, make_settings(db_url, notifications_email_enabled=True), smtp)  # SMTP no longer configured
    [mail] = deliveries(connection)
    assert smtp.calls == [] and mail.status == "failed" and mail.attachments is None and mail.sent_at is None


def test_files_over_the_size_limit_are_left_out_and_the_email_says_so(connection, db_url):
    _, settings = _queued(connection, db_url)
    smtp = FakeSMTP()
    _send(connection, settings.model_copy(update={"report_attachment_max_bytes": 1000}), smtp)
    [call] = smtp.accepted
    assert call["attachments"] == [] and "too large to attach" in call["text"]
    [mail] = deliveries(connection)
    assert mail.status == "sent" and mail.attachments is None and mail.attachment_note == "too_large"


def test_stored_figures_are_immutable_and_a_mismatch_is_never_attached(connection, db_url):
    run, settings = _queued(connection, db_url)
    with pytest.raises(DBAPIError, match="immutable"):
        with connection.begin_nested():
            connection.execute(text("UPDATE report_runs SET figures = '{}'::jsonb WHERE id = :i"), {"i": run.id})
    with pytest.raises(DBAPIError, match="immutable"):
        with connection.begin_nested():
            connection.execute(text("UPDATE report_runs SET figures_sha256 = repeat('0', 64) WHERE id = :i"), {"i": run.id})
    with connection.begin_nested():  # other columns stay writable
        connection.execute(text("UPDATE report_runs SET error = NULL WHERE id = :i"), {"i": run.id})
    # Tampering past the trigger (it is disabled here only to simulate it): the e-mail goes without files.
    connection.execute(text("ALTER TABLE report_runs DISABLE TRIGGER trg_report_runs_figures_immutable"))
    connection.execute(text("UPDATE report_runs SET figures = jsonb_set(figures, '{note}', '\"x\"') WHERE id = :i"), {"i": run.id})
    connection.execute(text("ALTER TABLE report_runs ENABLE TRIGGER trg_report_runs_figures_immutable"))
    smtp = FakeSMTP()
    _send(connection, settings, smtp)
    [call] = smtp.accepted
    assert call["attachments"] == [] and "could not be attached" in call["text"]
    assert deliveries(connection)[0].attachment_note == "figures_changed"


def test_a_member_removed_from_the_report_gets_no_email(connection, db_url):
    with Session(bind=connection) as s:
        owner_email = s.scalar(select(TeamMember.email).where(TeamMember.id == OWNER_MEMBER))
        other = s.scalars(select(TeamMember).where(TeamMember.workspace_id == DEV_WORKSPACE, TeamMember.id != OWNER_MEMBER,
                                                   TeamMember.status == "active", TeamMember.email.is_not(None))).first()
    run, settings = _queued(connection, db_url, recipients=[owner_email])
    make_live(connection, real_members=(OWNER_MEMBER, other.id))
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(Report).where(Report.id == "rep_att").values(recipients=[other.email]))
        s.commit()
    smtp = FakeSMTP()
    _send(connection, settings, smtp)
    [mail] = deliveries(connection)
    assert smtp.calls == [] and (mail.status, mail.last_error) == ("failed", "recipient_removed")


def test_a_run_of_another_workspace_is_never_attached(connection, db_url, other_workspace):  # noqa: F811
    run, settings = _queued(connection, db_url)
    with Session(bind=connection) as s:
        bind_workspace(s, OTHER)
        member = SimpleNamespace(id=OWNER_MEMBER, email="x@example.com")
        forged = SimpleNamespace(entity_id=run.id, workspace_id=OTHER)
        files, note, extra, stop = live_report_delivery.email_attachments(s, settings, forged, member)
    assert (files, stop) == ([], "report_unavailable")


def test_attachment_checks_refuse_before_anything_is_sent(db_url):
    ok = Attachment("nadia-live-001-2026-12-14-2026-12-20.csv", "text/csv", b"a,b\n")
    check_attachments([ok], 64 * 1024)
    for bad, reason in [([Attachment("../etc.csv", "text/csv", b"x")], "unsafe_name"),
                        ([Attachment("a b.csv", "text/csv", b"x")], "unsafe_name"),
                        ([Attachment("x.html", "text/html", b"x")], "type_not_allowed"),
                        ([Attachment("x.csv", "text/csv", b"")], "empty"),
                        ([ok] * 5, "too_many"),
                        ([Attachment("x.csv", "text/csv", b"x" * 70_000)], "too_large")]:
        with pytest.raises(AttachmentRejected, match=reason):
            check_attachments(bad, 64 * 1024)
    settings = email_settings(db_url)
    big = Attachment("x.csv", "text/csv", b"x" * (settings.report_attachment_max_bytes + 1))
    assert mailer.send_email(settings, to="x@example.com", subject="s", text="t", attachments=[big]) is False  # no connection made


def test_a_sample_report_cannot_have_attachments(connection):
    with pytest.raises(IntegrityError):
        with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
            sample = s.scalars(select(Report).where(Report.source == "sample")).first()
            sample.attachment_format = "csv"
            s.commit()


def test_migration_backfills_digests_and_round_trips_without_losing_runs(engine, db_url):
    """Committed data: downgrade to c4e6a8b0d2f5 keeps runs and figures; upgrade backfills the same digest."""
    from alembic import command

    from .conftest import alembic_config
    cfg = alembic_config(db_url)
    figures = {"status": "ready", "organic": [], "note": "ä"}
    with Session(engine) as s, s.begin():
        s.add(live_report_row("rep_mig_att", code="#MIG-ATT", attachment_format="both"))
        s.flush()
        s.add(ReportRun(id="run_mig_att", workspace_id=DEV_WORKSPACE, report_id="rep_mig_att", trigger="manual",
                        period_from=date(2026, 12, 1), period_to=date(2026, 12, 7), status="ready", figures=figures,
                        figures_sha256=saved_live_reports.figures_digest(figures)))
    try:
        command.downgrade(cfg, "c4e6a8b0d2f5")
        with engine.connect() as c:
            assert c.execute(text("SELECT figures FROM report_runs WHERE id = 'run_mig_att'")).scalar() == figures
            cols = set(c.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'report_runs'")).scalars())
            assert "figures_sha256" not in cols
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            digest = c.execute(text("SELECT figures_sha256 FROM report_runs WHERE id = 'run_mig_att'")).scalar()
            fmt = c.execute(text("SELECT attachment_format FROM reports WHERE id = 'rep_mig_att'")).scalar()
        assert digest == saved_live_reports.figures_digest(figures) and fmt is None  # choices are not restored
    finally:
        with Session(engine) as s, s.begin():
            s.execute(text("DELETE FROM reports WHERE id = 'rep_mig_att'"))
