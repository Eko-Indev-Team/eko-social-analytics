"""FastAPI application factory.

    uvicorn app.main:app --reload            # development server (http://localhost:8100)

Production requires APP_ENV=production, a strong SECRET_KEY, COOKIE_SECURE=true and HTTPS (see README).
"""

from __future__ import annotations

import logging
import re

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.database import build_engine, build_session_factory, check_connection
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware, SecurityHeadersMiddleware
from app.core.security import build_rate_limiter
from app.worker.queue import make_dispatcher

logger = logging.getLogger("nadia.api")

_SENSITIVE_QUERY = re.compile(r"(?<![A-Za-z0-9_])((?:code|state|signed_request|access_token|client_secret)=)[^&\s\"]+")


class RedactSecretsFilter(logging.Filter):
    """Access logs record request paths; mask OAuth codes/states (Instagram callback) and any token-like params."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args and isinstance(record.args, tuple):
            record.args = tuple(_SENSITIVE_QUERY.sub(r"\1[redacted]", a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.msg, str):
            record.msg = _SENSITIVE_QUERY.sub(r"\1[redacted]", record.msg)
        return True


for _name in ("uvicorn.access", "uvicorn.error"):
    if not any(isinstance(f, RedactSecretsFilter) for f in logging.getLogger(_name).filters):
        logging.getLogger(_name).addFilter(RedactSecretsFilter())

DESCRIPTION = """
Backend for **Eko NADIA** (Instagram Campaign Intelligence Platform).

* All seeded records are **demonstration data** (`is_demo = true`) — not live Instagram data.
* **Instagram API with Instagram Login** (Phase 5): `/integrations/instagram/*` connects authorized Instagram
  professional accounts through Meta's official OAuth flow and runs bounded, read-only manual syncs. Live records are
  stored separately from the demo dataset (`source = instagram_api`). The integration is disabled unless all
  `INSTAGRAM_*` settings are configured. The demo-account endpoints (`/accounts/{id}/sync`, `DELETE /accounts/{id}`)
  still return `501`, and there is **no AI provider**.
* **Authentication:** HttpOnly session cookie from `POST /api/v1/auth/login`; state-changing requests also need
  the `X-CSRF-Token` header (value from the login / `GET /auth/me` response). Every workspace endpoint is scoped
  to the session's workspace and checked against the caller's role (Owner / Admin / Editor / Viewer).
"""


def health(request: Request) -> dict[str, str]:
    return {"status": "ok", "environment": request.app.state.settings.app_env}


def ready(request: Request) -> JSONResponse:
    app = request.app
    settings = app.state.settings
    try:
        check_connection(app.state.engine)
    except Exception as exc:  # report unavailability without leaking connection details
        logger.warning("Readiness check failed: %s", exc.__class__.__name__)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "unavailable", "checks": {"database": "unreachable"}},
        )
    checks: dict = {"database": "ok"}
    if settings.redis_url:  # only reported when background sync is configured (unchanged response otherwise)
        checks["background"] = _background_status(app)
    return JSONResponse(content={"status": "ready", "checks": checks})


def _background_status(app_: FastAPI) -> dict:
    """Informational (does not fail readiness): when the worker / scheduler last reported in."""
    from sqlalchemy import select

    from app.models import WorkerHeartbeat
    from app.services.common import utcnow

    settings = app_.state.settings
    try:
        with app_.state.session_factory() as db:
            rows = {r.name: r.last_seen_at for r in db.scalars(select(WorkerHeartbeat))}
    except Exception:  # noqa: BLE001
        return {"configured": True, "worker": "unknown", "scheduler": "unknown"}
    now = utcnow()

    def age(name: str, stale_after: int) -> str:
        seen = rows.get(name)
        if seen is None:
            return "never"
        return "ok" if (now - seen).total_seconds() <= stale_after else "stale"

    return {"configured": True, "worker": age("worker", 180),
            "scheduler": age("scheduler", settings.instagram_scheduler_tick_seconds * 2 + 60)}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(fmt=settings.log_format, level=settings.log_level)
    app = FastAPI(
        title=settings.app_name,
        version="0.4.0",
        description=DESCRIPTION,
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )
    app.state.settings = settings
    from app.services.demo_policy import configure_integration_mode

    configure_integration_mode(settings)  # Wave 0 B5: read-only unless NADIA_INTEGRATION_MODE=live
    if settings.meta_ads_configured and settings.facebook_configured:
        # X-7: the legacy server ads credential is honoured only for its bound workspace and never for a workspace with a
        # Facebook business connection. Flag the overlap so operators move to per-workspace connections (no values logged).
        logger.warning("Legacy META_ADS_ACCESS_TOKEN is set alongside Facebook Login for Business; it is used only for %s and "
                       "never for a workspace that has a business connection. Prefer per-workspace connections.",
                       "META_ADS_WORKSPACE_ID" if settings.meta_ads_workspace_id else "the single workspace")
    app.state.engine = build_engine(settings)
    app.state.session_factory = build_session_factory(app.state.engine)
    # Shared across API processes/replicas through Redis when REDIS_URL is set (falls back per process if Redis is down).
    app.state.rate_limiter = build_rate_limiter(settings.redis_url)
    # Publishes "job ready" messages to Redis for the Celery worker (None without REDIS_URL → manual sync answers 503).
    app.state.job_dispatcher = make_dispatcher(settings.redis_url)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", "X-CSRF-Token", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    # Added after CORS → they wrap it (outermost last): request id/logging → security headers → body limit → CORS.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes,
                       video_max_bytes=settings.facebook_video_max_mb * 1024 * 1024)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure)
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)

    # Module-level handlers (they read the app from the request): FastAPI keeps endpoint callables in process-wide
    # caches, so a closure here would keep every app built by create_app() alive (the test suite builds thousands).
    app.add_api_route("/health", health, methods=["GET"], tags=["health"],
                      summary="Liveness: the process is up (does not touch the database)")
    app.add_api_route("/ready", ready, methods=["GET"], tags=["health"],
                      summary="Readiness: the database is reachable",
                      responses={503: {"description": "Database unreachable"}})

    app.include_router(api_router, prefix=settings.api_prefix)
    return app


def __getattr__(name: str):  # lazy so importing app.main never requires DATABASE_URL (e.g. in tests)
    if name == "app":
        return create_app()
    raise AttributeError(name)
