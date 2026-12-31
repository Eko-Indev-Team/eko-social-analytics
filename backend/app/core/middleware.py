"""HTTP hardening middleware (pure ASGI, so streaming bodies are handled correctly).

* ``RequestContextMiddleware`` — assigns/propagates ``X-Request-ID`` (accepts a safe incoming value, else generates
  one), exposes it on the response and logs one structured line per request (method, path without query string,
  status, duration). Query strings are never logged. It also sets the audit request context (client IP, user agent,
  request id; ``app/core/request_context.py``). After the response, it stores the real HTTP status on the audit rows
  the request wrote.
* ``BodySizeLimitMiddleware`` — rejects request bodies over ``MAX_REQUEST_BYTES`` with 413, both when
  ``Content-Length`` is declared and when a chunked body grows past the limit.
* ``SecurityHeadersMiddleware`` — conservative headers for a JSON API: no sniffing, no framing, no referrer,
  ``Cache-Control: no-store`` on API responses, a deny-all CSP on JSON (relaxed only for the optional /docs UI),
  and HSTS when served over HTTPS (``COOKIE_SECURE=true``). The frontend's own headers are set by nginx.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import time
from http import HTTPStatus

import anyio
from sqlalchemy import text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .logging import request_id_var
from .request_context import PENDING_RESPONSE, AuditRequestContext, audit_context_var

logger = logging.getLogger("nadia.request")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers_map = dict(scope.get("headers") or [])
        incoming = headers_map.get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _SAFE_ID.match(incoming) else secrets.token_hex(8)
        token = request_id_var.set(request_id)
        audit_ctx = _audit_context(scope, headers_map, request_id)
        audit_token = audit_context_var.set(audit_ctx)
        started = time.perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers = list(message.get("headers") or [])
                headers.append((b"x-request-id", request_id.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration = round((time.perf_counter() - started) * 1000, 1)
            path = scope.get("path", "")
            if path not in ("/health",):  # liveness probes would flood the log
                level = logging.WARNING if status_holder["status"] >= 500 else logging.INFO
                logger.log(level, "%s %s %s %sms", scope.get("method"), path, status_holder["status"], duration,
                           extra={"method": scope.get("method"), "path": path, "status": status_holder["status"], "duration_ms": duration})
            if audit_ctx.event_ids:
                await _finalize_audit_status(scope, list(audit_ctx.event_ids), status_holder["status"])
            audit_context_var.reset(audit_token)
            request_id_var.reset(token)


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]+")


def _client_ip(scope: Scope) -> str | None:
    """The TCP peer address. Behind the reverse proxy, uvicorn ``--proxy-headers`` replaces it with the client address
    from ``X-Forwarded-For``; the proxy (frontend/deploy/nginx.conf) *overwrites* that header with the address it
    sees, so a client cannot inject its own value. Anything that is not an IP address is not stored."""
    client = scope.get("client")
    host = str(client[0]).strip() if client and client[0] else ""
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


def _clean_user_agent(raw: bytes) -> str | None:
    """Untrusted header text: control characters (newlines, escapes) become one space; length is bounded."""
    text_value = _CONTROL_CHARS.sub(" ", raw.decode("latin-1")).strip()
    return text_value[:300] or None


def _audit_context(scope: Scope, headers: dict[bytes, bytes], request_id: str) -> AuditRequestContext:
    app = scope.get("app")
    settings = getattr(getattr(app, "state", None), "settings", None)
    return AuditRequestContext(ip_address=_client_ip(scope), user_agent=_clean_user_agent(headers.get(b"user-agent", b"")),
                               request_id=request_id, app_env=getattr(settings, "app_env", None))


async def _finalize_audit_status(scope: Scope, event_ids: list[str], status: int) -> None:
    """Store the real HTTP status on the audit rows this request wrote. Rows of a rolled-back transaction do not
    exist, so they are simply not updated. A failure here never affects the response, which was already sent."""
    app = scope.get("app")
    factory = getattr(getattr(app, "state", None), "session_factory", None)
    if factory is None:
        return
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = ""
    label = f"{status} {phrase}".strip()

    def _update() -> None:
        with factory() as session:
            session.execute(
                text("UPDATE activity_events SET response_status = :label WHERE id = ANY(:ids) AND response_status = :pending"),
                {"label": label, "ids": event_ids, "pending": PENDING_RESPONSE},
            )
            session.commit()

    try:
        await anyio.to_thread.run_sync(_update)
    except Exception:  # noqa: BLE001 - the audit row keeps "Pending response"; never break the request pipeline
        logger.warning("could not store the response status on %d audit row(s)", len(event_ids), exc_info=True)


# Raw picture uploads and Ad Studio video parts (PUT with a binary body) may be larger than MAX_REQUEST_BYTES; their
# handlers enforce their own per-endpoint limit (8 MB) while streaming. Matched on method + path suffix, so nothing else
# gains the larger limit.
UPLOAD_PATH_SUFFIXES = ("/image", "/chunk", "/integrations/instagram/publish-assets", "/facebook/assets")
UPLOAD_MAX_BYTES = 9 * 1024 * 1024
# Facebook post videos are sent whole (PUT /facebook/videos); the handler enforces FACEBOOK_VIDEO_MAX_MB while streaming.
VIDEO_PATH_SUFFIXES = ("/facebook/videos",)


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, *, max_bytes: int, video_max_bytes: int = 0) -> None:
        self.app, self.max_bytes, self.video_max_bytes = app, max_bytes, video_max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.max_bytes
        if scope.get("method") == "PUT":
            path = str(scope.get("path", "")).rstrip("/")
            if path.endswith(UPLOAD_PATH_SUFFIXES):
                limit = max(limit, UPLOAD_MAX_BYTES)
            elif path.endswith(VIDEO_PATH_SUFFIXES):
                limit = max(limit, self.video_max_bytes + 1024 * 1024)  # the handler answers "too large" itself
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await _too_large(send, limit)
            return
        received = 0
        responded = False

        async def tracking_send(message: Message) -> None:
            if responded:
                return  # we already answered 413; drop whatever the app tries to send afterwards
            await send(message)

        async def limited_receive() -> Message:
            nonlocal received, responded
            if responded:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # Answer 413 ourselves (frameworks turn body-read errors into their own 400) and end the request.
                    await _too_large(send, limit)
                    responded = True
                    return {"type": "http.disconnect"}
            return message

        try:
            await self.app(scope, limited_receive, tracking_send)
        except RequestBodyTooLarge:
            if not responded:
                await _too_large(send, limit)


class RequestBodyTooLarge(Exception):
    """Raised while a handler reads an oversized body; mapped to 413 by ``app.core.errors``."""

    def __init__(self, limit: int) -> None:
        super().__init__(limit)
        self.limit = limit


async def _too_large(send: Send, limit: int) -> None:
    body = json.dumps({"error": {"code": "payload_too_large", "message": f"Request body exceeds the {limit}-byte limit.", "details": None}}).encode()
    await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app, self.hsts = app, hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        docs = path in ("/docs", "/redoc") or path.startswith("/docs/")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in (message.get("headers") or []) if k.lower() not in _MANAGED]
                headers += [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                    (b"cross-origin-resource-policy", b"same-site"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
                ]
                if not docs:
                    headers.append((b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"))
                if path.startswith("/api/") and not any(k.lower() == b"cache-control" for k, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


_MANAGED = {b"x-content-type-options", b"x-frame-options", b"referrer-policy", b"cross-origin-opener-policy",
            b"cross-origin-resource-policy", b"permissions-policy", b"content-security-policy", b"strict-transport-security"}
