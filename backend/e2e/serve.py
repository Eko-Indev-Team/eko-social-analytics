"""Start the isolated NADIA API for one browser E2E run: ``python -m e2e.serve`` (from ``backend/``).

Started only by the Playwright global setup (``frontend/e2e/support/global-setup.ts``), which first creates this run's
own PostgreSQL container and passes an allow-listed environment. Steps:

1. :func:`e2e.isolation.preflight` + :func:`e2e.isolation.verify_database` (fail closed, nothing started yet).
2. Network guard: Meta hosts pinned to the local mock, every other non-loopback destination refused.
3. ``get_settings`` replaced by the explicit synthetic settings (``backend/.env`` and the environment are never read).
4. Create the run database, ``alembic upgrade head`` (the real migration chain), seed (:mod:`e2e.seed`), copy to the
   template database.
5. Serve the mock provider + control API (``NADIA_E2E_CONTROL_PORT``) and the NADIA API (``NADIA_E2E_API_PORT``), both on
   127.0.0.1, until ``POST /__control/shutdown`` or a signal.

The control API needs the per-run ``X-E2E-Control-Token``; it resets the database from the template, scripts the mock,
reads the mock's request log and the network guard's refusals, runs read-only SQL checks and a few real background
producers synchronously (the work a Celery worker would do).
"""

from __future__ import annotations

import hmac
import json
import logging
import sys
import threading
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from e2e import isolation, mock_meta

logger = logging.getLogger("nadia.e2e")
E2E_EMAIL_DOMAINS = ("alpha.e2e.example", "beta.e2e.example", "demo.e2e.example")  # mirrored by VITE_ALLOWED_EMAIL_DOMAINS


def build_settings(cfg: isolation.RunConfig):
    from app.core.config import Settings

    api = f"http://127.0.0.1:{cfg.api_port}/api/v1"
    return Settings(
        _env_file=None,  # never backend/.env
        app_env="test", database_url=cfg.url(cfg.database), secret_key=cfg.secret_key, log_level="WARNING",
        cors_origins=[cfg.web_origin], frontend_url=cfg.web_origin, api_public_url=f"http://127.0.0.1:{cfg.api_port}",
        allowed_email_domains=list(E2E_EMAIL_DOMAINS), signup_enabled=False, bootstrap_owner_emails=[],
        enable_docs=False, redis_url=None, sync_scheduler_enabled=False, credential_check_enabled=True,
        notifications_email_enabled=False, smtp_host=None, ai_provider="none", ad_studio_image_provider="none",
        ai_customer_data_approved=False, meta_grant_revocation_enabled=False, meta_grant_revocation_timeout_seconds=3,
        # Instagram's settings are all-or-nothing and own the Fernet keyring that also encrypts Facebook Page tokens.
        instagram_app_id="5550002", instagram_app_secret="e2e-synthetic-instagram-app-secret",
        instagram_redirect_uri=f"{api}/integrations/instagram/callback", instagram_graph_api_version="v26.0",
        instagram_token_encryption_key=cfg.fernet_key, instagram_http_max_retries=0, instagram_retry_backoff_seconds=0,
        facebook_app_id=mock_meta.APP_ID, facebook_app_secret=mock_meta.APP_SECRET, facebook_auth_token_type="user",
        facebook_redirect_uri=f"{api}/integrations/facebook/callback", facebook_http_max_retries=0, facebook_retry_backoff_seconds=0,
        facebook_http_timeout_seconds=3,
        meta_ads_access_token=mock_meta.ADS_TOKEN, meta_ads_publish_account_id="act_4242", meta_ads_page_id="1010",
        meta_ads_pixel_id="9090", meta_ads_workspace_id="ws-e2e-alpha", meta_ads_http_timeout_seconds=3,
        kiosk_kai_url="http://127.0.0.1:9/kiosk-kai-disabled-in-e2e",
        # Wave 0 B5: the journeys exercise writes against the mock Meta, so the stack starts live; the read-only journey
        # switches it with POST /__control/integration-mode (and back).
        nadia_integration_mode="live",
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (bytes, memoryview)):
        return "[binary]"
    return value


class Stack:
    def __init__(self, cfg: isolation.RunConfig) -> None:
        self.cfg = cfg
        self.log = isolation.NetworkLog()
        self.dispatched: list[dict] = []
        self.reset_lock = threading.Lock()
        self.app = None
        self.base_settings = None
        self.servers: list = []

    # ------------------------------------------------------------------------------------------- database
    def _admin(self):
        import psycopg

        return psycopg.connect(self.cfg.admin_url.replace("postgresql+psycopg://", "postgresql://", 1), connect_timeout=5, autocommit=True)

    def prepare_database(self) -> dict:
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        from e2e import seed

        with self._admin() as conn:
            conn.execute(f'CREATE DATABASE "{self.cfg.database}"')
        backend = __import__("pathlib").Path(__file__).resolve().parents[1]
        alembic_cfg = Config(str(backend / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(backend / "migrations"))
        alembic_cfg.attributes["skip_logging_config"] = True
        __import__("os").environ["ALEMBIC_DATABASE_URL"] = self.cfg.url(self.cfg.database)  # read by migrations/env.py (set after preflight)
        started = time.monotonic()
        command.upgrade(alembic_cfg, "head")
        engine = create_engine(self.cfg.url(self.cfg.database))
        try:
            from sqlalchemy import text

            head = None
            with engine.connect() as conn:
                head = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            with Session(engine) as db, db.begin():
                report = seed.seed(db, self.cfg.seed_password)
        finally:
            engine.dispose()
        with self._admin() as conn:
            conn.execute(f'CREATE DATABASE "{self.cfg.template}" TEMPLATE "{self.cfg.database}"')
        return {"migrationHead": head, "seed": report, "seconds": round(time.monotonic() - started, 1)}

    def reset(self) -> None:
        from app.core.security import build_rate_limiter

        with self.reset_lock:
            self.app.state.engine.dispose()
            with self._admin() as conn:
                conn.execute(f'DROP DATABASE IF EXISTS "{self.cfg.database}" WITH (FORCE)')
                conn.execute(f'CREATE DATABASE "{self.cfg.database}" TEMPLATE "{self.cfg.template}"')
            self.app.state.engine.dispose()
            mock_meta.STATE.reset()
            self.log.clear()
            self.dispatched.clear()
            self.app.state.rate_limiter = build_rate_limiter(None)
            self.app.state.settings = self.base_settings

    def select(self, sql: str, params: dict | None) -> list[dict]:
        from sqlalchemy import text

        if not sql.lstrip().lower().startswith(("select", "with")):
            raise ValueError("read-only SELECT statements only")
        with self.app.state.engine.connect() as conn:
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            conn.exec_driver_sql("SET LOCAL statement_timeout = 5000")
            rows = conn.execute(text(sql), params or {}).mappings().all()
            conn.rollback()
        return [{k: _jsonable(v) for k, v in row.items()} for row in rows]

    # ------------------------------------------------------------------------------------------- control API
    def control_app(self):
        from starlette.applications import Starlette
        from starlette.requests import Request
        from starlette.responses import JSONResponse
        from starlette.routing import Route

        stack = self

        def authorized(request: Request) -> bool:
            return hmac.compare_digest(request.headers.get("x-e2e-control-token", ""), stack.cfg.control_token)

        def guarded(fn):
            async def endpoint(request: Request):
                if not authorized(request):
                    return JSONResponse({"error": "forbidden"}, status_code=403)
                body = await request.json() if request.method == "POST" and await request.body() else {}
                try:
                    result = await __import__("anyio").to_thread.run_sync(lambda: fn(body))
                except (ValueError, KeyError) as exc:
                    return JSONResponse({"error": str(exc)}, status_code=422)
                return JSONResponse(result)
            return endpoint

        def health(_body):
            return {"status": "ok", "runId": stack.cfg.run_id}

        def reset(_body):
            from app.services import demo_policy

            stack.reset()
            demo_policy._mode = "live"  # Wave 0 B5: a journey that switched to read_only never leaks into the next
            return {"reset": True}

        def requests_(_body):
            return mock_meta.snapshot()

        def scenario(body):
            mock_meta.set_rules(body.get("rules", []))
            if "account" in body:
                with mock_meta.STATE.lock:
                    mock_meta.STATE.account.update(body["account"])
            if "tokenValid" in body:
                mock_meta.STATE.token_valid = bool(body["tokenValid"])
            return {"rules": len(body.get("rules", []))}

        def network(_body):
            return {"blocked": stack.log.snapshot(), "dispatched": list(stack.dispatched)}

        def sql(body):
            from sqlalchemy.exc import SQLAlchemyError

            try:
                return {"rows": stack.select(body["sql"], body.get("params"))}
            except SQLAlchemyError as exc:  # a test's query is wrong: say why instead of a bare 500
                raise ValueError(str(exc.orig if getattr(exc, "orig", None) else exc).splitlines()[0]) from None

        def age_operations(body):
            """Time travel instead of sleeping: move unresolved advertising operations' attempt time back (bounded), so the
            product's own minimum age before a read-only reconciliation (RECONCILE_MIN_AGE) has passed."""
            from sqlalchemy import text

            seconds = int(body.get("seconds", 0))
            if not 0 < seconds <= 3600:
                raise ValueError("seconds must be between 1 and 3600")
            with stack.app.state.engine.begin() as conn:
                # Every operation of an affected draft moves by the same amount, so their order (the product shows the
                # newest by attempt time) is unchanged: only the elapsed time since the ambiguous write grows.
                unresolved = conn.execute(text(
                    "SELECT count(*) FROM ads_operations WHERE state IN ('unknown', 'reconciliation_required') "
                    "AND attempt_started_at IS NOT NULL")).scalar_one()
                conn.execute(text(
                    "UPDATE ads_operations SET attempt_started_at = attempt_started_at - make_interval(secs => :s), "
                    "created_at = created_at - make_interval(secs => :s) "
                    "WHERE draft_id IN (SELECT draft_id FROM ads_operations WHERE state IN ('unknown', 'reconciliation_required') "
                    "AND attempt_started_at IS NOT NULL AND draft_id IS NOT NULL)"), {"s": seconds})
                moved = unresolved
            return {"moved": moved}

        def seed_unit9(_body):
            """Unit 9 journeys: add their fixed synthetic leads to Alpha (once per reset database)."""
            from sqlalchemy.orm import Session

            from e2e import seed

            with Session(stack.app.state.engine) as db, db.begin():
                return seed.seed_unit9(db)

        def integration_mode(body):
            """Wave 0 B5 journeys: switch this API process between read_only and live (reset restores live)."""
            from app.services import demo_policy

            mode = body.get("mode")
            if mode not in ("read_only", "live"):
                raise ValueError("mode must be read_only or live")
            demo_policy._mode = mode
            return {"mode": mode}

        def seed_unit11(_body):
            """Unit 11 journeys: synced dashboard rows for Alpha and one Beta ad (once per reset database)."""
            from sqlalchemy.orm import Session

            from e2e import seed

            with Session(stack.app.state.engine) as db, db.begin():
                return seed.seed_unit11(db)

        def seed_unit10(_body):
            """Unit 10 journeys: synced Instagram / Facebook rows for Alpha and one Beta row (once per reset database)."""
            from sqlalchemy.orm import Session

            from e2e import seed

            with Session(stack.app.state.engine) as db, db.begin():
                return seed.seed_unit10(db)

        def config(body):
            allowed = {"meta_grant_revocation_enabled"}
            update = {k: v for k, v in body.items() if k in allowed}
            if set(body) - allowed:
                raise ValueError(f"only {sorted(allowed)} may change during a run")
            stack.app.state.settings = stack.base_settings.model_copy(update=update)
            return {"updated": sorted(update)}

        def probe(body):
            """Prove the guard from inside the API process with synthetic, never-contacted destinations (RFC 5737 / .invalid).
            Its own refusals are returned and taken out of the run's log: they are deliberate, not a leak by the product."""
            import socket

            import httpx

            start = len(stack.log.snapshot())
            outcomes = {}
            for url in body.get("urls", []):
                try:
                    with httpx.Client(timeout=2) as client:
                        client.get(url)
                    outcomes[url] = "reached"
                except isolation.E2ENetworkBlocked:
                    outcomes[url] = "blocked"
                except httpx.HTTPError as exc:
                    outcomes[url] = f"error:{exc.__class__.__name__}"
            for host, port in body.get("sockets", []):
                key = f"socket://{host}:{port}"
                try:
                    socket.create_connection((host, int(port)), timeout=2).close()
                    outcomes[key] = "reached"
                except isolation.E2ENetworkBlocked:
                    outcomes[key] = "blocked"
                except OSError as exc:
                    outcomes[key] = f"error:{exc.__class__.__name__}"
            with stack.log.lock:
                logged = stack.log.blocked[start:]
                del stack.log.blocked[start:]
            return {"outcomes": outcomes, "logged": logged}

        def sessions(body):
            """Server-side session end for one synthetic user: ``revoke`` (as an admin action would) or ``expire``."""
            from sqlalchemy import update
            from sqlalchemy.orm import Session

            from app.models import AuthSession, User
            from app.services.auth import revoke_sessions
            from app.services.common import utcnow

            with Session(stack.app.state.engine) as db, db.begin():
                user = db.query(User).filter(User.email == body["email"]).one()
                if body.get("action") == "expire":
                    past = utcnow() - timedelta(minutes=1)
                    db.execute(update(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
                               .values(idle_expires_at=past))
                    return {"expired": True}
                return {"revoked": revoke_sessions(db, user_id=user.id, reason="e2e_admin_revocation")}

        def credential_check(_body):
            """One run of the scheduled credential check (beat task ``nadia.credentials.check``) against the mock."""
            from app.services.credentials import health as credential_health

            return {"result": str(credential_health.run_due_checks(stack.app.state.session_factory, stack.app.state.settings))}

        def shutdown(_body):
            for server in stack.servers:
                server.should_exit = True
            return {"stopping": True}

        return Starlette(routes=[
            Route("/__provider/{host}/{path:path}", mock_meta.provider, methods=["GET", "POST", "DELETE", "PUT"]),
            Route("/__control/health", guarded(health), methods=["GET"]),
            Route("/__control/reset", guarded(reset), methods=["POST"]),
            Route("/__control/mock/requests", guarded(requests_), methods=["GET"]),
            Route("/__control/mock/scenario", guarded(scenario), methods=["POST"]),
            Route("/__control/network", guarded(network), methods=["GET"]),
            Route("/__control/sql", guarded(sql), methods=["POST"]),
            Route("/__control/config", guarded(config), methods=["POST"]),
            Route("/__control/probe", guarded(probe), methods=["POST"]),
            Route("/__control/sessions", guarded(sessions), methods=["POST"]),
            Route("/__control/jobs/credential-check", guarded(credential_check), methods=["POST"]),
            Route("/__control/clock/ads-operations", guarded(age_operations), methods=["POST"]),
            Route("/__control/seed/unit9-leads", guarded(seed_unit9), methods=["POST"]),
            Route("/__control/seed/unit10-synced", guarded(seed_unit10), methods=["POST"]),
            Route("/__control/seed/unit11-dashboard", guarded(seed_unit11), methods=["POST"]),
            Route("/__control/integration-mode", guarded(integration_mode), methods=["POST"]),
            Route("/__control/shutdown", guarded(shutdown), methods=["POST"]),
        ])


def synthetic_revocation_transport(control_port: int):
    import httpx

    forward = httpx.Client(trust_env=False, timeout=None)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host != "graph.facebook.com":
            raise httpx.ConnectError(f"synthetic transport serves graph.facebook.com only, not {request.url.host}")
        timeout = request.extensions.get("timeout") or {}
        upstream = forward.request(request.method, f"http://127.0.0.1:{control_port}/__provider/graph.facebook.com{request.url.raw_path.decode()}",
                                   headers={k: v for k, v in request.headers.items() if k.lower() in ("authorization", "content-type")},
                                   content=request.content, timeout=httpx.Timeout(timeout.get("read") or 3.0))
        return httpx.Response(upstream.status_code, headers={"content-type": upstream.headers.get("content-type", "application/json")},
                              content=upstream.content)

    return httpx.MockTransport(handler)


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s e2e %(levelname)s %(name)s: %(message)s")
    try:
        cfg = isolation.preflight()
        isolation.verify_database(cfg)
    except isolation.IsolationError as exc:
        print(f"E2E isolation check failed: {exc}", file=sys.stderr)
        return 2
    stack = Stack(cfg)
    isolation.install_network_guard(cfg.control_port, stack.log)

    import app.core.config as config_module

    settings = build_settings(cfg)
    config_module.get_settings = lambda: settings  # every later `from app.core.config import get_settings` gets this
    stack.base_settings = settings

    import uvicorn

    from app.main import create_app

    prepared = stack.prepare_database()
    app = create_app(settings)
    app.state.job_dispatcher = lambda job_id, countdown=0.0: stack.dispatched.append({"jobId": str(job_id), "countdown": countdown})
    # Unit 6 sends a grant revocation only through an injected httpx.MockTransport (its fence against live DELETEs). The
    # harness injects one that forwards to the synthetic provider over loopback, so the real client, timeout handling and
    # outcome classification run unchanged.
    app.state.revocation_transport = synthetic_revocation_transport(cfg.control_port)
    stack.app = app

    control = uvicorn.Server(uvicorn.Config(stack.control_app(), host="127.0.0.1", port=cfg.control_port, log_level="warning",
                                            access_log=False, lifespan="off"))
    api = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg.api_port, log_level="warning", access_log=False,
                                        proxy_headers=False))
    stack.servers = [control, api]
    threading.Thread(target=control.run, name="e2e-control", daemon=True).start()
    print(json.dumps({"event": "ready", **prepared}), flush=True)
    api.run()
    control.should_exit = True
    return 0


if __name__ == "__main__":
    sys.exit(main())
