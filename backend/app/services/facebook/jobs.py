"""Durable Facebook Page sync jobs (SYNC-1). PostgreSQL is the source of truth; the queue (Celery on Redis) only
carries "job X is ready" messages, exactly as for Instagram (``app.services.instagram.jobs``).

State machine (``facebook_sync_jobs.status``)::

    queued ──claim──▶ running ──ok──────────────▶ succeeded
      │  ▲              │ ├──token / permission / other error──▶ failed
      │  │              │ ├──rate limit / outage / crash──▶ retrying ──(due)──claim──▶ running …
      │  │              │ │                                   (retries exhausted ──▶ failed)
      │  │              │ └──credential replaced or revoked meanwhile──▶ stale   (results discarded)
      │  └──reaper: lease expired (worker lost) ──── retrying / failed
      ├──Page disconnected / deauthorized ──▶ cancelled
      └──credential replaced before claim ──▶ stale

* **One active job per Page** — partial unique index ``uq_facebook_sync_jobs_one_active`` (queued / running /
  retrying). ``enqueue`` inserts with ``ON CONFLICT DO NOTHING`` and otherwise returns the active job, so the per-Page
  route, the TopBar sync-all, the scheduler, an agent and the post-connect sync can never queue duplicates, even
  under concurrent requests.
* **Credential generation** — the job captures ``facebook_pages.credential_generation``. A job whose credential was
  replaced, revoked or removed ends ``stale`` (before claim, at claim, or before its results are committed) and never
  calls Meta with, or writes results from, a credential that is no longer the stored one.
* **Fencing** — every claim increments ``claim_token``. A worker may write results only while its token is the job's
  current one and the job is still ``running``: a worker the reaper gave up on (lease expired, job reclaimed) has its
  results discarded.
* **Leases and recovery** — ``reap_stale_jobs`` turns expired leases back into ``retrying`` (or ``failed`` once retries
  are exhausted). ``dispatch_due_jobs`` re-sends queued jobs nobody picked up (dispatch failed after the row was
  committed, broker down, worker restarted) and retrying jobs that are due. Nothing stays queued or running forever.
* **Window between creation and dispatch** — the row is committed before the message is sent; if sending fails the
  job stays ``queued`` and the maintenance task re-sends it after ``UNDELIVERED_AFTER``.

Known limit CL-1 (kept from the previous Page sync): the worker holds the Page row lock for the sync transaction,
including its Meta calls (each bounded by FACEBOOK_HTTP_TIMEOUT_SECONDS x (1 + FACEBOOK_HTTP_MAX_RETRIES); the task by
Celery's 30 min hard limit; the claim by FACEBOOK_JOB_LEASE_SECONDS, after which fencing discards the old worker's
results). A disconnect never interleaves with it: a member's disconnect waits at most 10 s, then answers 409
``connection_busy`` with nothing changed (``api.routes.facebook.bounded_lock_wait``); OAuth reconnects, signed Meta
callbacks and credential checks wait for the sync to end. Nothing already sent to Meta can be undone by a disconnect.
Lock order everywhere: business connection row, then Page row, then job row.
"""

from __future__ import annotations

import logging
import random
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError
from app.core.tenancy import bind_workspace, unbind_workspace
from app.models import FacebookPage, FacebookSyncJob
from app.models.facebook import FACEBOOK_SYNC_ACTIVE
from app.services.auth import RateLimitedError
from app.services.common import utcnow
from app.services.demo_policy import ensure_live, is_demo_workspace, live_workspace

from .provider import FacebookClient

logger = logging.getLogger("nadia.facebook")

Dispatcher = Callable[[str, float], None]
ACTIVE_WHERE = text("status IN ('queued', 'running', 'retrying')")
SYNCABLE = ("connected", "action_required")
UNDELIVERED_AFTER = timedelta(minutes=2)
MANUAL_COOLDOWN = timedelta(seconds=60)  # a Page that synced (or was queued) this recently is not queued again by hand
RETRY_BASE_SECONDS = 60
RETRY_MAX_SECONDS = 3600
SCHEDULER_LOCK = 0x16_FB5C  # pg_advisory_xact_lock key: one effective Facebook scheduler tick at a time
JOB_PREFIX = "fbj_"


@dataclass
class EnqueueResult:
    job: FacebookSyncJob
    created: bool


# ----------------------------------------------------------------------------------- enqueue
def active_job(db: Session, page_id: str) -> FacebookSyncJob | None:
    return db.scalar(select(FacebookSyncJob).where(FacebookSyncJob.page_id == page_id, FacebookSyncJob.status.in_(FACEBOOK_SYNC_ACTIVE)))


def enqueue(db: Session, settings: Settings, page: FacebookPage, *, trigger: str, member_id: str | None,
            include_insights: bool | None = None, enforce_cooldown: bool = False) -> EnqueueResult:
    """Queue a sync of ``page`` (bound session) or return the Page's active job. Commit before dispatching.
    Refused (``demo_workspace``) for a demonstration workspace, whatever the trigger."""
    ensure_live(db, page.workspace_id)
    if page.status == "disconnected" or page.token_ciphertext is None:
        raise ConflictError("This Facebook Page is disconnected.", details={"reason": "disconnected"})
    if page.status not in SYNCABLE:
        raise ConflictError("This Facebook Page needs to be reconnected before it can sync.", details={"reason": "needs_reauth"})
    retire_stale(db, [page.id])
    active = active_job(db, page.id)
    if active is not None:
        return EnqueueResult(active, False)
    if enforce_cooldown:
        last = db.scalar(select(func.max(FacebookSyncJob.queued_at)).where(FacebookSyncJob.page_id == page.id))
        recent = max((t for t in (last, page.last_synced_at) if t is not None), default=None)
        if recent is not None:
            wait = recent + MANUAL_COOLDOWN - utcnow()
            if wait.total_seconds() > 0:
                raise RateLimitedError(int(wait.total_seconds()) + 1)
    job_id = f"{JOB_PREFIX}{secrets.token_hex(8)}"
    created = db.execute(insert(FacebookSyncJob).values(
        id=job_id, workspace_id=page.workspace_id, page_id=page.id, credential_generation=page.credential_generation or 0,
        trigger=trigger, triggered_by_member_id=member_id, include_insights=include_insights, status="queued", queued_at=utcnow(),
        max_retries=settings.facebook_job_max_retries,
    ).on_conflict_do_nothing(index_elements=["page_id"], index_where=ACTIVE_WHERE).returning(FacebookSyncJob.id)).scalar()
    db.flush()
    job = db.get(FacebookSyncJob, created) if created else active_job(db, page.id)
    assert job is not None
    return EnqueueResult(job, bool(created))


def retire_stale(db: Session, page_ids: Iterable[str]) -> int:
    """Queued / retrying jobs of these Pages whose credential is no longer the stored one end without running:
    ``cancelled`` when the Page was disconnected, ``stale`` when its credential was replaced or revoked. Call after
    the change is flushed. (A running job is fenced by the generation check before it commits anything.)"""
    ids = list(page_ids)
    if not ids:
        return 0
    return db.execute(text("""
        UPDATE facebook_sync_jobs AS j
           SET status = CASE WHEN p.status = 'disconnected' THEN 'cancelled' ELSE 'stale' END,
               finished_at = now(), next_retry_at = NULL, lease_expires_at = NULL,
               error_category = CASE WHEN p.status = 'disconnected' THEN 'connection_disconnected' ELSE 'credential_changed' END,
               error_message = CASE WHEN p.status = 'disconnected' THEN 'The Page was disconnected; nothing was fetched.'
                                    ELSE 'The Page''s authorization changed before this sync ran; nothing was fetched.' END
          FROM facebook_pages AS p
         WHERE j.page_id = p.id AND p.id = ANY(:ids) AND j.status IN ('queued', 'retrying')
           AND (j.credential_generation <> p.credential_generation OR p.status = 'disconnected' OR p.token_ciphertext IS NULL)
    """), {"ids": ids}).rowcount or 0


# ------------------------------------------------------------------------------------- claim
def claim(db: Session, settings: Settings, job_id: str) -> tuple[FacebookSyncJob, int] | None:
    """queued / retrying (and due) → running, atomically, with a fresh lease and fencing token."""
    now = utcnow()
    row = db.execute(
        update(FacebookSyncJob)
        .where(FacebookSyncJob.id == job_id, FacebookSyncJob.status.in_(("queued", "retrying")),
               or_(FacebookSyncJob.next_retry_at.is_(None), FacebookSyncJob.next_retry_at <= now))
        .values(status="running", started_at=now, next_retry_at=None, claim_token=FacebookSyncJob.claim_token + 1,
                lease_expires_at=now + timedelta(seconds=settings.facebook_job_lease_seconds))
        .returning(FacebookSyncJob.id, FacebookSyncJob.claim_token)
        .execution_options(synchronize_session=False)
    ).first()
    db.commit()
    if row is None:
        return None
    job = db.get(FacebookSyncJob, row[0], populate_existing=True)
    assert job is not None
    return job, row[1]


def still_claimed(db: Session, job_id: str, token: int) -> bool:
    """Lock the job and report whether this worker's claim is still the current one (fencing)."""
    row = db.execute(select(FacebookSyncJob.status, FacebookSyncJob.claim_token).where(FacebookSyncJob.id == job_id)
                     .with_for_update().execution_options(populate_existing=True)).first()
    return row is not None and row[0] == "running" and row[1] == token


# ----------------------------------------------------------------------------------- execute
def backoff_seconds(attempt: int, retry_after: int | None = None) -> float:
    delay = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2 ** attempt)) * random.uniform(0.8, 1.2)
    if retry_after:
        delay = max(delay, float(retry_after))
    return float(min(max(delay, 1.0), RETRY_MAX_SECONDS))


def _finish(job: FacebookSyncJob, status: str, *, category: str | None = None, message: str | None = None) -> None:
    job.status, job.finished_at = status, utcnow()
    job.error_category, job.error_message = category, message
    job.lease_expires_at = job.next_retry_at = None


def execute_job(session_factory, settings: Settings, *, client_factory: Callable[[], FacebookClient], cipher_factory,
                dispatcher: Dispatcher | None, job_id: str) -> str:
    """Run one delivery of a job. Safe to call more than once for the same job: only one claim succeeds."""
    from . import sync as fb_sync

    with session_factory() as db:
        claimed = claim(db, settings, job_id)  # unbound: the job row tells which workspace to bind
        if claimed is None:
            return "skipped"
        job, token = claimed
        bind_workspace(db, job.workspace_id)
        page = db.get(FacebookPage, job.page_id)
        reason: tuple[str, str, str] | None = None
        if is_demo_workspace(db, job.workspace_id):
            reason = ("cancelled", "demo_workspace", "The demonstration workspace is never synced with Meta; nothing was fetched.")
        elif page is None or page.status == "disconnected" or page.token_ciphertext is None:
            reason = ("cancelled", "connection_disconnected", "The Page was disconnected; nothing was fetched.")
        elif (page.credential_generation or 0) != job.credential_generation:
            reason = ("stale", "credential_changed", "The Page's authorization changed before this sync ran; nothing was fetched.")
        elif page.status not in SYNCABLE:
            reason = ("failed", "reauth_required", "The Page must be reconnected before it can sync.")
        if reason is not None:
            _finish(job, reason[0], category=reason[1], message=reason[2])
            db.commit()
            return job.status
        include_insights, attempt, generation, page_id = job.include_insights, job.retry_count, job.credential_generation, job.page_id
        db.commit()

    log = {"job": job_id, "page": page_id, "attempt": attempt + 1}
    retry: tuple[str, int | None] | None = None
    try:
        outcome = fb_sync.run_page_sync(session_factory, settings, client_factory=client_factory, cipher_factory=cipher_factory,
                                        page_id=page_id, include_insights=include_insights, attempt=attempt, generation=generation,
                                        fence=lambda s: still_claimed(s, job_id, token))
    except fb_sync.RetryLater as exc:
        outcome, retry = "retry", (exc.code, exc.seconds)
    except Exception as exc:  # noqa: BLE001 — never leave a job running; log the class only (no payloads)
        logger.error("facebook sync job crashed %s error=%s", log, exc.__class__.__name__)
        outcome, retry = "retry", ("internal_error", None)

    with session_factory() as db:
        if not still_claimed(db, job_id, token):
            db.rollback()
            logger.warning("facebook sync job result discarded (claim superseded) %s", log)
            return "fenced"
        job = db.get(FacebookSyncJob, job_id)
        assert job is not None
        bind_workspace(db, job.workspace_id)
        delay: float | None = None
        if outcome == "ok":
            _finish(job, "succeeded")
        elif outcome == "stale":
            _finish(job, "stale", category="credential_changed",
                    message="The Page's authorization changed during this sync; its results were discarded.")
        elif outcome in ("skipped", "missing"):
            _finish(job, "cancelled", category="connection_disconnected", message="The Page is no longer connected; nothing was saved.")
        elif outcome == "fenced":
            _finish(job, "failed", category="worker_lost", message="The sync was taken over by another worker; its results were discarded.")
        elif outcome == "expired":
            _finish(job, "failed", category="token_invalid", message="The Page token is invalid or expired. Reconnect the Page.")
        elif outcome == "failed":
            page = db.get(FacebookPage, job.page_id)
            category = (page.last_error_code if page is not None else None) or "provider_rejected"
            _finish(job, "failed", category=category, message="Facebook rejected the sync. See the Page's status for details.")
        else:  # retry
            category, hint = retry or ("internal_error", None)
            if job.retry_count < job.max_retries:
                delay = backoff_seconds(job.retry_count, hint)
                job.status, job.retry_count = "retrying", job.retry_count + 1
                job.next_retry_at, job.lease_expires_at = utcnow() + timedelta(seconds=delay), None
                job.error_category = category
                job.error_message = f"Facebook was unavailable or rate limited; retry {job.retry_count} of {job.max_retries} is scheduled."
            else:
                _finish(job, "failed", category=category, message="Facebook stayed unavailable; the sync stopped after its retries.")
                page = db.get(FacebookPage, job.page_id)
                if page is not None and page.status in SYNCABLE:  # transient errors are announced only once retries run out
                    from app.services import notification_events

                    notification_events.sync_failed(db, platform="facebook", connection_id=page.id, name=page.name, reason=category)
        db.commit()
        status = job.status
    logger.info("facebook sync job finished %s status=%s", log, status)
    if delay is not None and dispatcher is not None:
        dispatcher(job_id, delay)
    return status


# --------------------------------------------------------------------- recovery & dispatch
def reap_stale_jobs(db: Session) -> int:
    """Running jobs whose lease expired (worker died or hung) → retrying now, or failed once retries are exhausted.
    The next claim gets a new fencing token, so the lost worker can no longer write anything."""
    now = utcnow()
    stale = list(db.scalars(select(FacebookSyncJob).where(
        FacebookSyncJob.status == "running", FacebookSyncJob.lease_expires_at < now).with_for_update(skip_locked=True)))
    for job in stale:
        if job.retry_count < job.max_retries:
            job.status, job.retry_count, job.next_retry_at, job.lease_expires_at = "retrying", job.retry_count + 1, now, None
            job.error_category = "worker_lost"
            job.error_message = f"The worker stopped while syncing; retry {job.retry_count} of {job.max_retries} is scheduled."
        else:
            _finish(job, "failed", category="worker_lost", message="The worker stopped repeatedly while syncing.")
        logger.warning("recovered stale facebook sync job job=%s retry_count=%s", job.id, job.retry_count)
    db.commit()
    return len(stale)


def dispatch_due_jobs(db: Session, dispatcher: Dispatcher, *, limit: int = 100) -> int:
    """Re-send queued jobs whose message may have been lost and retrying jobs that are due."""
    now = utcnow()
    ids = list(db.scalars(select(FacebookSyncJob.id).where(or_(
        and_(FacebookSyncJob.status == "queued", func.coalesce(FacebookSyncJob.last_dispatched_at, FacebookSyncJob.queued_at) < now - UNDELIVERED_AFTER),
        and_(FacebookSyncJob.status == "retrying", FacebookSyncJob.next_retry_at <= now),
    )).order_by(FacebookSyncJob.queued_at).limit(limit)))
    if ids:
        db.execute(update(FacebookSyncJob).where(FacebookSyncJob.id.in_(ids))
                   .values(last_dispatched_at=now, dispatch_attempts=FacebookSyncJob.dispatch_attempts + 1)
                   .execution_options(synchronize_session=False))
        db.commit()
    for job_id in ids:
        dispatcher(job_id, 0.0)
    return len(ids)


def dispatch(db: Session, dispatcher: Dispatcher | None, job_ids: list[str]) -> None:
    """Send freshly committed jobs. A failed send leaves them queued; ``dispatch_due_jobs`` re-sends them."""
    if not job_ids or dispatcher is None:
        return
    db.execute(update(FacebookSyncJob).where(FacebookSyncJob.id.in_(job_ids))
               .values(last_dispatched_at=utcnow(), dispatch_attempts=FacebookSyncJob.dispatch_attempts + 1)
               .execution_options(synchronize_session=False))
    db.commit()
    for index, job_id in enumerate(job_ids):
        try:
            dispatcher(job_id, float(index * 2))  # spread the calls a little
        except Exception as exc:  # noqa: BLE001 — the row is committed; recovery re-sends it
            logger.warning("facebook sync dispatch failed job=%s error=%s", job_id, exc.__class__.__name__)


def queue_first_syncs(db: Session, settings: Settings, dispatcher: Dispatcher | None, page_ids: list[str]) -> list[str]:
    """After an OAuth callback stored Page tokens (the session is bound to the state's workspace): one job per Page."""
    created: list[str] = []
    for page_id in page_ids:
        page = db.get(FacebookPage, page_id)
        if page is None:
            continue
        try:
            result = enqueue(db, settings, page, trigger="connect", member_id=page.connected_by_member_id)
        except ConflictError:
            continue
        if result.created:
            created.append(result.job.id)
    db.commit()
    dispatch(db, dispatcher, created)
    return created


# --------------------------------------------------------------------------------- schedule
def schedule_due(db: Session, settings: Settings, dispatcher: Dispatcher | None, *, limit: int = 200) -> int:
    """Create scheduled jobs for live Pages whose interval elapsed (oldest first, bounded). Unbound: binds each Page's
    workspace before enqueueing. Pages with an active job and Pages of demonstration workspaces are skipped.
    Like the Instagram and ads schedulers, it does nothing while ``SYNC_SCHEDULER_ENABLED`` is false (Wave 0 B5)."""
    if not settings.sync_scheduler_enabled or not settings.facebook_configured:
        return 0
    if not db.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": SCHEDULER_LOCK}).scalar():
        return 0
    now = utcnow()
    cutoff = now - timedelta(minutes=settings.facebook_sync_interval_minutes) + timedelta(seconds=30)
    has_active = select(FacebookSyncJob.id).where(FacebookSyncJob.page_id == FacebookPage.id,
                                                  FacebookSyncJob.status.in_(FACEBOOK_SYNC_ACTIVE)).exists()
    due = list(db.execute(select(FacebookPage.id, FacebookPage.workspace_id).where(
        FacebookPage.status.in_(SYNCABLE), FacebookPage.token_ciphertext.is_not(None),
        or_(FacebookPage.posts_synced_at.is_(None), FacebookPage.posts_synced_at < cutoff), ~has_active, live_workspace(FacebookPage.workspace_id),
    ).order_by(FacebookPage.posts_synced_at.asc().nulls_first()).limit(limit)).all())
    created: list[str] = []
    for page_id, workspace_id in due:
        bind_workspace(db, workspace_id)
        page = db.get(FacebookPage, page_id)
        if page is None:
            continue
        try:
            result = enqueue(db, settings, page, trigger="scheduled", member_id=None)
        except ConflictError:
            continue
        if result.created:
            created.append(result.job.id)
    db.commit()
    unbind_workspace(db)
    dispatch(db, dispatcher, created)
    return len(created)


# ----------------------------------------------------------------------------------- status
def page_sync_status(db: Session, page_id: str) -> dict:
    """The Page's active job (queued / running / retrying) and its last finished one, for the API."""
    active = active_job(db, page_id)
    last = db.scalar(select(FacebookSyncJob).where(FacebookSyncJob.page_id == page_id, FacebookSyncJob.status.not_in(FACEBOOK_SYNC_ACTIVE))
                     .order_by(FacebookSyncJob.finished_at.desc().nulls_last()).limit(1))
    return {"active": job_out(active) if active else None, "last": job_out(last) if last else None}


def _iso(value) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


def job_out(job: FacebookSyncJob) -> dict:
    return {"id": job.id, "status": job.status, "trigger": job.trigger, "queuedAt": _iso(job.queued_at), "startedAt": _iso(job.started_at),
            "finishedAt": _iso(job.finished_at), "retryCount": job.retry_count, "maxRetries": job.max_retries,
            "nextRetryAt": _iso(job.next_retry_at), "errorCategory": job.error_category, "errorMessage": job.error_message}
