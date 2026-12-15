"""Fail-closed isolation for the browser E2E stack.

Three layers, all inside the E2E API process (``python -m e2e.serve``):

1. **Preflight** (:func:`preflight`): refuses to start unless the run identity, the database and the environment are
   provably disposable and synthetic. An environment variable named ``TEST`` is never enough: the database must be a
   loopback server whose ``cluster_name`` is the run's own name (set only by the run's own container), the database
   name must be the run's own, and the server must hold no database that is not part of this run. No NADIA setting may
   come from the process environment or ``backend/.env`` (settings are built explicitly from synthetic values), and any
   provider credential, SMTP, Redis, AI or production URL variable in the environment stops the start.
2. **Host pinning** (:func:`install_network_guard`): every httpx request to a Meta host is rewritten to the local mock
   provider (``/__provider/<host>/<path>``) on loopback; the production clients and their URLs are unchanged. Any other
   non-loopback httpx request is refused before transmission and recorded.
3. **Socket guard**: Python-level ``getaddrinfo`` / ``connect`` / ``connect_ex`` allow loopback only (urllib, requests,
   smtplib, raw sockets). libpq reaches only the verified loopback database.

Not covered here (documented in docs/E2E.md): C-extension networking other than libpq, and other OS processes. The
browser is confined separately (Chromium host-resolver rules + Playwright request blocking); the API starts no
subprocess in this configuration (``AI_PROVIDER=none``, no Celery worker, no Redis).
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit

RUN_ID = re.compile(r"^[a-z0-9]{6,32}$")
SYNTHETIC_MARK = "e2e-synthetic"

# Hosts answered by the local mock provider (Meta Graph / Marketing API, Instagram Graph, the Facebook login dialog).
PINNED_HOSTS = frozenset({"graph.facebook.com", "graph.instagram.com", "api.instagram.com", "www.facebook.com"})

# Environment variables that would carry a real credential, a real destination or a production database. Their mere
# presence stops the start: the orchestrator builds the API's environment from an allow-list, so none should exist.
FORBIDDEN_ENV = re.compile(
    r"^(DATABASE_URL|TEST_DATABASE_URL|ALEMBIC_DATABASE_URL|REDIS_URL|SECRET_KEY|SMTP_.*|META_.*|FACEBOOK_.*|INSTAGRAM_.*|"
    r"GOOGLE_.*|AI_.*|ANTHROPIC_.*|OPENAI_.*|KIOSK_KAI_.*|EKO_SIGNUP_.*|AD_STUDIO_.*|NOTIFICATIONS_.*|BOOTSTRAP_.*|"
    r"HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|http_proxy|https_proxy|all_proxy|PGPASSWORD|PGHOST|PGSERVICE|PGPASSFILE)$"
)


class IsolationError(RuntimeError):
    """The E2E stack would not be isolated; nothing was started."""


class E2ENetworkBlocked(RuntimeError):
    """A request from the E2E API process tried to leave loopback."""


def loopback(host: str | bytes | None) -> bool:
    if host is None:
        return True
    name = host.decode() if isinstance(host, bytes) else str(host)
    if name in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(name.strip("[]").split("%")[0]).is_loopback
    except ValueError:
        return False


@dataclass
class RunConfig:
    run_id: str
    admin_url: str  # psycopg URL of the run container's maintenance database (postgres)
    api_port: int
    control_port: int
    web_origin: str
    demo_origin: str
    control_token: str
    secret_key: str
    fernet_key: str
    seed_password: str  # random per run: the seeded people's password (no fixed credential anywhere)

    @property
    def database(self) -> str:
        return f"nadia_e2e_{self.run_id}"

    @property
    def template(self) -> str:
        return f"nadia_e2e_{self.run_id}_tpl"

    @property
    def cluster_name(self) -> str:
        return f"nadia_e2e_{self.run_id}"

    def url(self, database: str) -> str:
        parts = urlsplit(self.admin_url)
        return parts._replace(path=f"/{database}").geturl()


def _port(name: str, value: str | None) -> int:
    try:
        port = int(value or "")
    except ValueError:
        raise IsolationError(f"{name} must be a port number") from None
    if not 1024 < port < 65536 or port in (5432, 5544, 6379, 8000, 8100):
        raise IsolationError(f"{name}={port} is reserved for development services; use a dedicated E2E port")
    return port


def _origin(name: str, value: str | None) -> str:
    parts = urlsplit(value or "")
    if parts.scheme != "http" or not loopback(parts.hostname) or parts.path not in ("", "/"):
        raise IsolationError(f"{name} must be an http:// loopback origin")
    return f"{parts.scheme}://{parts.netloc}"


def preflight(env: dict[str, str] | None = None) -> RunConfig:
    """Validate the environment of ``python -m e2e.serve`` (no database access yet; see :func:`verify_database`)."""
    env = dict(os.environ if env is None else env)
    forbidden = sorted(k for k in env if FORBIDDEN_ENV.match(k))
    if forbidden:
        raise IsolationError("refusing to start: real-service variables are present in the environment: " + ", ".join(forbidden))
    if env.get("NADIA_E2E") != "1":
        raise IsolationError("refusing to start: NADIA_E2E=1 is required (set by the Playwright global setup)")
    run_id = env.get("NADIA_E2E_RUN_ID", "")
    if not RUN_ID.match(run_id):
        raise IsolationError("NADIA_E2E_RUN_ID must be 6-32 lowercase letters or digits")
    admin_url = env.get("NADIA_E2E_ADMIN_DATABASE_URL", "")
    parts = urlsplit(admin_url)
    if parts.scheme != "postgresql+psycopg" or not loopback(parts.hostname) or parts.path != "/postgres":
        raise IsolationError("NADIA_E2E_ADMIN_DATABASE_URL must be postgresql+psycopg://…@127.0.0.1:<port>/postgres")
    _port("database port", str(parts.port))
    if f"{SYNTHETIC_MARK}-" not in (parts.password or ""):
        raise IsolationError("the E2E database password must be a per-run synthetic value")
    secrets_ = {k: env.get(k, "") for k in ("NADIA_E2E_CONTROL_TOKEN", "NADIA_E2E_SECRET_KEY", "NADIA_E2E_SEED_PASSWORD")}
    for key, value in secrets_.items():
        if not value.startswith(f"{SYNTHETIC_MARK}-") or len(value) < 40:
            raise IsolationError(f"{key} must be a per-run synthetic value")
    return RunConfig(
        run_id=run_id, admin_url=admin_url,
        api_port=_port("NADIA_E2E_API_PORT", env.get("NADIA_E2E_API_PORT")),
        control_port=_port("NADIA_E2E_CONTROL_PORT", env.get("NADIA_E2E_CONTROL_PORT")),
        web_origin=_origin("NADIA_E2E_WEB_ORIGIN", env.get("NADIA_E2E_WEB_ORIGIN")),
        demo_origin=_origin("NADIA_E2E_DEMO_ORIGIN", env.get("NADIA_E2E_DEMO_ORIGIN")),
        control_token=secrets_["NADIA_E2E_CONTROL_TOKEN"], secret_key=secrets_["NADIA_E2E_SECRET_KEY"],
        fernet_key=env.get("NADIA_E2E_FERNET_KEY", ""), seed_password=secrets_["NADIA_E2E_SEED_PASSWORD"],
    )


def verify_database(cfg: RunConfig) -> None:
    """The server must be this run's own disposable container: its cluster_name is the run's name and it holds no
    database other than PostgreSQL's own and this run's. A development, CI-shared or production server fails here."""
    import psycopg

    conninfo = cfg.admin_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(conninfo, connect_timeout=5, autocommit=True) as conn:
        cluster = conn.execute("SHOW cluster_name").fetchone()[0]
        if cluster != cfg.cluster_name:
            raise IsolationError(f"refusing to use this PostgreSQL server: cluster_name is {cluster!r}, expected the run's own")
        names = {r[0] for r in conn.execute("SELECT datname FROM pg_database")}
    allowed = {"postgres", "template0", "template1", cfg.database, cfg.template}
    if names - allowed:
        raise IsolationError("refusing to use this PostgreSQL server: it holds databases that are not part of this E2E run")


# ------------------------------------------------------------------------------------------------ network guard
@dataclass
class NetworkLog:
    blocked: list[dict] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def block(self, layer: str, host: str) -> None:
        with self.lock:
            self.blocked.append({"layer": layer, "host": host})

    def snapshot(self) -> list[dict]:
        with self.lock:
            return list(self.blocked)

    def clear(self) -> None:
        with self.lock:
            self.blocked.clear()


def install_network_guard(mock_port: int, log: NetworkLog) -> None:
    """Pin Meta hosts to the local mock and refuse every other non-loopback destination (httpx + Python sockets)."""
    import httpx

    original, original_async = httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request

    def route(request: httpx.Request, content: bytes | None = None) -> httpx.Request:
        host = request.url.host
        if host in PINNED_HOSTS:
            if content is None:
                content = request.read()  # a streamed (e.g. multipart) body is read before it is re-sent
            target = request.url.copy_with(scheme="http", host="127.0.0.1", port=mock_port,
                                           path=f"/__provider/{host}{request.url.path}")
            headers = dict(request.headers)
            headers["host"] = f"127.0.0.1:{mock_port}"
            return httpx.Request(request.method, target, headers=headers, content=content, extensions=request.extensions)
        if loopback(host):
            return request
        log.block("httpx", host)
        raise E2ENetworkBlocked(f"E2E: outbound request to {host} refused (only the local mock provider is reachable)")

    def handle(self, request):
        return original(self, route(request))

    async def handle_async(self, request):
        content = await request.aread() if request.url.host in PINNED_HOSTS else None
        return await original_async(self, route(request, content))

    httpx.HTTPTransport.handle_request = handle
    httpx.AsyncHTTPTransport.handle_async_request = handle_async

    original_getaddrinfo, original_connect, original_connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex

    def getaddrinfo(host, *args, **kwargs):
        if not loopback(host):
            log.block("dns", str(host))
            raise E2ENetworkBlocked(f"E2E: name resolution of {host} refused")
        return original_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not loopback(address[0]):
            log.block("socket", str(address[0]))
            raise E2ENetworkBlocked(f"E2E: connection to {address[0]} refused")
        return original_connect(self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not loopback(address[0]):
            log.block("socket", str(address[0]))
            raise E2ENetworkBlocked(f"E2E: connection to {address[0]} refused")
        return original_connect_ex(self, address)

    socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex = getaddrinfo, connect, connect_ex
