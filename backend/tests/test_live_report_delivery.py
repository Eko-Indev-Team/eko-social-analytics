"""P2-3 scheduled delivery of saved live reports (``live_report_delivery``): one run and one delivery per period,
P2-2 e-mail rules (switch, SMTP, opt-in, live workspaces), demo workspaces skipped, tenant isolation, bounded failure.
Synthetic data only; no e-mail leaves the process (no sender is called) and Meta is never called."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import Notification, NotificationDelivery, NotificationPreference, Report, ReportRun, Workspace
from app.services import live_report_delivery, report_notifications, reports_live

from .conftest import DEV_WORKSPACE, make_settings
from .test_dashboard_accuracy import _fb_day, _page
from .test_isolation import OTHER, other_workspace  # noqa: F401 — fixture
from .test_live_data_isolation import OWNER_MEMBER, make_live
from .test_live_reports_migration import live_report as live_report_row

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

NOW = datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)  # Monday 11:30 IST: the week of 14–20 Dec (2026-W51) has ended
SAVED = datetime(2026, 12, 1, tzinfo=timezone.utc)


def factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


def add_live(connection, report_id: str, *, workspace_id: str = DEV_WORKSPACE, schedule: str = "weekly",
             created_at: datetime = SAVED, recipients: list[str] | None = None) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(live_report_row(report_id, workspace_id=workspace_id, code=f"#{report_id}", schedule=schedule,
                              recipients=recipients or [], created_at=created_at))
        s.commit()


def runs(connection, report_id: str) -> list[ReportRun]:
    with Session(bind=connection) as s:
        return list(s.scalars(select(ReportRun).where(ReportRun.report_id == report_id).order_by(ReportRun.created_at)))


def received(connection, member_id: str, report_id: str) -> list[Notification]:
    with Session(bind=connection) as s:
        return list(s.scalars(select(Notification).where(Notification.recipient_member_id == member_id,
                                                         Notification.event_key.like(f"report.delivery:{report_id}:%"))))


def deliveries(connection) -> list[NotificationDelivery]:
    with Session(bind=connection) as s:
        return list(s.scalars(select(NotificationDelivery)))


def tick(connection, settings=None, now: datetime = NOW) -> dict:
    return live_report_delivery.run(factory(connection), settings, now=now)


def opt_in(connection, member_id: str = OWNER_MEMBER) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.merge(NotificationPreference(member_id=member_id, workspace_id=DEV_WORKSPACE, categories={}, email_enabled=True))
        s.commit()


def email_settings(db_url: str):
    return make_settings(db_url, notifications_email_enabled=True, smtp_host="smtp.invalid.test", smtp_from="NADIA <no-reply@invalid.test>")


def test_one_run_and_one_delivery_per_period_even_when_ticked_again(connection):
    make_live(connection)
    add_live(connection, "rep_w")
    first = tick(connection)
    assert (first["scheduled"], first["generated"], first["delivered"]) == (1, 1, 1)
    [run] = runs(connection, "rep_w")
    assert (run.trigger, run.period_key, run.period_from, run.period_to) == ("schedule", "2026-W51", date(2026, 12, 14), date(2026, 12, 20))
    assert run.status == "no_data" and run.notified_at is not None  # nothing synced: honest no_data, not ready
    [note] = received(connection, OWNER_MEMBER, "rep_w")
    assert "no synced data" in note.title and note.category == "reports" and f"run={run.id}" in note.href
    again = tick(connection)
    assert (again["scheduled"], again["generated"], again["delivered"]) == (0, 0, 0)
    assert len(runs(connection, "rep_w")) == 1 and len(received(connection, OWNER_MEMBER, "rep_w")) == 1


def test_ready_delivery_carries_the_stored_headline_figures_and_emails_only_opted_in_members(connection, db_url):
    make_live(connection)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        _page(s, "fbp_del", "Synthetic Page")
        for i in range(7):
            _fb_day(s, "fbp_del", date(2026, 12, 14) + timedelta(days=i), engagements=10, reach=5)
        _fb_day(s, "fbp_del", date(2026, 12, 13), engagements=999)  # outside the week
        s.commit()
    add_live(connection, "rep_ready")
    tick(connection, settings=make_settings(db_url))  # e-mail switched off
    [run] = runs(connection, "rep_ready")
    assert run.status == "ready"
    fb = next(o for o in run.figures["organic"] if o["platform"] == "facebook")
    assert fb["interactions"]["value"] == 70
    [note] = received(connection, OWNER_MEMBER, "rep_ready")
    assert note.title.startswith("Report ready") and "interactions 70" in note.body and "2026-12-14 to 2026-12-20" in note.body
    assert deliveries(connection) == []  # e-mail off: in-app only

    add_live(connection, "rep_mail_nosmtp")
    tick(connection, settings=make_settings(db_url, notifications_email_enabled=True), now=NOW + timedelta(minutes=15))
    assert deliveries(connection) == []  # switched on but no SMTP configured
    add_live(connection, "rep_mail_optout")
    tick(connection, settings=email_settings(db_url), now=NOW + timedelta(minutes=30))
    assert deliveries(connection) == []  # SMTP configured, member has not opted in
    opt_in(connection)
    add_live(connection, "rep_mail_on")
    tick(connection, settings=email_settings(db_url), now=NOW + timedelta(minutes=45))
    [mail] = deliveries(connection)
    assert mail.status == "pending" and mail.channel == "email" and mail.attempts == 0  # queued for the bounded outbox
    tick(connection, settings=email_settings(db_url), now=NOW + timedelta(hours=1))
    assert len(deliveries(connection)) == 1  # never a second e-mail for the same period


def test_listed_recipients_only(connection):
    make_live(connection)
    with Session(bind=connection) as s:
        from app.models import TeamMember
        email = s.scalar(select(TeamMember.email).where(TeamMember.id == OWNER_MEMBER))
    add_live(connection, "rep_listed", recipients=[email])
    tick(connection)
    with Session(bind=connection) as s:
        who = set(s.scalars(select(Notification.recipient_member_id).where(Notification.event_key.like("report.delivery:rep_listed:%"))))
    assert who == {OWNER_MEMBER}


def test_demonstration_workspaces_are_never_generated_or_delivered(connection):
    add_live(connection, "rep_demo_ws")  # the dev workspace is a demonstration workspace here
    out = tick(connection)
    assert out["workspaces"] == 0 or out["scheduled"] == 0
    assert runs(connection, "rep_demo_ws") == [] and received(connection, OWNER_MEMBER, "rep_demo_ws") == []


def test_each_workspace_gets_only_its_own_runs_and_notifications(connection, other_workspace):  # noqa: F811
    make_live(connection)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(Workspace).where(Workspace.id == OTHER).values(is_demo=False))
        s.commit()
    add_live(connection, "rep_mine")
    add_live(connection, "rep_theirs", workspace_id=OTHER)
    tick(connection)
    assert [r.workspace_id for r in runs(connection, "rep_mine")] == [DEV_WORKSPACE]
    assert [r.workspace_id for r in runs(connection, "rep_theirs")] == [OTHER]
    assert received(connection, OWNER_MEMBER, "rep_theirs") == []
    assert [n.workspace_id for n in received(connection, "mem-bob", "rep_theirs")] == [OTHER]
    assert received(connection, "mem-bob", "rep_mine") == []


def test_a_period_that_ended_before_the_report_was_saved_is_not_backfilled(connection):
    make_live(connection)
    add_live(connection, "rep_new", created_at=datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc))
    add_live(connection, "rep_monthly", schedule="monthly", created_at=datetime(2026, 11, 15, tzinfo=timezone.utc))
    add_live(connection, "rep_monthly_late", schedule="monthly")  # saved 1 Dec: November had already ended
    tick(connection)
    assert runs(connection, "rep_new") == []
    [m] = runs(connection, "rep_monthly")
    assert (m.period_key, m.period_from, m.period_to) == ("2026-11", date(2026, 11, 1), date(2026, 11, 30))
    assert runs(connection, "rep_monthly_late") == []


def test_failures_are_retried_a_bounded_number_of_times_then_reported_once(connection, monkeypatch):
    make_live(connection)
    add_live(connection, "rep_fail")
    monkeypatch.setattr(reports_live, "live_report", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    for i in range(5):
        tick(connection, now=NOW + timedelta(minutes=15 * i))
    [run] = runs(connection, "rep_fail")
    assert (run.status, run.attempts, run.figures) == ("failed", 3, None)
    [note] = received(connection, OWNER_MEMBER, "rep_fail")
    assert note.title.startswith("Report could not be generated") and str(getattr(note.priority, "value", note.priority)) == "high" and "boom" not in note.body


def test_sample_reports_are_left_to_the_p2_2_notice_and_live_reports_are_not_announced_twice(connection):
    make_live(connection)
    add_live(connection, "rep_live_only")
    out = report_notifications.run(factory(connection), now=NOW)
    assert out["reports"] == 0 and received(connection, OWNER_MEMBER, "rep_live_only") == []
    with Session(bind=connection) as s:
        sample_weekly = s.scalars(select(Report.id).where(Report.source == "sample", Report.schedule == "weekly")).all()
    tick(connection)
    with Session(bind=connection) as s:
        assert s.scalar(select(ReportRun.id).where(ReportRun.report_id.in_(sample_weekly or ["-"]))) is None
