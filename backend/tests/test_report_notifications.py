"""P2-2 producer: scheduled-report period notifications are idempotent, tenant-isolated and retried safely.

Synthetic data only; no e-mail leaves the process and Meta is never called.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import InstagramAccount, Notification, Report, TeamMember, Workspace
from app.services import notifications, report_notifications
from app.services.report_notifications import last_complete_period

from .conftest import DEV_WORKSPACE
from .test_isolation import OTHER, other_workspace  # noqa: F401  (second-tenant fixture)
from .test_live_data_isolation import OWNER_MEMBER, make_live

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

NOW = datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)  # Monday 11:30 IST: the week of 14–20 Dec has ended


def factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


def add_report(connection, workspace_id: str, report_id: str, *, schedule: str = "weekly", recipients: list[str] | None = None,
               status: str = "ready", generated_at: datetime = datetime(2026, 12, 1, tzinfo=timezone.utc)) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        account = s.scalar(select(InstagramAccount.id).where(InstagramAccount.workspace_id == workspace_id).limit(1))
        s.add(Report(id=report_id, workspace_id=workspace_id, code=f"#{report_id}", title=f"Report {report_id}", type="audience", scope="account",
                     account_id=account, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), metrics=["views"], sections=["summary"],
                     compare_baseline=False, formats=["csv"], schedule=schedule, recipients=recipients or [], status=status, icon="x",
                     generated_at=generated_at, generated_label="x", created_by="Test", is_demo=False))
        s.commit()


def received(connection, member_id: str, report_id: str) -> list[Notification]:
    with Session(bind=connection) as s:
        return list(s.scalars(select(Notification).where(Notification.recipient_member_id == member_id, Notification.entity_id == report_id)))


def owner_email(connection) -> str:
    with Session(bind=connection) as s:
        return s.scalar(select(TeamMember.email).where(TeamMember.id == OWNER_MEMBER))


def test_periods_are_the_last_complete_week_and_month():
    assert last_complete_period("weekly", date(2026, 12, 20)) == report_notifications.SchedulePeriod("2026-W50", date(2026, 12, 7), date(2026, 12, 13))
    assert last_complete_period("weekly", date(2026, 12, 21)).key == "2026-W51"
    assert last_complete_period("weekly", date(2026, 12, 21)).end == date(2026, 12, 20)
    assert last_complete_period("monthly", date(2026, 12, 1)) == report_notifications.SchedulePeriod("2026-11", date(2026, 11, 1), date(2026, 11, 30))
    assert last_complete_period("monthly", date(2026, 1, 15)).key == "2025-12"
    assert last_complete_period("none", date(2026, 12, 21)) is None


def test_one_notification_per_period_and_recipient_even_when_run_again(connection):
    make_live(connection)
    add_report(connection, DEV_WORKSPACE, "rep-weekly", recipients=[owner_email(connection).upper()])
    first = report_notifications.run(factory(connection), now=NOW)
    assert first["created"] >= 1 and first["failed"] == 0
    got = received(connection, OWNER_MEMBER, "rep-weekly")
    assert len(got) == 1
    n = got[0]
    assert n.event_key == "report.period:rep-weekly:2026-W51" and n.category == "reports" and n.href == "/reports/rep-weekly"
    assert "2026-12-14 to 2026-12-20" in n.body and "does not e-mail" in n.body
    again = report_notifications.run(factory(connection), now=NOW)
    assert again["created"] == 0 and again["duplicates"] >= 1
    assert len(received(connection, OWNER_MEMBER, "rep-weekly")) == 1
    # The next week is a new period: one more.
    report_notifications.run(factory(connection), now=datetime(2026, 12, 28, 6, 0, tzinfo=timezone.utc))
    assert {x.event_key for x in received(connection, OWNER_MEMBER, "rep-weekly")} == {
        "report.period:rep-weekly:2026-W51", "report.period:rep-weekly:2026-W52"}


def test_without_listed_recipients_admins_and_owners_are_told(connection):
    make_live(connection)
    add_report(connection, DEV_WORKSPACE, "rep-monthly", schedule="monthly", generated_at=datetime(2026, 10, 5, tzinfo=timezone.utc))
    report_notifications.run(factory(connection), now=NOW)
    got = received(connection, OWNER_MEMBER, "rep-monthly")
    assert [x.event_key for x in got] == ["report.period:rep-monthly:2026-11"]


def test_reports_not_due_are_skipped(connection):
    make_live(connection)
    add_report(connection, DEV_WORKSPACE, "rep-none", schedule="none")
    add_report(connection, DEV_WORKSPACE, "rep-archived", status="archived")
    add_report(connection, DEV_WORKSPACE, "rep-new", generated_at=datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc))  # saved after the week ended
    report_notifications.run(factory(connection), now=NOW)
    for rid in ("rep-none", "rep-archived", "rep-new"):
        assert received(connection, OWNER_MEMBER, rid) == []


def test_demonstration_workspaces_are_skipped(connection):
    add_report(connection, DEV_WORKSPACE, "rep-demo")  # the dev workspace is a demonstration workspace unless made live
    report_notifications.run(factory(connection), now=NOW)
    with Session(bind=connection) as s:
        assert s.scalar(select(Notification.id).where(Notification.entity_id == "rep-demo")) is None


def test_each_workspace_is_notified_only_about_its_own_reports(connection, other_workspace):  # noqa: F811
    make_live(connection)
    with Session(bind=connection) as s:
        s.execute(update(Workspace).where(Workspace.id == OTHER).values(is_demo=False))
        s.commit()
    add_report(connection, DEV_WORKSPACE, "rep-dev", recipients=["bob@other.example", owner_email(connection)])
    add_report(connection, OTHER, "rep-oth", recipients=["bob@other.example", owner_email(connection)])
    report_notifications.run(factory(connection), now=NOW)
    assert len(received(connection, OWNER_MEMBER, "rep-dev")) == 1
    assert received(connection, OWNER_MEMBER, "rep-oth") == []
    assert len(received(connection, "mem-bob", "rep-oth")) == 1
    assert received(connection, "mem-bob", "rep-dev") == []
    with Session(bind=connection) as s:
        rows = s.execute(select(Notification.workspace_id, Notification.entity_id).where(Notification.entity_id.in_(["rep-dev", "rep-oth"]))).all()
    assert {(w, e) for w, e in rows} == {(DEV_WORKSPACE, "rep-dev"), (OTHER, "rep-oth")}


def test_a_failed_workspace_is_rolled_back_and_retried_without_duplicates(connection, other_workspace, monkeypatch):  # noqa: F811
    make_live(connection)
    with Session(bind=connection) as s:
        s.execute(update(Workspace).where(Workspace.id == OTHER).values(is_demo=False))
        s.commit()
    add_report(connection, DEV_WORKSPACE, "rep-a1", recipients=[owner_email(connection)])
    add_report(connection, DEV_WORKSPACE, "rep-a2", recipients=[owner_email(connection)])
    add_report(connection, OTHER, "rep-b", recipients=["bob@other.example"])
    real = notifications.notify
    calls = {"n": 0}

    def flaky(db, event, **kw):
        if event.entity_id == "rep-a2" and calls["n"] == 0:
            calls["n"] += 1
            return notifications.NotifyResult(error="OperationalError")
        return real(db, event, **kw)

    monkeypatch.setattr(report_notifications.notifications, "notify", flaky)
    out = report_notifications.run(factory(connection), now=NOW)
    assert out["failed"] == 1
    # The whole failed workspace was rolled back (rep-a1 too); the other workspace was unaffected.
    assert received(connection, OWNER_MEMBER, "rep-a1") == [] and received(connection, OWNER_MEMBER, "rep-a2") == []
    assert len(received(connection, "mem-bob", "rep-b")) == 1
    retry = report_notifications.run(factory(connection), now=NOW)
    assert retry["failed"] == 0
    assert len(received(connection, OWNER_MEMBER, "rep-a1")) == 1 and len(received(connection, OWNER_MEMBER, "rep-a2")) == 1
    assert len(received(connection, "mem-bob", "rep-b")) == 1  # not notified twice
