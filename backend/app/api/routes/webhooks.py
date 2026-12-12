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

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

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
            ids = intake.accept(db, source=source, app_id=app_id, drafts=drafts, now=utcnow())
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
