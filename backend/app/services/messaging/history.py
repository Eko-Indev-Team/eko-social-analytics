"""Import old conversations from Meta's Conversations API into the inbox (docs/MESSAGING.md, "Old conversations").

Webhooks only bring messages that arrive after the Page / account was subscribed. This job reads what Meta still holds:

* Facebook Page: ``GET /<PAGE_ID>/conversations?platform=messenger`` with the Page token (graph.facebook.com);
* Instagram (Instagram Login): ``GET /<IG_ID>/conversations?platform=instagram`` with the account token
  (graph.instagram.com);
* Instagram (unified, Facebook Login): the Page linked to the account and its Page token from ``GET /me/accounts``
  with the stored token, then ``GET /<PAGE_ID>/conversations?platform=instagram`` with that Page token
  (graph.facebook.com; the Page token lives in memory for the run only);

then, per conversation, ``GET /<CONVERSATION_ID>?fields=messages`` (ids, newest first) and ``GET /<MESSAGE_ID>`` for each
of the newest ``MESSAGING_IMPORT_MAX_MESSAGES`` (Meta returns details of only the 20 most recent messages of a
conversation). Every message goes through ``store.store_fetched`` — unique per workspace + mid, so a rerun or a message
that also arrived by webhook is stored once — with ``count_unread=False``: history never raises the unread badge. No
agent event is emitted (``direct_message.received`` comes only from webhooks), so the DM Responder never answers an old
chat, and the agents' own ``direct_messages`` table is not touched.

Reads only: the job runs in read-only integration mode too (only provider writes are refused there). It is refused while
``MESSAGING_ENABLED`` is off and for the demonstration workspace, when queued and again when the worker claims it.

Job pattern as ``services.ads.sync``: PostgreSQL row is the truth, Celery carries "run X is ready" (``mir_`` ids), one
queued / running run per workspace, a lease the maintenance task reaps, queued runs nobody picked up are re-sent.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError, ConflictError
from app.core.tenancy import bind_workspace
from app.models import FacebookPage, InstagramConnection, InstagramToken, MessagingImportRun
from app.models.enums import IgConnectionStatus
from app.models.messaging import IMPORT_ACTIVE
from app.services.common import utcnow
from app.services.demo_policy import ensure_live, is_demo_workspace
from app.services.facebook import connections as fb_conn
from app.services.instagram.crypto import TokenCipher
from app.services.instagram.provider import ProviderError

from .send import DISABLED_MESSAGE, FB_PAGE_SCOPES, IG_DM_SCOPES, ensure_enabled
from .store import store_fetched

logger = logging.getLogger("nadia.messaging")

UNIFIED_DM_SCOPE = "instagram_manage_messages"  # Instagram Messaging via Facebook Login (the Page token must carry it)

RUN_PREFIX = "mir_"
ACTIVE_WHERE = text("status IN ('queued', 'running')")
LEASE = timedelta(minutes=35)  # > the Celery hard time limit (30 min)
UNDELIVERED_AFTER = timedelta(minutes=2)
PAGE_SIZE = 25
META_MESSAGE_DETAIL_LIMIT = 20  # Meta: "you can only get details about the 20 most recent messages in the conversation"

MESSAGES = {
    "messaging_disabled": DISABLED_MESSAGE,
    "demo_workspace": "The demonstration workspace never reads conversations from Meta.",
    "rate_limited": "Meta's rate limit was reached. What was read so far is saved; start the import again later.",
    "worker_lost": "The import stopped unexpectedly. What was read so far is saved; start it again.",
    "internal_error": "The import failed unexpectedly. What was read so far is saved; start it again.",
}

Dispatcher = Callable[[str, float], None]


class ImportUnavailableError(ApiError):
    status_code = 503
    code = "messaging_import_unavailable"

    def __init__(self) -> None:
        super().__init__("Background jobs are not configured on this server (no queue), so the import cannot start.")


class _RateLimited(Exception):
    pass


@dataclass
class EnqueueResult:
    run: MessagingImportRun
    created: bool


@dataclass
class Clients:
    """Client factories and the token cipher (tests pass mocks; the worker builds the real ones)."""

    facebook: Callable[[], Any] | None
    instagram: Callable[[], Any] | None
    cipher: Callable[[], TokenCipher]


# ------------------------------------------------------------------------------------------------ queue
def ensure_allowed(db: Session, settings: Settings, workspace_id: str) -> None:
    """409 ``messaging_disabled`` (flag off) or ``demo_workspace``. Read-only integration mode does not block a read."""
    ensure_enabled(settings)
    ensure_live(db, workspace_id)


def latest(db: Session, workspace_id: str) -> MessagingImportRun | None:
    return db.scalar(select(MessagingImportRun).where(MessagingImportRun.workspace_id == workspace_id)
                     .order_by(MessagingImportRun.queued_at.desc(), MessagingImportRun.id.desc()).limit(1))


def _active(db: Session, workspace_id: str) -> MessagingImportRun | None:
    return db.scalar(select(MessagingImportRun).where(MessagingImportRun.workspace_id == workspace_id,
                                                      MessagingImportRun.status.in_(IMPORT_ACTIVE))
                     .order_by(MessagingImportRun.queued_at.desc()).limit(1))


def enqueue(db: Session, settings: Settings, workspace_id: str, *, member_id: str | None) -> EnqueueResult:
    """Queue an import (deduplicated: an already queued / running one is returned instead)."""
    ensure_allowed(db, settings, workspace_id)
    existing = _active(db, workspace_id)
    if existing is not None:
        return EnqueueResult(existing, False)
    created = db.execute(insert(MessagingImportRun).values(
        id=f"{RUN_PREFIX}{secrets.token_hex(8)}", workspace_id=workspace_id, status="queued", triggered_by_member_id=member_id,
        queued_at=utcnow(), counts={},
    ).on_conflict_do_nothing(index_elements=["workspace_id"], index_where=ACTIVE_WHERE).returning(MessagingImportRun.id)).scalar()
    db.flush()
    run = db.get(MessagingImportRun, created) if created else _active(db, workspace_id)
    if run is None:  # pragma: no cover — the conflicting run finished in between
        raise ConflictError("An import just finished; try again.")
    return EnqueueResult(run, bool(created))


def claim(db: Session, run_id: str) -> MessagingImportRun | None:
    now = utcnow()
    claimed = db.execute(
        update(MessagingImportRun).where(MessagingImportRun.id == run_id, MessagingImportRun.status == "queued")
        .values(status="running", started_at=now, lease_expires_at=now + LEASE)
        .returning(MessagingImportRun.id).execution_options(synchronize_session=False)
    ).scalar()
    db.commit()
    return db.get(MessagingImportRun, claimed, populate_existing=True) if claimed else None


def _finish(run: MessagingImportRun, status: str, counts: dict | None = None, code: str | None = None) -> None:
    run.status = status
    run.finished_at = utcnow()
    run.lease_expires_at = None
    if counts is not None:
        run.counts = counts
    run.error_code = code
    run.error_message = MESSAGES.get(code or "") if code else None


def reap_stale_runs(db: Session) -> int:
    stale = list(db.scalars(select(MessagingImportRun).where(MessagingImportRun.status == "running",
                                                             MessagingImportRun.lease_expires_at < utcnow())
                            .with_for_update(skip_locked=True)))
    for run in stale:
        _finish(run, "failed", code="worker_lost")
    db.commit()
    return len(stale)


def dispatch_due_runs(db: Session, dispatcher: Dispatcher, *, limit: int = 20) -> int:
    ids = list(db.scalars(select(MessagingImportRun.id).where(MessagingImportRun.status == "queued",
                                                              MessagingImportRun.queued_at < utcnow() - UNDELIVERED_AFTER)
                          .order_by(MessagingImportRun.queued_at).limit(limit)))
    for run_id in ids:
        dispatcher(run_id, 0.0)
    return len(ids)


# ---------------------------------------------------------------------------------------------- execute
def execute_run(session_factory, settings: Settings, run_id: str, *, clients: Clients | None = None) -> str:
    """Run one delivery of an import. Safe to call more than once (only one claim succeeds)."""
    with session_factory() as db:
        run = claim(db, run_id)
        if run is None:
            return "skipped"
        bind_workspace(db, run.workspace_id)
        workspace_id = run.workspace_id
        counts = _empty_counts()
        try:
            if not settings.messaging_enabled:
                _finish(run, "failed", counts, code="messaging_disabled")
            elif is_demo_workspace(db, workspace_id):
                _finish(run, "failed", counts, code="demo_workspace")
            else:
                _import(db, settings, run, counts, clients or _default_clients(settings))
                _finish(run, "succeeded", counts)
        except _RateLimited:
            db.rollback()  # only the conversation in progress; every finished one is already committed
            run = db.get(MessagingImportRun, run_id, populate_existing=True)
            _finish(run, "failed", counts, code="rate_limited")
        except Exception as exc:  # noqa: BLE001 — never leave a run running; log the class only (no payloads / PII)
            db.rollback()
            logger.error("messaging import crashed run=%s error=%s", run_id, exc.__class__.__name__)
            run = db.get(MessagingImportRun, run_id, populate_existing=True)
            _finish(run, "failed", counts, code="internal_error")
        db.commit()
        logger.info("messaging import finished run=%s status=%s code=%s saved=%s", run_id, run.status, run.error_code,
                    counts["messagesSaved"])
        return run.status


def _empty_counts() -> dict[str, Any]:
    return {"accounts": [], "conversations": 0, "messagesSaved": 0, "duplicates": 0, "skipped": 0, "capped": False}


def _default_clients(settings: Settings) -> Clients:
    from app.services.facebook.provider import FacebookClient
    from app.services.instagram.provider import InstagramClient

    return Clients(facebook=(lambda: FacebookClient(settings)) if settings.facebook_configured else None,
                   instagram=(lambda: InstagramClient(settings)) if settings.instagram_enabled else None,
                   cipher=lambda: TokenCipher.from_settings(settings))


@dataclass
class _Account:
    workspace_id: str
    platform: str
    ref: str
    external_id: str
    token: str | None
    skip: str | None = None
    flow: str | None = None  # Instagram: "unified" (Facebook Login) or "instagram_login"
    api_id: str | None = None  # the node whose conversations are read, when not external_id (unified: the linked Page)


def _accounts(db: Session, settings: Settings, clients: Clients) -> list[_Account]:
    out: list[_Account] = []
    cipher: TokenCipher | None = None

    def get_cipher() -> TokenCipher:
        nonlocal cipher
        cipher = cipher or clients.cipher()
        return cipher

    for page in db.scalars(select(FacebookPage).where(FacebookPage.status.in_(fb_conn.ACTIVE_STATUSES)).order_by(FacebookPage.id)):
        account = _Account(page.workspace_id, "facebook", page.id, page.page_id, None)
        if clients.facebook is None:
            account.skip = "not_configured"
        elif not set(FB_PAGE_SCOPES) <= set(page.granted_scopes or []):
            account.skip = "scope_missing"
        else:
            try:
                account.token = fb_conn.page_token(get_cipher(), page)
            except Exception:  # noqa: BLE001 — missing key / nothing stored: reconnecting fixes it
                account.skip = "token_unreadable"
        out.append(account)
    for conn in db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected)
                           .order_by(InstagramConnection.id)):
        account = _Account(conn.workspace_id, "instagram", conn.id, conn.ig_user_id, None, flow=conn.auth_mode)
        row = db.get(InstagramToken, conn.id)
        if clients.instagram is None:
            account.skip = "not_configured"
        elif conn.auth_mode == "unified" and UNIFIED_DM_SCOPE not in (conn.granted_scopes or []):
            account.skip = "scope_missing"
        elif not set(IG_DM_SCOPES) & set(conn.granted_scopes or []):
            account.skip = "scope_missing"
        elif row is None or (row.expires_at is not None and row.expires_at <= utcnow()):
            account.skip = "token_expired"
        else:
            try:
                account.token = get_cipher().decrypt(row.ciphertext, row.key_version)
            except Exception:  # noqa: BLE001
                account.skip = "token_unreadable"
        out.append(account)
    return out


def _import(db: Session, settings: Settings, run: MessagingImportRun, counts: dict[str, Any], clients: Clients) -> None:
    budget = settings.messaging_import_max_conversations
    per_conversation = min(settings.messaging_import_max_messages, META_MESSAGE_DETAIL_LIMIT)
    run_id = run.id
    for account in _accounts(db, settings, clients):
        summary = {"platform": account.platform, "accountRef": account.ref, "status": account.skip or "imported",
                   "conversations": 0, "messagesSaved": 0}
        counts["accounts"].append(summary)
        if account.skip:
            continue
        if budget <= 0:
            summary["status"] = "capped"
            counts["capped"] = True
            continue
        factory = clients.facebook if account.platform == "facebook" else clients.instagram
        assert factory is not None and account.token is not None
        client = factory()
        if account.platform == "instagram":
            client.use_flow(account.flow)
        try:
            if account.flow == "unified" and not _use_linked_page(client, account, summary):
                continue
            budget = _import_account(db, client, account, summary, counts, budget, per_conversation, run_id)
        finally:
            client.close()
        _renew(db, run_id)


def _use_linked_page(client, account: _Account, summary: dict) -> bool:
    """Unified (Facebook Login) Instagram: Meta serves the conversations only to the linked Page's access token
    (``GET /<PAGE_ID>/conversations?platform=instagram``). The Page and its token come from ``GET /me/accounts`` with the
    stored token; the Page token is kept in memory for this run only, never stored or logged."""
    try:
        linked = client.linked_page(account.token, account.external_id)
    except ProviderError as exc:
        summary["status"] = _account_error(exc)
        return False
    if linked is None:
        summary["status"] = "no_linked_page"
        return False
    account.api_id, account.token = linked
    return True


def _renew(db: Session, run_id: str) -> None:
    """Commit what was stored and extend the lease (one conversation at a time, so a crash loses at most one)."""
    run = db.get(MessagingImportRun, run_id)
    if run is not None:
        run.lease_expires_at = utcnow() + LEASE
    db.commit()


def _account_error(exc: ProviderError) -> str:
    if exc.kind == "rate_limited":
        raise _RateLimited() from None
    return {"token_invalid": "token_invalid", "permission_denied": "permission_denied"}.get(exc.kind, "provider_unavailable")


def _import_account(db: Session, client, account: _Account, summary: dict, counts: dict, budget: int, per_conversation: int,
                    run_id: str) -> int:
    after: str | None = None
    while budget > 0:
        try:
            if account.platform == "facebook":
                rows, after = client.conversations_page(account.token, account.external_id, platform="messenger",
                                                        limit=min(PAGE_SIZE, budget), after=after)
            else:
                rows, after = client.conversations_page(account.token, account.api_id or account.external_id,
                                                        limit=min(PAGE_SIZE, budget), after=after)
        except ProviderError as exc:
            summary["status"] = _account_error(exc)
            return budget
        for row in rows[:budget]:
            budget -= 1
            try:
                mids = client.conversation_message_ids(account.token, str(row["id"]))[:per_conversation]
            except ProviderError as exc:
                if exc.kind in ("rate_limited", "token_invalid", "permission_denied"):
                    summary["status"] = _account_error(exc)
                    return budget
                counts["skipped"] += 1
                continue
            summary["conversations"] += 1
            counts["conversations"] += 1
            for mid in reversed(mids):  # oldest first, so last_message_at / last_inbound_at end on the newest
                code = _store_one(db, client, account, mid)
                if code in ("token_invalid", "permission_denied"):
                    summary["status"] = code
                    _renew(db, run_id)
                    return budget
                if code in ("message_saved", "echo_saved"):
                    summary["messagesSaved"] += 1
                    counts["messagesSaved"] += 1
                elif code == "message_duplicate":
                    counts["duplicates"] += 1
                else:
                    counts["skipped"] += 1
            _renew(db, run_id)
        if after is None:
            return budget
    if after is not None:
        counts["capped"] = True  # MESSAGING_IMPORT_MAX_CONVERSATIONS reached with more conversations at Meta
    return budget


def _store_one(db: Session, client, account: _Account, mid: str) -> str:
    try:
        graph = client.message(account.token, mid)
    except ProviderError as exc:
        if exc.kind == "rate_limited":
            raise _RateLimited() from None
        if exc.kind in ("token_invalid", "permission_denied"):
            return exc.kind
        return "message_unavailable"  # older than Meta's 20 most recent ("deleted"), or gone
    return store_fetched(db, workspace_id=account.workspace_id, platform=account.platform, account_ref=account.ref,
                         account_external_id=account.external_id, graph=graph, now=utcnow(), count_unread=False)
