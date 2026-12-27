"""P2-3: saved live reports and their runs.

* **Live only.** A saved live report is a ``reports`` row with ``source = live`` in a live workspace (``is_demo``
  false): no sample account, no sample figures. A demonstration workspace cannot create, generate or deliver one.
* **Figures** are computed by the server with Batch 14's calculations (``reports_live.live_report``: dashboard_live +
  stored daily ads rows, ads per currency, missing metrics reported as missing) and stored on the run, so a delivered
  report shows the numbers that were sent.
* **States** (``ReportRun.status``): ``queued`` → ``generating`` → ``ready`` (some source has synced data) /
  ``no_data`` (nothing synced: no figures) / ``failed`` (after ``MAX_ATTEMPTS`` errors). A failed attempt below the
  limit goes back to ``queued``; a run left ``generating`` for ``STUCK_AFTER`` (worker died) is requeued.
* **Periods.** "Generate now" = the last ``period_days`` complete days; a scheduled run = the last complete week
  (Mon–Sun) or calendar month, all in the workspace timezone. A scheduled period has one run (unique index).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.models import Notification, NotificationDelivery, Report, ReportRun, TeamMember
from app.models.enums import ReportRunStatus, ReportRunTrigger
from app.schemas import saved_live_reports as s
from app.schemas.reports_live import LiveReportOut
from app.services import dashboard_live, reports_live
from app.services.common import bound_workspace, current_workspace, session_member, utcnow

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
STUCK_AFTER = timedelta(minutes=15)
MAX_LISTED_RUNS = 20
OPEN = (ReportRunStatus.queued.value, ReportRunStatus.generating.value)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _v(value: object) -> str:
    return str(getattr(value, "value", value))


def require_live_workspace(db: Session) -> None:
    if current_workspace(db).is_demo:
        raise ConflictError("Saved live reports need a live workspace: this workspace shows demonstration data.",
                            details={"reason": "demo_workspace"})


def _report(db: Session, report_id: str) -> Report:
    report = db.get(Report, report_id)  # tenant filter: another workspace's report is not found
    if report is None or _v(report.source) != "live":
        raise NotFoundError("Saved live report", report_id)
    return report


def _run(db: Session, report: Report, run_id: str) -> ReportRun:
    run = db.get(ReportRun, run_id)
    if run is None or run.report_id != report.id:
        raise NotFoundError("Report run", run_id)
    return run


def _recipients(db: Session, emails: list[str]) -> list[str]:
    wanted = []
    for e in emails:
        e = e.strip().lower()
        if e and e not in wanted:
            wanted.append(e)
    members = {(m.email or "").strip().lower() for m in db.scalars(select(TeamMember).where(TeamMember.status == "active"))}
    unknown = [e for e in wanted if e not in members]
    if unknown:  # reports go only to people in this workspace (they opt in to e-mail in their own preferences)
        raise UnprocessableError("Recipients must be active members of this workspace.", details={"field": "recipients", "unknown": unknown})
    return wanted


def run_out(run: ReportRun) -> s.ReportRunOut:
    return s.ReportRunOut(id=run.id, trigger=_v(run.trigger), period_key=run.period_key, period_from=run.period_from,
                          period_to=run.period_to, status=_v(run.status), attempts=run.attempts, error=run.error,
                          requested_by=run.requested_by, created_at=run.created_at, started_at=run.started_at,
                          finished_at=run.finished_at, notified_at=run.notified_at)


def run_detail(run: ReportRun) -> s.ReportRunDetailOut:
    figures = LiveReportOut.model_validate(run.figures) if run.figures and _v(run.status) in ("ready", "no_data") else None
    return s.ReportRunDetailOut(**run_out(run).model_dump(), figures=figures)


def _runs(db: Session, report: Report) -> list[ReportRun]:
    return list(db.scalars(select(ReportRun).where(ReportRun.report_id == report.id)
                           .order_by(ReportRun.created_at.desc(), ReportRun.id.desc()).limit(MAX_LISTED_RUNS)))


def report_out(db: Session, report: Report) -> s.SavedLiveReportOut:
    runs = _runs(db, report)
    latest = runs[0] if runs else None
    return s.SavedLiveReportOut(
        id=report.id, code=report.code, title=report.title, period_days=report.period_days or 28, schedule=_v(report.schedule),
        recipients=list(report.recipients or []), attachments=report.attachment_format or "none", status=_v(latest.status) if latest else "scheduled",
        created_by=report.created_by, created_at=report.created_at, latest_run=run_out(latest) if latest else None,
        runs=[run_out(r) for r in runs])


def list_reports(db: Session) -> list[s.SavedLiveReportOut]:
    reports = db.scalars(select(Report).where(Report.source == "live").order_by(Report.created_at.desc(), Report.id))
    return [report_out(db, r) for r in reports]


def get_report(db: Session, report_id: str) -> s.SavedLiveReportOut:
    return report_out(db, _report(db, report_id))


def _next_code(db: Session) -> str:
    n = len(db.scalars(select(Report.id).where(Report.source == "live")).all()) + 1
    while db.scalar(select(Report.id).where(Report.code == f"#LIVE-{n:03d}")):
        n += 1
    return f"#LIVE-{n:03d}"


def _apply(db: Session, report: Report, body: s.SavedLiveReportIn) -> None:
    report.title = body.title.strip()
    report.period_days = body.period_days
    report.schedule = body.schedule
    report.recipients = _recipients(db, body.recipients)
    report.attachment_format = None if body.attachments == "none" else body.attachments


def create_report(db: Session, body: s.SavedLiveReportIn, *, now: datetime | None = None) -> s.SavedLiveReportOut:
    """Save the configuration and generate it once for the last ``period_days`` days (caller commits)."""
    require_live_workspace(db)
    now = now or utcnow()
    p = dashboard_live.period(db, body.period_days, now)
    report = Report(
        id=new_id("rep"), code=_next_code(db), source="live", account_id=None, type="executive_summary", scope="account",
        period_start=p.date_from, period_end=p.date_to, metrics=[], sections=[], compare_baseline=False, formats=["csv"],
        status="queued", icon="summarize", generated_at=now, generated_label="Not generated yet",
        created_by=session_member(db).name, is_demo=False,
    )
    _apply(db, report, body)
    db.add(report)
    db.flush()
    generate_now(db, report.id, now=now)
    return report_out(db, report)


def update_report(db: Session, report_id: str, body: s.SavedLiveReportIn) -> s.SavedLiveReportOut:
    require_live_workspace(db)
    report = _report(db, report_id)
    _apply(db, report, body)
    db.flush()
    return report_out(db, report)


def delete_report(db: Session, report_id: str) -> None:
    report = _report(db, report_id)
    db.delete(report)  # runs go with it (ON DELETE CASCADE)
    db.flush()


def new_run(db: Session, report: Report, *, trigger: str, date_from, date_to, period_key: str | None = None,
            requested_by: str | None = None) -> ReportRun:
    # the wall clock, not the transaction's now(): runs created in one transaction still order newest first
    run = ReportRun(id=new_id("run"), created_at=datetime.now(timezone.utc), report_id=report.id, trigger=trigger, period_key=period_key, period_from=date_from,
                    period_to=date_to, status=ReportRunStatus.queued.value, attempts=0, requested_by=requested_by)
    db.add(run)
    db.flush()
    _sync_report(report, run)
    return run


def generate_now(db: Session, report_id: str, *, now: datetime | None = None) -> s.ReportRunDetailOut:
    """A manual run for the last ``period_days`` complete days, generated straight away (caller commits)."""
    require_live_workspace(db)
    now = now or utcnow()
    report = _report(db, report_id)
    if db.scalar(select(ReportRun.id).where(ReportRun.report_id == report.id, ReportRun.status.in_(OPEN))):
        raise ConflictError("This report is already being generated.", details={"reason": "run_in_progress"})
    p = dashboard_live.period(db, report.period_days or 28, now)
    run = new_run(db, report, trigger=ReportRunTrigger.manual.value, date_from=p.date_from, date_to=p.date_to,
                  requested_by=session_member(db).name)
    process_run(db, run, now=now)
    return run_detail(run)


def process_run(db: Session, run: ReportRun, *, now: datetime) -> None:
    """One attempt at a queued run (caller commits). Errors are recorded, never raised: bounded by ``MAX_ATTEMPTS``."""
    if _v(run.status) != ReportRunStatus.queued.value:
        return
    report = db.get(Report, run.report_id)
    run.status, run.attempts, run.started_at, run.error = ReportRunStatus.generating.value, run.attempts + 1, now, None
    db.flush()
    try:
        if report is None or _v(report.source) != "live" or bound_workspace(db).is_demo:
            raise ConflictError("not a live report in a live workspace")  # never generate sample data as live
        with db.begin_nested():
            p = dashboard_live.period_between(db, run.period_from, run.period_to)
            figures = reports_live.live_report(db, days=p.days, now=now, period=p)
        run.figures = figures.model_dump(mode="json")
        run.figures_sha256 = figures_digest(run.figures)  # from here on the database refuses any change to them
        run.status = ReportRunStatus.ready.value if figures.status == "ready" else ReportRunStatus.no_data.value
        run.finished_at = now
    except ConflictError as exc:
        run.status, run.error, run.finished_at = ReportRunStatus.failed.value, exc.message[:500], now
    except Exception as exc:  # noqa: BLE001 - recorded on the run; the next tick retries below the limit
        logger.exception("saved live report run %s failed (attempt %s)", run.id, run.attempts)
        run.error = f"{type(exc).__name__}: could not compute the figures"
        if run.attempts >= MAX_ATTEMPTS:
            run.status, run.finished_at = ReportRunStatus.failed.value, now
        else:
            run.status = ReportRunStatus.queued.value
    db.flush()
    if report is not None:
        _sync_report(report, run)


def _sync_report(report: Report, run: ReportRun) -> None:
    """Keep the report row's summary (status, period, label) in step with its newest run."""
    report.status = _v(run.status)
    report.period_start, report.period_end = run.period_from, run.period_to
    if _v(run.status) in ("ready", "no_data") and run.finished_at:
        report.generated_at = run.finished_at
        report.generated_label = "Generated" if _v(run.status) == "ready" else "Generated: no synced data yet"
    report.failure_reason = run.error if _v(run.status) == "failed" else None


def requeue_stuck(db: Session, *, now: datetime) -> int:
    """Runs left ``generating`` (a worker died mid-run) go back to the queue, or fail once out of attempts."""
    n = 0
    for run in db.scalars(select(ReportRun).where(ReportRun.status == ReportRunStatus.generating.value,
                                                  ReportRun.started_at < now - STUCK_AFTER)):
        run.status = ReportRunStatus.failed.value if run.attempts >= MAX_ATTEMPTS else ReportRunStatus.queued.value
        run.error = "generation did not finish"
        if run.status == ReportRunStatus.failed.value:
            run.finished_at = now
        n += 1
    db.flush()
    return n


def get_run(db: Session, report_id: str, run_id: str) -> s.ReportRunDetailOut:
    detail = run_detail(_run(db, _report(db, report_id), run_id))
    detail.email = run_email(db, run_id)
    return detail


def figures_digest(figures: dict) -> str:
    """SHA-256 of the stored figures in canonical JSON (sorted keys, no spaces); the migration backfills the same form."""
    return hashlib.sha256(json.dumps(figures, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def run_email(db: Session, run_id: str) -> s.RunEmailOut | None:
    """What the outbox recorded for this run's delivery e-mails (bound workspace only)."""
    rows = db.execute(select(NotificationDelivery.status, NotificationDelivery.attachments, NotificationDelivery.attachment_note)
                      .join(Notification, Notification.id == NotificationDelivery.notification_id)
                      .where(Notification.entity_type == "report_run", Notification.entity_id == run_id)).all()
    if not rows:
        return None
    out = s.RunEmailOut(pending=0, sent=0, failed=0, attachments_sent=0, attachments_left_out={})
    for status, attachments, note in rows:
        if status == "sent":
            out.sent += 1
            out.attachments_sent += 1 if attachments else 0
            if note:
                out.attachments_left_out[note] = out.attachments_left_out.get(note, 0) + 1
        elif status == "failed":
            out.failed += 1
        else:
            out.pending += 1  # pending or sending: not accepted yet
    return out


def run_csv(db: Session, report_id: str, run_id: str) -> tuple[str, str]:
    """The run's stored figures as CSV (Batch 14's format) and a file name. Only ready / no_data runs have one."""
    report = _report(db, report_id)
    detail = run_detail(_run(db, report, run_id))
    if detail.figures is None:
        raise ConflictError("This run has no figures to export.", details={"reason": "no_figures", "status": detail.status})
    return reports_live.report_csv(detail.figures), export_name(report, detail) + ".csv"


def run_xlsx(db: Session, report_id: str, run_id: str) -> tuple[bytes, str]:
    """The same stored figures as :func:`run_csv`, as a workbook with identical cells."""
    report = _report(db, report_id)
    detail = run_detail(_run(db, report, run_id))
    if detail.figures is None:
        raise ConflictError("This run has no figures to export.", details={"reason": "no_figures", "status": detail.status})
    return reports_live.report_xlsx(detail.figures), export_name(report, detail) + ".xlsx"


def export_name(report: Report, run: s.ReportRunOut | ReportRun) -> str:
    """File name without extension; only letters, digits and hyphens (safe in a header and an e-mail attachment)."""
    code = re.sub(r"[^a-z0-9-]", "", report.code.lower())
    return f"nadia-{code}-{run.period_from.isoformat()}-{run.period_to.isoformat()}"
