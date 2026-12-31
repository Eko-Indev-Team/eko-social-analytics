"""Celery factory, task names and the dispatcher used by the API (no settings are read at import time)."""

from __future__ import annotations

import logging

from celery import Celery

logger = logging.getLogger("nadia.queue")


TASK_RUN_JOB = "nadia.instagram.run_sync_job"
TASK_SCHEDULE = "nadia.instagram.schedule_syncs"
TASK_MAINTENANCE = "nadia.instagram.maintenance"
TASK_AI_JOB = "nadia.ai.run_job"
TASK_AI_SCHEDULE = "nadia.ai.schedule_insights"
TASK_ADS_JOB = "nadia.ads.run_sync"
TASK_ADS_SCHEDULE = "nadia.ads.schedule_sync"
TASK_PUBLISH = "nadia.instagram.publish"
TASK_FB_SYNC_PAGE = "nadia.facebook.sync_page"
TASK_FB_SCHEDULE = "nadia.facebook.schedule_sync"
TASK_AGENTS_TICK = "nadia.agents.tick"
TASK_AGENTS_RUN = "nadia.agents.run"
TASK_AGENTS_EXECUTE = "nadia.agents.execute_action"
TASK_WEBHOOK_EVENT = "nadia.meta.webhook_event"
TASK_NOTIFY_EMAIL = "nadia.notifications.deliver_email"
TASK_CREDENTIALS_CHECK = "nadia.credentials.check"
TASK_REPORT_NOTIFICATIONS = "nadia.notifications.report_periods"
TASK_LIVE_REPORTS = "nadia.reports.live_tick"  # P2-3: generate and deliver scheduled saved live reports
TASK_ADS_OPERATIONS = "nadia.ads.operations.maintain"
TASK_PRIVACY = "nadia.privacy.maintain"
TASK_MESSAGING_IMPORT = "nadia.messaging.import_history"  # import old conversations (mir_ ids)
TASK_POST_CALENDAR = "nadia.publishing.calendar_tick"  # repeating posts into Meta's window, first comments, video cleanup
POST_CALENDAR_SECONDS = 120.0
PRIVACY_SECONDS = 3600.0
ADS_OPERATIONS_SECONDS = 120.0
AGENTS_TICK_SECONDS = 300.0


def task_for_job(job_id: str) -> str:
    """AI jobs, ads sync runs, Instagram posts and Instagram sync jobs share the worker; the id prefix picks the task."""
    if job_id.startswith("aij_"):
        return TASK_AI_JOB
    if job_id.startswith("adsr_"):
        return TASK_ADS_JOB
    if job_id.startswith("igp_"):
        return TASK_PUBLISH
    if job_id.startswith(("fbj_", "fbpg_")):  # a durable Facebook Page sync job (fbpg_: a message from before SYNC-1)
        return TASK_FB_SYNC_PAGE
    if job_id.startswith("agr_"):  # an agent run
        return TASK_AGENTS_RUN
    if job_id.startswith("aga_"):  # an approved agent action
        return TASK_AGENTS_EXECUTE
    if job_id.startswith("mwh_"):  # an accepted Meta webhook event
        return TASK_WEBHOOK_EVENT
    if job_id.startswith("mir_"):  # an import of old conversations
        return TASK_MESSAGING_IMPORT
    return TASK_RUN_JOB


def build_celery(redis_url: str | None, *, tick_seconds: int = 300, concurrency: int = 2, ads_interval_minutes: int = 60,
                 facebook_interval_minutes: int = 60, credential_check_minutes: int = 15) -> Celery:
    app = Celery("nadia", broker=redis_url or "memory://", include=["app.worker.tasks"])
    app.conf.update(
        task_ignore_result=True,          # results live in PostgreSQL job rows
        task_acks_late=True,              # ack after the task finished …
        task_reject_on_worker_lost=True,  # … and re-queue if the worker process died mid-task
        worker_prefetch_multiplier=1,     # don't hoard jobs on one worker
        worker_concurrency=concurrency,
        task_default_queue="nadia",
        task_time_limit=30 * 60,
        task_soft_time_limit=25 * 60,
        broker_connection_retry_on_startup=True,
        # Publishing must not block an API request for long when Redis is down (the job row is already durable).
        task_publish_retry_policy={"max_retries": 2, "interval_start": 0, "interval_step": 0.5, "interval_max": 1},
        broker_transport_options={"visibility_timeout": 60 * 60},  # > task_time_limit
        timezone="UTC",
        enable_utc=True,
        beat_schedule={
            "instagram-schedule-syncs": {"task": TASK_SCHEDULE, "schedule": float(tick_seconds)},
            "instagram-maintenance": {"task": TASK_MAINTENANCE, "schedule": 60.0},
            "ai-schedule-insights": {"task": TASK_AI_SCHEDULE, "schedule": 24 * 3600.0},
            # Meta Ads pull every META_ADS_SYNC_INTERVAL_MINUTES (a no-op while META_ADS_ACCESS_TOKEN is unset).
            "ads-schedule-sync": {"task": TASK_ADS_SCHEDULE, "schedule": float(ads_interval_minutes * 60)},
            # Facebook Pages: posts + comments every FACEBOOK_SYNC_INTERVAL_MINUTES, Page insights once a day (no-op until configured).
            "facebook-schedule-sync": {"task": TASK_FB_SCHEDULE, "schedule": float(facebook_interval_minutes * 60)},
            # Agents: queue every agent whose schedule is due, expire old proposals, reap stale runs.
            "agents-tick": {"task": TASK_AGENTS_TICK, "schedule": AGENTS_TICK_SECONDS},
            # Notification e-mail: send due deliveries (closes them as failed with the reason while e-mail is off).
            "notifications-deliver-email": {"task": TASK_NOTIFY_EMAIL, "schedule": 60.0},
            # P2-2: one notification per scheduled report and ended period (idempotent; a failed workspace retries next tick).
            "notifications-report-periods": {"task": TASK_REPORT_NOTIFICATIONS, "schedule": 3600.0},
            "reports-live-tick": {"task": TASK_LIVE_REPORTS, "schedule": 900.0},
            # P1-20: revalidate a bounded batch of stored Meta credentials whose check is due (CREDENTIAL_CHECK_*).
            "credentials-check": {"task": TASK_CREDENTIALS_CHECK, "schedule": float(credential_check_minutes * 60)},
            # P0-2: expired operation leases → unknown (never a retry); read-only reconciliation of due unknown operations.
            "ads-operations-maintain": {"task": TASK_ADS_OPERATIONS, "schedule": ADS_OPERATIONS_SECONDS},
            # P0-5 / P0-6: re-apply pending deletion receipts; retention purges only when PRIVACY_PURGE_ENABLED=true.
            "privacy-maintain": {"task": TASK_PRIVACY, "schedule": PRIVACY_SECONDS},
            # Post calendar: repeating-post dates that came inside Meta's window, first comments of posts that went live.
            "publishing-calendar-tick": {"task": TASK_POST_CALENDAR, "schedule": POST_CALENDAR_SECONDS},
        },
    )
    return app



def make_dispatcher(redis_url: str | None):
    """API-side dispatcher: publishes "job X is ready" to Redis. None when no broker is configured."""
    if not redis_url:
        return None
    producer = build_celery(redis_url)

    def dispatch(job_id: str, countdown: float = 0.0) -> None:
        task = task_for_job(job_id)
        try:
            producer.send_task(task, args=[job_id], countdown=max(0.0, countdown))
        except Exception as exc:  # noqa: BLE001 — broker down: the queued job is re-sent by the maintenance task
            logger.warning("Could not publish sync job %s (%s); it stays queued and will be re-dispatched.", job_id, exc.__class__.__name__)

    return dispatch
