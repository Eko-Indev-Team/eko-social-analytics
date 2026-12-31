"""Celery tasks — thin wrappers around ``app.services.instagram.jobs`` (all logic is testable without Celery)."""

from __future__ import annotations

import logging
import os
import socket
from functools import lru_cache

from celery.signals import setup_logging, worker_ready

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory
from app.services.instagram import jobs
from app.services.instagram import publishing
from app.services.instagram.crypto import TokenCipher
from app.services.instagram.provider import InstagramClient

from app.core.logging import configure_logging, job_id_var
from app.services import housekeeping
from app.services import notifications as notifications_core
from app.services.ads import sync as ads_sync
from app.services.intelligence import jobs as ai_jobs
from app.services.messaging import history as messaging_history
from app.services.webhooks import processing as webhooks

from .celery_app import TASK_MAINTENANCE, TASK_RUN_JOB, TASK_SCHEDULE, celery_app
from .queue import TASK_AGENTS_EXECUTE, TASK_AGENTS_RUN, TASK_AGENTS_TICK, TASK_ADS_JOB, TASK_ADS_SCHEDULE, TASK_AI_JOB, TASK_AI_SCHEDULE, TASK_ADS_OPERATIONS, TASK_CREDENTIALS_CHECK, TASK_FB_SCHEDULE, TASK_FB_SYNC_PAGE, TASK_NOTIFY_EMAIL, TASK_PRIVACY, TASK_REPORT_NOTIFICATIONS, TASK_LIVE_REPORTS, TASK_MESSAGING_IMPORT, TASK_POST_CALENDAR, TASK_PUBLISH, TASK_WEBHOOK_EVENT, task_for_job

logger = logging.getLogger("nadia.worker")


@lru_cache
def _session_factory():
    return build_session_factory(build_engine(get_settings()))


def celery_dispatcher(job_id: str, countdown: float = 0.0) -> None:
    celery_app.send_task(task_for_job(job_id), args=[job_id], countdown=max(0.0, countdown))


@celery_app.task(name=TASK_ADS_JOB, ignore_result=True)
def run_ads_sync(run_id: str) -> str:
    token = job_id_var.set(run_id)
    try:
        return ads_sync.execute_run(_session_factory(), get_settings(), run_id)
    finally:
        job_id_var.reset(token)


@celery_app.task(name=TASK_ADS_SCHEDULE, ignore_result=True)
def schedule_ads_sync() -> int:
    with _session_factory()() as db:
        return ads_sync.schedule_due(db, get_settings(), celery_dispatcher)


@celery_app.task(name=TASK_AI_JOB, ignore_result=True)
def run_ai_job(job_id: str) -> str:
    token = job_id_var.set(job_id)
    try:
        return ai_jobs.execute_ai_job(_session_factory(), get_settings(), dispatcher=celery_dispatcher, job_id=job_id)
    finally:
        job_id_var.reset(token)


@celery_app.task(name=TASK_MESSAGING_IMPORT, ignore_result=True)
def run_messaging_import(run_id: str) -> str:
    token = job_id_var.set(run_id)
    try:
        return messaging_history.execute_run(_session_factory(), get_settings(), run_id)
    finally:
        job_id_var.reset(token)


@celery_app.task(name=TASK_AI_SCHEDULE, ignore_result=True)
def schedule_ai_insights() -> int:
    with _session_factory()() as db:
        return ai_jobs.schedule_insights(db, get_settings(), celery_dispatcher)


@celery_app.task(name=TASK_RUN_JOB, ignore_result=True)
def run_sync_job(job_id: str) -> str:
    token = job_id_var.set(job_id)
    try:
        return _run_sync_job(job_id)
    finally:
        job_id_var.reset(token)


def _run_sync_job(job_id: str) -> str:
    settings = get_settings()
    if not settings.instagram_enabled:
        logger.warning("Instagram integration disabled; job %s left queued", job_id)
        return "disabled"
    return jobs.execute_job(
        _session_factory(), settings,
        client_factory=lambda: InstagramClient(settings), cipher_factory=lambda: TokenCipher.from_settings(settings),
        dispatcher=celery_dispatcher, job_id=job_id,
    )


@celery_app.task(name=TASK_PUBLISH, ignore_result=True)
def run_publication(publication_id: str) -> str:
    token = job_id_var.set(publication_id)
    try:
        settings = get_settings()
        if not settings.instagram_enabled:
            logger.warning("Instagram integration disabled; post %s left queued", publication_id)
            return "disabled"
        return publishing.execute_publication(
            _session_factory(), settings, client_factory=lambda: InstagramClient(settings),
            cipher_factory=lambda: TokenCipher.from_settings(settings), dispatcher=celery_dispatcher, publication_id=publication_id)
    finally:
        job_id_var.reset(token)


@celery_app.task(name=TASK_FB_SYNC_PAGE, ignore_result=True)
def run_facebook_page_sync(job_id: str) -> str:
    """Run one durable Facebook Page sync job (SYNC-1). Retries, leases and recovery live in the job row, not in Celery."""
    from app.services.facebook import jobs as fb_jobs
    from app.services.facebook.provider import FacebookClient

    if not job_id.startswith(fb_jobs.JOB_PREFIX):
        # A bare Page id queued before durable jobs existed: never run without a job row; the scheduler queues a real job.
        logger.info("ignored a Facebook sync message without a job row (pre-upgrade)")
        return "ignored"
    token = job_id_var.set(job_id)
    try:
        settings = get_settings()
        if not settings.facebook_configured:
            logger.warning("Facebook integration disabled; job %s left queued", job_id)
            return "disabled"
        return fb_jobs.execute_job(_session_factory(), settings, client_factory=lambda: FacebookClient(settings),
                                   cipher_factory=lambda: TokenCipher.from_settings(settings), dispatcher=celery_dispatcher, job_id=job_id)
    finally:
        job_id_var.reset(token)


@celery_app.task(name=TASK_CREDENTIALS_CHECK, ignore_result=True)
def check_credentials() -> dict:
    """P1-20: revalidate the stored Meta credentials whose check is due (bounded batch; never overlapping)."""
    from app.services.credentials import health

    return health.run_due_checks(_session_factory(), get_settings())


@celery_app.task(name=TASK_ADS_OPERATIONS, ignore_result=True)
def maintain_ads_operations() -> dict:
    """P0-2 / ADS-R: reap expired operation leases (→ unknown, never resent) and reconcile due unknown operations with
    read-only Meta lookups (live workspaces only). Nothing here creates, activates or changes an ad."""
    from app.services.ads import operations

    return operations.reconcile_due(_session_factory(), get_settings())


@celery_app.task(name=TASK_PRIVACY, ignore_result=True)
def maintain_privacy() -> dict:
    """P0-5 / P0-6: re-apply pending data-deletion receipts (hash match, connections that existed at the request only),
    then retention purges — a no-op while PRIVACY_PURGE_ENABLED is false (the default). Counts only are logged."""
    from app.services.privacy import reapply, retention

    factory, settings = _session_factory(), get_settings()
    return {"receipts": reapply.run(factory, settings), "purge": retention.run_scheduled(factory, settings)}


@celery_app.task(name=TASK_POST_CALENDAR, ignore_result=True)
def run_post_calendar() -> dict:
    """Repeating posts that came inside Meta's scheduling window become posts; first comments of posts that went live."""
    from app.services.facebook.provider import FacebookClient
    from app.services.post_calendar import tick

    settings = get_settings()
    return tick.run(_session_factory(), settings,
                    facebook_client_factory=(lambda: FacebookClient(settings)) if settings.facebook_configured else None,
                    instagram_client_factory=(lambda: InstagramClient(settings)) if settings.instagram_enabled else None,
                    cipher_factory=lambda: TokenCipher.from_settings(settings))


@celery_app.task(name=TASK_FB_SCHEDULE, ignore_result=True)
def schedule_facebook_sync() -> int:
    from app.services.facebook import sync as fb_sync

    with _session_factory()() as db:
        return fb_sync.schedule_due(db, get_settings(), celery_dispatcher)


@celery_app.task(name=TASK_SCHEDULE, ignore_result=True)
def schedule_syncs() -> int:
    settings = get_settings()
    with _session_factory()() as db:
        created = jobs.schedule_due_syncs(db, settings, celery_dispatcher)
        jobs.record_heartbeat(db, "scheduler", {"created": created, "host": socket.gethostname()})
    return created


@celery_app.task(name=TASK_MAINTENANCE, ignore_result=True)
def maintenance() -> dict:
    from app.services.credentials.revocation import reap_expired

    recovered = reap_expired(_session_factory())
    with _session_factory()() as db:
        from app.services.facebook import jobs as fb_jobs

        reaped = (recovered + jobs.reap_stale_jobs(db) + ai_jobs.reap_stale_ai_jobs(db) + ads_sync.reap_stale_runs(db) + webhooks.reap_stale(db)
                  + fb_jobs.reap_stale_jobs(db) + messaging_history.reap_stale_runs(db))
        dispatched = (jobs.dispatch_due_jobs(db, celery_dispatcher) + ai_jobs.dispatch_due_ai_jobs(db, celery_dispatcher)
                      + ads_sync.dispatch_due_runs(db, celery_dispatcher) + webhooks.dispatch_due(db, celery_dispatcher)
                      + messaging_history.dispatch_due_runs(db, celery_dispatcher))
        if get_settings().facebook_configured:
            dispatched += fb_jobs.dispatch_due_jobs(db, celery_dispatcher)
        if get_settings().instagram_enabled:
            dispatched += publishing.dispatch_due(db, celery_dispatcher)
        cleaned = housekeeping.run(db, webhook_retention_days=get_settings().meta_webhook_retention_days)
        jobs.record_heartbeat(db, "worker", {"reaped": reaped, "dispatched": dispatched, "cleaned": cleaned, "host": socket.gethostname(), "pid": os.getpid()})
    return {"reaped": reaped, "dispatched": dispatched, "cleaned": cleaned}


@celery_app.task(name=TASK_NOTIFY_EMAIL, ignore_result=True)
def deliver_notification_emails() -> dict:
    """Optional e-mail channel of the core notifications (P2-2); in-app notifications never wait for it."""
    return notifications_core.deliver_due_emails(_session_factory(), get_settings())


@celery_app.task(name=TASK_REPORT_NOTIFICATIONS, ignore_result=True)
def notify_report_periods() -> dict:
    """P2-2: tell recipients that a scheduled report's week / month has ended (no figures, nothing e-mailed but the
    opted-in notification itself); idempotent per report and period, each workspace in its own transaction."""
    from app.services import report_notifications

    return report_notifications.run(_session_factory(), get_settings())


@celery_app.task(name=TASK_LIVE_REPORTS, ignore_result=True)
def live_reports_tick() -> dict:
    """P2-3: schedule, generate and deliver saved live reports (each workspace in its own transaction; one run and one
    delivery per scheduled period)."""
    from app.services import live_report_delivery

    return live_report_delivery.run(_session_factory(), get_settings())


@celery_app.task(name=TASK_WEBHOOK_EVENT, ignore_result=True)
def process_webhook_event(event_id: str) -> str:
    """Process one accepted Meta webhook event (retries are scheduled by the service, not by Celery)."""
    token = job_id_var.set(event_id)
    try:
        return webhooks.execute_event(_session_factory(), get_settings(), event_id, dispatcher=celery_dispatcher)
    finally:
        job_id_var.reset(token)


@celery_app.task(name=TASK_AGENTS_TICK, ignore_result=True)
def agents_tick() -> dict:
    from app.agents import runner as agents_runner

    return agents_runner.tick(_session_factory(), get_settings(), celery_dispatcher)


@celery_app.task(name=TASK_AGENTS_RUN, ignore_result=True)
def agents_run(run_id: str) -> str:
    from app.agents import runner as agents_runner

    token = job_id_var.set(run_id)
    try:
        return agents_runner.run_job(_session_factory(), get_settings(), run_id)
    finally:
        job_id_var.reset(token)


@celery_app.task(name=TASK_AGENTS_EXECUTE, ignore_result=True)
def agents_execute_action(action_id: str) -> str:
    from app.agents import runner as agents_runner

    token = job_id_var.set(action_id)
    try:
        return agents_runner.execute_action_job(_session_factory(), get_settings(), action_id)
    finally:
        job_id_var.reset(token)


@setup_logging.connect
def _configure_logging(**_kwargs) -> None:
    # Same structured, redacting logging as the API (Celery's own handlers are not installed).
    settings = get_settings()
    configure_logging(fmt=settings.log_format, level=settings.log_level)


@worker_ready.connect
def _on_worker_ready(**_kwargs) -> None:
    # Recover anything a previous worker left running, then record liveness.
    with _session_factory()() as db:
        jobs.reap_stale_jobs(db)
        jobs.record_heartbeat(db, "worker", {"event": "started", "host": socket.gethostname(), "pid": os.getpid()})
