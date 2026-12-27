"""Background processing of accepted Meta webhook events (same Celery worker; ``mwh_`` ids → ``nadia.meta.webhook``).

Lifecycle of a row in ``meta_webhook_events``::

    queued ──claim──▶ processing ──▶ processed | ignored | failed
                          │
                          └─ temporary failure ─▶ retrying (next_attempt_at, exponential backoff + jitter) ─▶ claim again

* PostgreSQL is the source of truth; Redis messages only say "event X is ready". A claim is an atomic UPDATE, so a
  second delivery of the same message does nothing.
* A worker that dies mid-event leaves an expired lease: :func:`reap_stale` turns it back into ``retrying``.
* :func:`dispatch_due` re-sends queued events whose message was lost and retrying events whose time has come (run by
  the worker's maintenance task every minute).
* Handlers raise :class:`RetryLater` for temporary problems (Meta 5xx / rate limits / network) and
  :class:`PermanentFailure` for problems a retry cannot fix (token expired, permission missing). Anything else is an
  internal error and is retried. After ``META_WEBHOOK_MAX_RETRIES`` the event is ``failed``.
* Only our own codes and sanitized messages are stored or logged — never tokens, payload text or personal data.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import MetaWebhookEvent
from app.services.ads.meta.client import clean_error
from app.services.common import utcnow

logger = logging.getLogger("nadia.webhooks")

Dispatcher = Callable[[str, float], None]
LEASE = timedelta(minutes=10)
UNDELIVERED_AFTER = timedelta(minutes=2)
FINISHED = ("processed", "ignored", "failed")


class RetryLater(Exception):
    def __init__(self, code: str, message: str | None = None, *, retry_after: int | None = None) -> None:
        super().__init__(code)
        self.code, self.message, self.retry_after = code, message, retry_after


class PermanentFailure(Exception):
    def __init__(self, code: str, message: str | None = None, *, on_failure: Callable[[Session], None] | None = None) -> None:
        super().__init__(code)
        self.code, self.message = code, message
        self.on_failure = on_failure


@dataclass
class Outcome:
    status: str  # processed | ignored
    code: str
    workspace_id: str | None = None


@dataclass
class Context:
    """What a handler gets. Client factories are injectable so tests mock Meta (never real network calls)."""

    db: Session
    settings: Settings
    event: MetaWebhookEvent
    dispatcher: Dispatcher | None = None
    clients: dict[str, Callable] = field(default_factory=dict)
    # (job id, countdown) to dispatch after the event's transaction committed (a job row must exist before its message).
    after_commit: list[tuple[str, float]] = field(default_factory=list)


Handler = Callable[[Context], Outcome]


def _handlers() -> dict[tuple[str, str, str], Handler]:
    from . import facebook_events as fb
    from . import instagram_events as ig

    return {**fb.HANDLERS, **ig.HANDLERS}


def handler_for(event: MetaWebhookEvent) -> Handler | None:
    table = _handlers()
    return table.get((event.source, event.object, event.field)) or table.get((event.source, event.object, "*"))


# -------------------------------------------------------------------------------------- claim
def claim(db: Session, event_id: str) -> MetaWebhookEvent | None:
    now = utcnow()
    claimed = db.execute(
        update(MetaWebhookEvent)
        .where(MetaWebhookEvent.id == event_id, MetaWebhookEvent.status.in_(("queued", "retrying")))
        .where((MetaWebhookEvent.next_attempt_at.is_(None)) | (MetaWebhookEvent.next_attempt_at <= now + timedelta(seconds=5)))
        .values(status="processing", lease_expires_at=now + LEASE, attempts=MetaWebhookEvent.attempts + 1)
        .returning(MetaWebhookEvent.attempts).execution_options(synchronize_session=False)
    ).scalar()
    db.commit()
    if claimed is None:
        return None
    return db.scalar(select(MetaWebhookEvent).where(
        MetaWebhookEvent.id == event_id, MetaWebhookEvent.status == "processing", MetaWebhookEvent.attempts == claimed,
    ).execution_options(populate_existing=True))


def _lock_claim(db: Session, event_id: str, attempt: int) -> MetaWebhookEvent | None:
    return db.scalar(select(MetaWebhookEvent).where(
        MetaWebhookEvent.id == event_id, MetaWebhookEvent.status == "processing", MetaWebhookEvent.attempts == attempt,
    ).with_for_update().execution_options(populate_existing=True))


def backoff_seconds(settings: Settings, attempt: int, retry_after: int | None = None) -> float:
    base = settings.meta_webhook_retry_base_seconds * (2 ** max(0, attempt - 1))
    delay = min(float(settings.meta_webhook_retry_max_seconds), base) * random.uniform(0.8, 1.2)  # noqa: S311 — jitter, not crypto
    if retry_after:
        delay = max(delay, float(retry_after))
    return min(delay, float(settings.meta_webhook_retry_max_seconds))


def _finish(event: MetaWebhookEvent, status: str, code: str, message: str | None = None) -> None:
    event.status, event.result_code = status, code[:64]
    event.error_message = (clean_error(message) or "")[:500] or None if message else None
    event.processed_at = utcnow()
    event.lease_expires_at = None
    event.next_attempt_at = None


# ------------------------------------------------------------------------------------ execute
def execute_event(session_factory, settings: Settings, event_id: str, *, dispatcher: Dispatcher | None = None,
                  clients: dict[str, Callable] | None = None) -> str:
    """Process one event. Safe to call more than once (only one claim succeeds). Returns the final status."""
    with session_factory() as db:
        event = claim(db, event_id)
        if event is None:
            return "skipped"
        log = {"event": event.id, "source": event.source, "object": event.object, "field": event.field, "attempt": event.attempts}
        attempt = event.attempts
        handler = handler_for(event)
        retry_in: float | None = None
        ctx = Context(db=db, settings=settings, event=event, dispatcher=dispatcher, clients=dict(clients or {}))
        try:
            if handler is None:
                outcome = Outcome("ignored", "unsupported_field")
            else:
                outcome = handler(ctx)
            db.flush()
            event = _lock_claim(db, event_id, attempt)
            if event is None:
                db.rollback()
                return "skipped"
            if outcome.workspace_id:
                event.workspace_id = outcome.workspace_id
            _finish(event, outcome.status, outcome.code)
        except PermanentFailure as exc:
            ctx.after_commit.clear()
            db.rollback()
            if exc.on_failure is not None:
                exc.on_failure(db)
            event = _lock_claim(db, event_id, attempt)
            if event is None:
                db.rollback()
                return "skipped"
            _finish(event, "failed", exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 — RetryLater or an unexpected error: retry with backoff, then give up
            ctx.after_commit.clear()
            db.rollback()
            event = _lock_claim(db, event_id, attempt)
            if event is None:
                return "skipped"
            code = exc.code if isinstance(exc, RetryLater) else "internal_error"
            message = exc.message if isinstance(exc, RetryLater) else None
            if not isinstance(exc, RetryLater):
                logger.error("webhook event crashed %s error=%s", log, exc.__class__.__name__)
            if event.attempts > settings.meta_webhook_max_retries:
                _finish(event, "failed", code, message or "Gave up after repeated temporary failures.")
            else:
                retry_in = backoff_seconds(settings, event.attempts, exc.retry_after if isinstance(exc, RetryLater) else None)
                event.status, event.result_code = "retrying", code[:64]
                event.error_message = (clean_error(message) or "")[:500] or None if message else None
                event.next_attempt_at = utcnow() + timedelta(seconds=retry_in)
                event.lease_expires_at = None
        db.commit()
        status, code = event.status, event.result_code
    logger.info("webhook event finished %s status=%s code=%s", log, status, code)
    if dispatcher is not None:
        for job_id, countdown in ctx.after_commit:
            dispatcher(job_id, countdown)
        if retry_in is not None:
            dispatcher(event_id, retry_in)
    return status


# ---------------------------------------------------------------------------------- recovery
def reap_stale(db: Session) -> int:
    """Events whose worker died (lease expired while processing) go back to ``retrying``."""
    now = utcnow()
    stale = list(db.scalars(select(MetaWebhookEvent).where(MetaWebhookEvent.status == "processing", MetaWebhookEvent.lease_expires_at < now)
                            .with_for_update(skip_locked=True)))
    for event in stale:
        event.status, event.result_code, event.next_attempt_at, event.lease_expires_at = "retrying", "worker_lost", now, None
    db.commit()
    return len(stale)


def dispatch_due(db: Session, dispatcher: Dispatcher, *, limit: int = 200) -> int:
    """Re-send events whose message was lost: queued for a while, or retrying and overdue."""
    now = utcnow()
    ids = list(db.scalars(select(MetaWebhookEvent.id).where(
        ((MetaWebhookEvent.status == "queued") & (MetaWebhookEvent.received_at < now - UNDELIVERED_AFTER))
        | ((MetaWebhookEvent.status == "retrying") & (MetaWebhookEvent.next_attempt_at < now - UNDELIVERED_AFTER))
    ).order_by(MetaWebhookEvent.received_at).limit(limit)))
    for event_id in ids:
        dispatcher(event_id, 0.0)
    return len(ids)


def purge_finished(db: Session, retention_days: int) -> int:
    """Delete finished events older than the retention period (they may hold comment text). Does not commit."""
    cutoff = utcnow() - timedelta(days=retention_days)
    return db.execute(delete(MetaWebhookEvent).where(MetaWebhookEvent.status.in_(FINISHED), MetaWebhookEvent.received_at < cutoff)).rowcount or 0


def saved_direct_message(ctx: "Context") -> Outcome | None:
    """For a ``messages`` event, called after the inbox handler: when the inbound DM is stored for a workspace with the DM
    Responder on, wake the DM Responder and return ``processed / dm_saved``; None otherwise. The DM is in exactly one
    place: the inbox (MESSAGING_ENABLED) or intake's ``direct_messages`` copy."""
    from sqlalchemy import select

    from app.agents import events as agent_events
    from app.models import Agent, Conversation, DirectMessage, Message

    mid = (ctx.event.payload or {}).get("mid")
    if not mid or (ctx.event.payload or {}).get("is_echo"):
        return None
    platform = "instagram" if ctx.event.object == "instagram" else "facebook"
    row = ctx.db.scalar(select(DirectMessage).where(DirectMessage.platform == platform, DirectMessage.mid == str(mid),
                                                    DirectMessage.direction == "in"))
    if row is None and ctx.settings.messaging_enabled:
        found = ctx.db.execute(select(Message.workspace_id, Conversation.participant_id)
                               .join(Conversation, Message.conversation_id == Conversation.id)
                               .where(Message.platform == platform, Message.provider_message_id == str(mid),
                                      Message.direction == "inbound").limit(1)).first()
        if found is None or ctx.db.scalar(select(Agent.id).where(Agent.workspace_id == found[0], Agent.key == "dm_responder",
                                                                 Agent.enabled.is_(True)).limit(1)) is None:
            return None
        agent_events.emit("direct_message.received", f"{platform}:{found[1]}", workspace_id=found[0], db=ctx.db)
        return Outcome("processed", "dm_saved", found[0])
    if row is None:
        return None
    agent_events.emit("direct_message.received", f"{platform}:{row.thread_id}", workspace_id=row.workspace_id, db=ctx.db)
    return Outcome("processed", "dm_saved", row.workspace_id)
