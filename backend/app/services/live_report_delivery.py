"""P2-3 scheduled delivery of saved live reports, on the P2-2 notification + e-mail infrastructure.

One beat tick, per live workspace (each in its own session bound with ``bind_workspace``, committed separately; a
failure in one workspace is rolled back and retried next tick without stopping the others):

1. **Requeue** runs left ``generating`` by a dead worker (``saved_live_reports.requeue_stuck``).
2. **Schedule**: for each weekly / monthly live report, a ``schedule`` run for the last complete week (Mon–Sun) or
   calendar month in the workspace timezone. One run per period (unique index ``uq_report_runs_scheduled_period``),
   so overlapping ticks never create a second one. A period that ended before the report was saved is not backfilled.
3. **Generate** queued runs (``process_run``: bounded attempts, never sample data).
4. **Deliver** finished scheduled runs once (``notified_at``): ``notifications.notify`` with the key
   ``report.delivery:<report>:<period>``, which writes at most one notification per member and key. The in-app
   notification links to the run; the e-mail (title, headline figures as text, link) is queued by P2-2 only when e-mail
   is switched on and SMTP is configured, for members who opted in to e-mail for "reports", in live workspaces. The
   outbox retries a failed send a bounded number of times, then abandons it. ``no_data`` says nothing was synced; a
   ``failed`` run sends a "could not be generated" notice. No attachment: the CSV is downloaded from the linked run
   (authenticated).

Recipients: active members whose e-mail is on the report's list; when none is, the workspace's Admins and Owners.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.tenancy import bind_workspace
from app.models import Report, ReportRun, Workspace
from app.models.enums import ReportRunStatus, ReportRunTrigger
from app.services import notifications, reports_live, saved_live_reports
from app.services.common import utcnow
from app.services.dashboard_live import _zone
from app.services.report_notifications import _recipient_ids, last_complete_period

logger = logging.getLogger(__name__)

MAX_RUNS_PER_TICK = 50


@dataclass
class TickResult:
    workspaces: int = 0
    requeued: int = 0
    scheduled: int = 0
    generated: int = 0
    delivered: int = 0
    notifications: int = 0
    failed_workspaces: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"workspaces": self.workspaces, "requeued": self.requeued, "scheduled": self.scheduled, "generated": self.generated,
                "delivered": self.delivered, "notifications": self.notifications, "failed": len(self.failed_workspaces)}


def _v(value: object) -> str:
    return str(getattr(value, "value", value))


def schedule_due(db: Session, workspace: Workspace, *, now: datetime) -> int:
    tz = _zone(workspace.timezone)
    today = now.astimezone(tz).date()
    n = 0
    reports = db.scalars(select(Report).where(Report.source == "live", Report.schedule.in_(["weekly", "monthly"])).order_by(Report.id))
    for report in reports:
        period = last_complete_period(_v(report.schedule), today)
        if period is None or period.end < report.created_at.astimezone(tz).date():
            continue
        if db.scalar(select(ReportRun.id).where(ReportRun.report_id == report.id, ReportRun.period_key == period.key,
                                                ReportRun.trigger == ReportRunTrigger.schedule.value)):
            continue
        try:
            with db.begin_nested():  # a concurrent tick may have inserted it: the unique index keeps one
                saved_live_reports.new_run(db, report, trigger=ReportRunTrigger.schedule.value, date_from=period.start,
                                           date_to=period.end, period_key=period.key, requested_by="Schedule")
            n += 1
        except IntegrityError:
            continue
    return n


def generate_queued(db: Session, *, now: datetime) -> int:
    runs = db.scalars(select(ReportRun).where(ReportRun.status == ReportRunStatus.queued.value)
                      .order_by(ReportRun.created_at, ReportRun.id).limit(MAX_RUNS_PER_TICK).with_for_update(skip_locked=True))
    n = 0
    for run in list(runs):
        saved_live_reports.process_run(db, run, now=now)
        n += 1
    return n


def _fmt(value: float | int | None, money: bool = False) -> str:
    if value is None:
        return "not available"
    return f"{value:,.2f}" if money else f"{value:,.0f}"


def headline(figures: dict) -> tuple[str, tuple[tuple[str, str], ...]]:
    """The run's headline figures as plain text (the e-mail body) and as notification meta (in-app). ``figures`` is the
    stored ``LiveReportOut.model_dump(mode="json")`` (field names, not the API's camelCase aliases)."""
    lines: list[str] = []
    meta: list[tuple[str, str]] = []
    for o in figures.get("organic") or []:
        name = o.get("name") or o.get("account_id") or ""
        platform = "Instagram" if o.get("platform") == "instagram" else "Facebook Page"
        parts = [f"{label} {_fmt((o.get(key) or {}).get('value'))}" for key, label in
                 (("reach", "reach"), ("views", "views"), ("interactions", "interactions"), ("new_followers", "new followers"))]
        lines.append(f"{platform} {name}: " + ", ".join(parts))
    for g in (figures.get("ads") or {}).get("groups") or []:
        cur = g.get("currency") or "currency not reported"
        m = g.get("metrics")
        if not m:
            lines.append(f"Ads ({cur}): no stored days in this period")
            continue
        text = f"Ads ({cur}): spend {_fmt(m.get('spend'), True)}, impressions {_fmt(m.get('impressions'))}, leads {_fmt(m.get('leads'))}"
        if g.get("coverage") != "full":
            text += " (partial: some days were not read)"
        lines.append(text)
        meta.append((f"Ads spend ({cur})"[:60], _fmt(m.get("spend"), True)))
    total = ((figures.get("leads") or {}).get("total") or {}).get("value")
    lines.append(f"Leads in the period: {_fmt(total)}")
    meta.append(("Leads", _fmt(total)))
    return ". ".join(lines) + ".", tuple(meta)


def _notify(db: Session, report: Report, event: notifications.Event, *, settings: Settings | None, now: datetime) -> int:
    ids = _recipient_ids(db, report)
    out = (notifications.notify(db, event, member_ids=ids, settings=settings, now=now) if ids
           else notifications.notify(db, event, permission="accounts:manage", settings=settings, now=now))
    if out.error:
        raise RuntimeError(f"notification not written: {out.error}")
    return len(out.created)


def current_recipient_ids(db: Session, report: Report) -> set[str]:
    """Who the report goes to now: the listed active members, or (none listed) the members who manage accounts."""
    ids = _recipient_ids(db, report)
    if ids is not None:
        return set(ids)
    return {m.id for m in notifications.recipients(db, permission="accounts:manage")}


def deliver_finished(db: Session, *, settings: Settings | None, now: datetime) -> tuple[int, int]:
    runs = db.scalars(select(ReportRun).where(
        ReportRun.trigger == ReportRunTrigger.schedule.value, ReportRun.notified_at.is_(None),
        ReportRun.status.in_([ReportRunStatus.ready.value, ReportRunStatus.no_data.value, ReportRunStatus.failed.value]),
    ).order_by(ReportRun.created_at, ReportRun.id).limit(MAX_RUNS_PER_TICK).with_for_update(skip_locked=True))
    delivered = created = 0
    for run in list(runs):
        report = db.get(Report, run.report_id)
        if report is None or _v(report.source) != "live":
            continue
        period = f"{run.period_from.isoformat()} to {run.period_to.isoformat()}"
        status = _v(run.status)
        meta: tuple[tuple[str, str], ...] = (("Period", period),)
        if status == ReportRunStatus.ready.value:
            text, figures_meta = headline(run.figures or {})
            title, body, severity = f"Report ready: {report.title}", f"Period {period}. {text}", "standard"
            meta += figures_meta
        elif status == ReportRunStatus.no_data.value:
            title, severity = f"Report generated, no synced data: {report.title}", "standard"
            body = f"Period {period}. No connected account had synced data for this period, so the report has no figures."
        else:
            title, severity = f"Report could not be generated: {report.title}", "high"
            body = f"Period {period}. NADIA tried {run.attempts} times and could not compute the figures. Open the report to generate it again."
        event = notifications.Event(
            event_type="report.delivered" if status != ReportRunStatus.failed.value else "report.failed",
            key=f"report.delivery:{report.id}:{run.period_key}", category="reports", title=title[:notifications.MAX_TITLE],
            body=body[:notifications.MAX_BODY], severity=severity, href=f"/reports/saved/{report.id}?run={run.id}",
            action_label="Open report", entity_type="report_run", entity_id=run.id, icon="summarize", source="Reports",
            meta=meta[:notifications.MAX_META],
        )
        created += _notify(db, report, event, settings=settings, now=now)
        run.notified_at = now
        delivered += 1
    db.flush()
    return delivered, created


def tick_workspace(db: Session, workspace: Workspace, *, settings: Settings | None, now: datetime) -> TickResult:
    result = TickResult(workspaces=1)
    if workspace.is_demo:
        return result  # demonstration data is never generated or delivered as a live report
    result.requeued = saved_live_reports.requeue_stuck(db, now=now)
    result.scheduled = schedule_due(db, workspace, now=now)
    result.generated = generate_queued(db, now=now)
    result.delivered, result.notifications = deliver_finished(db, settings=settings, now=now)
    return result


def run(session_factory: Callable[[], Session], settings: Settings | None = None, *, now: datetime | None = None) -> dict:
    """Beat entry point: every live workspace, each in its own bound session and transaction."""
    now = now or utcnow()
    with session_factory() as db:
        workspace_ids = list(db.scalars(select(Workspace.id).where(Workspace.is_demo.is_(False)).order_by(Workspace.id)))
    total = TickResult()
    for workspace_id in workspace_ids:
        with session_factory() as db:
            try:
                bind_workspace(db, workspace_id)
                workspace = db.get(Workspace, workspace_id)
                if workspace is None:
                    continue
                part = tick_workspace(db, workspace, settings=settings, now=now)
                db.commit()
            except Exception as exc:  # noqa: BLE001 - one workspace never stops the others; the next tick retries it
                db.rollback()
                total.failed_workspaces.append(workspace_id)
                logger.error("live report delivery failed workspace=%s error=%s", workspace_id, exc.__class__.__name__)
                continue
        for name in ("workspaces", "requeued", "scheduled", "generated", "delivered", "notifications"):
            setattr(total, name, getattr(total, name) + getattr(part, name))
    if total.scheduled or total.generated or total.delivered or total.failed_workspaces:
        logger.info("live report delivery %s", total.as_dict())
    return total.as_dict()


# ------------------------------------------------------------------------------------- e-mail attachments
NOTE_TEXT = {
    "too_large": "The report files were too large to attach. Download them from the report in NADIA.",
    "figures_changed": "The report files could not be attached. Download them from the report in NADIA.",
    "unverified": "The report files could not be attached. Download them from the report in NADIA.",
    "build_failed": "The report files could not be attached. Download them from the report in NADIA.",
}


def email_attachments(db: Session, settings: Settings, notification, member) -> tuple[list, str | None, str | None, str | None]:
    """For one report delivery e-mail, at send time: ``(files, note, extra_text, stop)``.

    ``stop`` (the e-mail is not sent): the run or report is gone or belongs elsewhere, or the member is no longer one of
    the report's recipients. ``files`` come only from the run's stored figures after their SHA-256 matches the digest
    recorded when they were stored, so an e-mail, its retry and a download carry the same numbers. ``note`` says why
    files were left out (the e-mail then goes with the link only)."""
    from app.schemas.reports_live import LiveReportOut
    from app.services.mailer import XLSX_TYPE, Attachment

    run = db.get(ReportRun, notification.entity_id) if notification.entity_id else None
    report = db.get(Report, run.report_id) if run is not None else None
    if (run is None or report is None or _v(report.source) != "live"
            or run.workspace_id != notification.workspace_id or report.workspace_id != notification.workspace_id):
        return [], None, None, "report_unavailable"
    if member.id not in current_recipient_ids(db, report):
        return [], None, None, "recipient_removed"
    fmt = report.attachment_format
    if not fmt:
        return [], None, None, None
    if not run.figures or _v(run.status) not in (ReportRunStatus.ready.value, ReportRunStatus.no_data.value):
        return [], "no_figures", None, None
    if not run.figures_sha256:
        return [], "unverified", NOTE_TEXT["unverified"], None
    if saved_live_reports.figures_digest(run.figures) != run.figures_sha256:
        logger.error("report run figures do not match their digest run=%s; e-mail sent without files", run.id)
        return [], "figures_changed", NOTE_TEXT["figures_changed"], None
    try:
        figures = LiveReportOut.model_validate(run.figures)
        name = saved_live_reports.export_name(report, run)
        files = []
        if fmt in ("csv", "both"):
            files.append(Attachment(name + ".csv", "text/csv", reports_live.report_csv(figures).encode("utf-8")))
        if fmt in ("xlsx", "both"):
            files.append(Attachment(name + ".xlsx", XLSX_TYPE, reports_live.report_xlsx(figures)))
    except Exception as exc:  # noqa: BLE001 — the e-mail still goes, with the link
        logger.error("report attachments could not be built run=%s error=%s", run.id, exc.__class__.__name__)
        return [], "build_failed", NOTE_TEXT["build_failed"], None
    if sum(len(f.data) for f in files) > settings.report_attachment_max_bytes:
        return [], "too_large", NOTE_TEXT["too_large"], None
    names = ", ".join(f.filename for f in files)
    return files, None, f"Attached: {names} (the figures stored for this run).", None

