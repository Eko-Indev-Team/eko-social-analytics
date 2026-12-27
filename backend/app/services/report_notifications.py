"""P2-2 producer: an in-app (and opted-in e-mail) notification when a scheduled report's period has ended.

* **What it says.** Only that the weekly / monthly period of a saved report has ended and the report can be opened. It
  carries no figures and does not claim the report was e-mailed. It covers sample reports only: saved live reports
  (``source = live``) are generated and delivered with their figures by ``live_report_delivery`` (P2-3).
* **Periods.** Weekly = the last complete Monday–Sunday week, monthly = the last complete calendar month, both in the
  workspace timezone (``dashboard_live._zone``). A period that ended before the report was saved is not announced.
* **Idempotent.** The event key is ``report.period:<report id>:<period>``; ``notify()`` writes at most one
  notification per member and key (unique index), so a re-run, an overlapping beat or a retried task adds nothing.
* **Tenant-isolated.** Workspaces are listed unbound; each is then processed in its own session bound with
  ``bind_workspace``, so reports, members and notifications are read and written in that workspace only.
* **Safe retry.** A failure in one workspace is rolled back and counted; the others still run, and the next tick
  retries the failed one (nothing it wrote survives a rollback, and the key prevents duplicates after a commit).
* **Recipients.** Active members whose e-mail is in the report's saved recipient list; when none is, the workspace's
  Admins and Owners (``accounts:manage``). Members' notification preferences apply (category ``reports``).
* Demonstration workspaces are skipped (their reports are sample data).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.tenancy import bind_workspace
from app.models import Report, TeamMember, Workspace
from app.models.enums import ReportSchedule, ReportStatus
from app.services import notifications
from app.services.common import utcnow
from app.services.dashboard_live import _zone

logger = logging.getLogger(__name__)

SKIP_STATUSES = {ReportStatus.archived.value, ReportStatus.failed.value}


@dataclass(frozen=True)
class SchedulePeriod:
    key: str  # 2026-W51 / 2026-11
    start: date
    end: date


@dataclass
class ProduceResult:
    workspaces: int = 0
    reports: int = 0
    created: int = 0
    duplicates: int = 0
    failed_workspaces: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"workspaces": self.workspaces, "reports": self.reports, "created": self.created, "duplicates": self.duplicates,
                "failed": len(self.failed_workspaces)}


def last_complete_period(schedule: str, today: date) -> SchedulePeriod | None:
    """The most recent period of ``schedule`` that ended before ``today`` (a local calendar date)."""
    if schedule == ReportSchedule.weekly.value:
        end = today - timedelta(days=today.isoweekday())  # the Sunday before today
        start = end - timedelta(days=6)
        year, week, _ = start.isocalendar()
        return SchedulePeriod(f"{year}-W{week:02d}", start, end)
    if schedule == ReportSchedule.monthly.value:
        end = today.replace(day=1) - timedelta(days=1)
        return SchedulePeriod(f"{end.year}-{end.month:02d}", end.replace(day=1), end)
    return None


def _value(v: object) -> str:
    return str(getattr(v, "value", v))


def _recipient_ids(db: Session, report: Report) -> list[str] | None:
    wanted = {str(e).strip().lower() for e in (report.recipients or []) if isinstance(e, str) and "@" in e}
    if not wanted:
        return None
    members = db.scalars(select(TeamMember).where(TeamMember.status == "active"))
    ids = [m.id for m in members if m.email and m.email.strip().lower() in wanted]
    return ids or None


def produce_for_workspace(db: Session, workspace: Workspace, *, now: datetime, settings: Settings | None) -> ProduceResult:
    """Announce every scheduled report of the bound workspace whose last period has ended (caller commits)."""
    result = ProduceResult(workspaces=1)
    tz = _zone(workspace.timezone)
    today = now.astimezone(tz).date()
    # P2-3: live saved reports are generated and delivered by ``live_saved_reports``; this notice is for sample reports.
    reports = db.scalars(select(Report).where(Report.source == "sample", Report.schedule.in_([ReportSchedule.weekly, ReportSchedule.monthly]))
                         .order_by(Report.id))
    for report in reports:
        if _value(report.status) in SKIP_STATUSES:
            continue
        period = last_complete_period(_value(report.schedule), today)
        if period is None or (report.generated_at and period.end < report.generated_at.astimezone(tz).date()):
            continue
        result.reports += 1
        label = "Weekly" if _value(report.schedule) == "weekly" else "Monthly"
        event = notifications.Event(
            event_type="report.period_ended",
            key=f"report.period:{report.id}:{period.key}",
            category="reports",
            title=f"{label} report period ended: {report.title}",
            body=(f"The period {period.start.isoformat()} to {period.end.isoformat()} has ended. Open the report to review it. "
                  "NADIA does not e-mail scheduled reports yet."),
            href=f"/reports/{report.id}",
            action_label="Open report",
            entity_type="report",
            entity_id=report.id,
            icon="summarize",
            meta=(("Period", f"{period.start.isoformat()} to {period.end.isoformat()}"), ("Schedule", label)),
        )
        ids = _recipient_ids(db, report)
        out = (notifications.notify(db, event, member_ids=ids, settings=settings, now=now) if ids
               else notifications.notify(db, event, permission="accounts:manage", settings=settings, now=now))
        if out.error:
            raise RuntimeError(f"notification not written: {out.error}")
        result.created += len(out.created)
        result.duplicates += out.duplicates
    return result


def run(session_factory: Callable[[], Session], settings: Settings | None = None, *, now: datetime | None = None) -> dict:
    """Beat entry point: every live workspace, each in its own bound session and transaction."""
    now = now or utcnow()
    with session_factory() as db:
        workspace_ids = list(db.scalars(select(Workspace.id).where(Workspace.is_demo.is_(False)).order_by(Workspace.id)))
    total = ProduceResult()
    for workspace_id in workspace_ids:
        with session_factory() as db:
            try:
                bind_workspace(db, workspace_id)
                workspace = db.get(Workspace, workspace_id)
                if workspace is None:
                    continue
                part = produce_for_workspace(db, workspace, now=now, settings=settings)
                db.commit()
            except Exception as exc:  # noqa: BLE001 — one workspace never stops the others; the next tick retries it
                db.rollback()
                total.failed_workspaces.append(workspace_id)
                logger.error("report notifications failed workspace=%s error=%s", workspace_id, exc.__class__.__name__)
                continue
        total.workspaces += 1
        total.reports += part.reports
        total.created += part.created
        total.duplicates += part.duplicates
    if total.created or total.failed_workspaces:
        logger.info("report notifications %s", total.as_dict())
    return total.as_dict()
