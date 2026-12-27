"""Meta webhook endpoints — public (called by Meta, never by the web app), one per Meta app:

    GET  /webhooks/facebook    subscription check: hub.mode=subscribe + hub.verify_token → hub.challenge (text/plain)
    POST /webhooks/facebook    event notifications, X-Hub-Signature-256 signed with FACEBOOK_APP_SECRET
    GET  /webhooks/instagram   same, with INSTAGRAM_WEBHOOK_VERIFY_TOKEN
    POST /webhooks/instagram   signed with INSTAGRAM_WEBHOOK_APP_SECRET (else INSTAGRAM_APP_SECRET)

No NADIA session or CSRF token is involved (Meta cannot send one); the verify token and the HMAC signature are the
authentication, and each endpoint only accepts its own app's token and secret. A POST is answered 200 only after its
events are committed to ``meta_webhook_events``; if that fails the answer is 503 so Meta retries (for up to 36 hours).
Processing happens on the worker. Responses and logs never contain tokens, signatures or payload content.
"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.api.deps import DB, Ctx, require
from app.models import FacebookPage, InstagramConnection, MetaWebhookEvent
from app.models.enums import IgConnectionStatus
from app.models.webhooks import WEBHOOK_STATUSES
from app.schemas import messaging as ms
from app.services.demo_policy import integration_read_only, is_demo_workspace
from app.services.facebook import connections as fb_conn
from app.services.common import utcnow
from app.services.webhooks import intake
from app.services.webhooks.security import signature_valid, verified_challenge

logger = logging.getLogger("nadia.webhooks")
public = APIRouter(prefix="/webhooks", tags=["meta webhooks"])

BAD_SIGNATURE_LIMIT = 30  # rejected POSTs per IP per minute before further attempts are refused outright


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _error(status: int, code: str, message: str, retry_after: int | None = None) -> JSONResponse:
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return JSONResponse({"error": {"code": code, "message": message, "details": None}}, status_code=status, headers=headers)


def _verify(request: Request, source: str) -> Response:
    settings = request.app.state.settings
    allowed, retry = request.app.state.rate_limiter.hit(f"webhook-verify:{_ip(request)}", limit=settings.auth_requests_per_minute_per_ip,
                                                        window_seconds=60)
    if not allowed:
        return _error(429, "rate_limited", "Too many verification attempts.", retry)
    credentials = settings.webhook_credentials(source)
    params = request.query_params
    challenge = None
    if credentials is not None:
        challenge = verified_challenge(params.get("hub.mode"), params.get("hub.verify_token"), params.get("hub.challenge"), credentials[0])
    if challenge is None:
        logger.warning("webhook verification refused source=%s configured=%s", source, credentials is not None)
        return PlainTextResponse("Forbidden", status_code=403)
    logger.info("webhook verification succeeded source=%s", source)
    return PlainTextResponse(challenge, status_code=200)


def _store(request: Request, source: str, drafts: list[intake.EventDraft]) -> list[str]:
    settings = request.app.state.settings
    app_id = settings.facebook_app_id if source == "facebook" else settings.instagram_app_id
    with request.app.state.session_factory() as db:
        try:
            ids = intake.accept(db, source=source, app_id=app_id, drafts=drafts, now=utcnow(),
                               keep_dms=not settings.messaging_enabled)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return ids


async def _receive(request: Request, source: str) -> Response:
    settings = request.app.state.settings
    limiter, ip = request.app.state.rate_limiter, _ip(request)
    credentials = settings.webhook_credentials(source)
    if credentials is None:
        # Not configured on this server: refuse (Meta keeps retrying for 36 h, so nothing is lost once it is configured).
        return _error(503, "webhook_not_configured", "This webhook is not configured on the server.")
    if limiter.count(f"webhook-badsig:{ip}", window_seconds=60) >= BAD_SIGNATURE_LIMIT:
        return _error(429, "rate_limited", "Too many rejected requests.", 60)
    body = await request.body()
    if not signature_valid(body, request.headers.get("x-hub-signature-256"), credentials[1]):
        limiter.hit(f"webhook-badsig:{ip}", limit=BAD_SIGNATURE_LIMIT * 10, window_seconds=60)
        logger.warning("webhook signature rejected source=%s bytes=%d", source, len(body))
        return _error(403, "invalid_signature", "Signature verification failed.")
    try:
        drafts = intake.parse_body(body)
    except intake.InvalidPayload as exc:
        logger.warning("webhook payload rejected source=%s reason=%s", source, exc)
        return _error(400, "invalid_payload", "The body is not a valid webhook payload.")
    try:
        new_ids = await run_in_threadpool(_store, request, source, drafts)
    except SQLAlchemyError as exc:
        logger.error("webhook events could not be stored source=%s error=%s", source, exc.__class__.__name__)
        return _error(503, "temporarily_unavailable", "Events could not be stored; please retry.", 30)
    dispatcher = getattr(request.app.state, "job_dispatcher", None)
    if dispatcher is not None:
        for event_id in new_ids:  # a lost message is re-sent by the worker's maintenance task
            await run_in_threadpool(dispatcher, event_id, 0.0)
    logger.info("webhook accepted source=%s events=%d new=%d", source, len(drafts), len(new_ids))
    return PlainTextResponse("EVENT_RECEIVED", status_code=200)


@public.get("/facebook", summary="Meta webhook verification for the Facebook app", response_class=PlainTextResponse)
def verify_facebook(request: Request) -> Response:
    return _verify(request, "facebook")


@public.post("/facebook", summary="Facebook app event notifications (Page leadgen / feed, permissions, ad account)")
async def receive_facebook(request: Request) -> Response:
    return await _receive(request, "facebook")


@public.get("/instagram", summary="Meta webhook verification for the Instagram app", response_class=PlainTextResponse)
def verify_instagram(request: Request) -> Response:
    return _verify(request, "instagram")


@public.post("/instagram", summary="Instagram app event notifications (comments, live comments, messaging)")
async def receive_instagram(request: Request) -> Response:
    return await _receive(request, "instagram")


# ================================================================== P1-23: webhook operations (authenticated)
# Mounted with ``require_auth``. Admin / Owner only (``webhooks:read``). ``meta_webhook_events`` is not a tenant-filtered
# model (its workspace is only known after matching), so every query below filters on the caller's workspace explicitly:
# events never matched to a workspace are not shown to anyone here.
#
#     GET /webhooks/events?source=&field=&status=&page=&pageSize=   rows of this workspace, newest first, sanitized payloads omitted
#     GET /webhooks/status                                           subscription state per connected Page / Instagram account



router = APIRouter(prefix="/webhooks", tags=["meta webhooks"])
EventStatus = Literal["queued", "processing", "retrying", "processed", "ignored", "failed"]


@router.get("/events", response_model=ms.WebhookEventPageOut, summary="This workspace's webhook event log (Admin)")
def list_events(request: Request, db: DB, ctx: Ctx, source: Literal["facebook", "instagram"] | None = None,
                field: str | None = Query(None, max_length=64, pattern=r"^[a-z_]+$"), status: EventStatus | None = None,
                page: int = Query(1, ge=1, le=10_000), page_size: int = Query(50, alias="pageSize", ge=1, le=200),
                _perm=require("webhooks:read")):
    mine = MetaWebhookEvent.workspace_id == ctx.workspace_id
    where = [mine]
    if source:
        where.append(MetaWebhookEvent.source == source)
    if field:
        where.append(MetaWebhookEvent.field == field)
    if status:
        where.append(MetaWebhookEvent.status == status)
    total = db.scalar(select(func.count()).select_from(MetaWebhookEvent).where(*where)) or 0
    counts = {k: 0 for k in WEBHOOK_STATUSES}
    counts.update(dict(db.execute(select(MetaWebhookEvent.status, func.count()).where(mine).group_by(MetaWebhookEvent.status)).all()))
    rows = db.scalars(select(MetaWebhookEvent).where(*where).order_by(MetaWebhookEvent.received_at.desc(), MetaWebhookEvent.id)
                      .offset((page - 1) * page_size).limit(page_size))
    items = [ms.WebhookEventOut(id=e.id, source=e.source, object=e.object, field=e.field, status=e.status, attempts=e.attempts,
                                result_code=e.result_code, error_message=e.error_message, received_at=e.received_at,
                                processed_at=e.processed_at, next_attempt_at=e.next_attempt_at) for e in rows]
    return ms.WebhookEventPageOut(items=items, total=total, page=page, page_size=page_size, counts=counts,
                                  retention_days=request.app.state.settings.meta_webhook_retention_days)


def _refusal(db, ctx, *, configured: bool, connected: bool, extra: tuple[str, str] | None = None) -> tuple[str | None, str | None]:
    if not configured:
        return "endpoint_not_configured", "This server has no verify token / app secret for this Meta app, so Meta cannot deliver events."
    if is_demo_workspace(db, ctx.workspace_id):
        return "demo_workspace", "The demonstration workspace never changes subscriptions at Meta."
    if integration_read_only():
        return "integration_read_only", "NADIA is in read-only integration mode: subscriptions are not changed from here."
    if not connected:
        return "connection_unavailable", "Reconnect the account before changing its subscription."
    if not ctx.can("accounts:manage"):
        return "permission", "Only an Owner or Admin can change subscriptions."
    return extra or (None, None)


@router.get("/status", response_model=ms.WebhookStatusOut, summary="Webhook subscription state of this workspace's connections (Admin)")
def webhook_status(request: Request, db: DB, ctx: Ctx, _perm=require("webhooks:read")):
    settings = request.app.state.settings
    out: list[ms.WebhookSubscriptionOut] = []
    fb_ok = settings.webhook_credentials("facebook") is not None
    for page in db.scalars(select(FacebookPage).where(FacebookPage.status != "disconnected").order_by(FacebookPage.name)):
        fields = [str(f) for f in (page.webhook_fields or [])]
        refusal, text = _refusal(db, ctx, configured=fb_ok, connected=page.status in fb_conn.ACTIVE_STATUSES)
        out.append(ms.WebhookSubscriptionOut(source="facebook", endpoint_configured=fb_ok, account=page.id, account_label=page.name,
                                             subscribed_fields=fields if page.webhook_status == "subscribed" else [],
                                             messaging_field_subscribed=page.webhook_status == "subscribed" and "messages" in fields,
                                             can_subscribe=refusal is None, refusal=refusal, refusal_message=text))
    ig_ok = settings.webhook_credentials("instagram") is not None
    for conn in db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected)
                           .order_by(InstagramConnection.username)):
        fields = [str(f) for f in (conn.webhook_fields or [])]
        unified = (conn.auth_mode or settings.instagram_login_flow) == "unified"
        extra = None if unified else ("instagram_login_dashboard", "Accounts connected with Instagram Login receive webhooks through "
                                                                   "the Meta app dashboard's subscription, not from NADIA.")
        refusal, text = _refusal(db, ctx, configured=ig_ok, connected=conn.status == IgConnectionStatus.connected, extra=extra)
        out.append(ms.WebhookSubscriptionOut(source="instagram", endpoint_configured=ig_ok, account=conn.id,
                                             account_label=f"@{conn.username}" if conn.username else conn.ig_user_id,
                                             subscribed_fields=fields if conn.webhook_status == "subscribed" else [],
                                             messaging_field_subscribed=conn.webhook_status == "subscribed" and "messages" in fields,
                                             can_subscribe=refusal is None, refusal=refusal, refusal_message=text))
    return ms.WebhookStatusOut(subscriptions=out, messaging_enabled=settings.messaging_enabled)
