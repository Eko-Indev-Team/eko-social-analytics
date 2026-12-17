"""Test fixtures.

* Tests marked ``db`` need PostgreSQL at ``TEST_DATABASE_URL`` (env var or backend/.env). The
  database is rebuilt with Alembic migrations and seeded once per session; every test then runs
  inside a transaction that is rolled back, so tests never see each other's writes.
  If PostgreSQL is unreachable those tests are SKIPPED (reported as such), never silently passed.
* Unmarked tests run without a database (they point the app at an unreachable URL).
"""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.main import create_app
from app.models import Base
from app.seed.loader import seed_demo_data

BACKEND_DIR = Path(__file__).resolve().parents[1]
UNREACHABLE_DB = "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none"


def _dotenv_value(key: str) -> str | None:
    env_file = BACKEND_DIR / ".env"
    if not env_file.exists():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or _dotenv_value("TEST_DATABASE_URL")


def make_settings(database_url: str, **overrides) -> Settings:
    # The fixtures use @eko.example / @example.com addresses; the email-domain restriction has its own tests (test_signup.py).
    overrides.setdefault("allowed_email_domains", [])
    # Wave 0 B5: production defaults to read-only; the suite exercises writes against mocked Meta, so it opts into live.
    # test_integration_read_only.py covers the default and every read-only refusal.
    overrides.setdefault("nadia_integration_mode", "live")
    return Settings(_env_file=None, database_url=database_url, app_env="test", **overrides)  # type: ignore[call-arg]


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["skip_logging_config"] = True
    os.environ["ALEMBIC_DATABASE_URL"] = url
    return cfg


def reset_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))


DEV_WORKSPACE = "ws-eko-india"
TEST_PASSWORD = "correct-horse-battery-staple-42"
# Seeded (already active) members that get login accounts in the test database: member id → role.
# Viewer accounts are created per test (see ``viewer_client``) so the seeded team list stays unchanged.
TEST_ACCOUNTS = {"usr-mansi": "Owner", "usr-rahul": "Admin", "usr-ananya": "Editor"}


def migrate_and_seed(engine: Engine, url: str) -> None:
    reset_schema(engine)
    command.upgrade(alembic_config(url), "head")
    with Session(engine) as session, session.begin():
        seed_demo_data(session)
        provision_test_accounts(session)


def provision_test_accounts(session: Session) -> None:
    """Login accounts for the seeded Owner, Admin and Editor members."""
    from app.models import TeamMember, User
    from app.services.auth import hash_password

    hashed = hash_password(TEST_PASSWORD)
    for member_id in TEST_ACCOUNTS:
        member = session.get(TeamMember, member_id)
        user = User(id=f"usr_test_{member_id}", email=member.email, name=member.name, password_hash=hashed)
        session.add(user)
        session.flush()
        member.user_id = user.id


def make_workspace_live(connection, workspace_id: str = DEV_WORKSPACE, members: tuple[str, ...] = tuple(TEST_ACCOUNTS)) -> None:
    """Turn the (seeded, demo) dev workspace into a live workspace for this test's transaction only (rolled back).
    Tests of real Meta synchronization and credential checks need one: a demonstration workspace never syncs with Meta
    (``app.services.demo_policy``). The test accounts' member rows become live members; sample rows stay demo rows."""
    from sqlalchemy import update

    from app.models import TeamMember, Workspace, WorkspaceSettings

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(Workspace).where(Workspace.id == workspace_id).values(is_demo=False))
        s.execute(update(WorkspaceSettings).where(WorkspaceSettings.workspace_id == workspace_id).values(is_demo=False))
        s.execute(update(TeamMember).where(TeamMember.id.in_(members)).values(is_demo=False))
        s.commit()


def make_workspace_live_with_data(connection, workspace_id: str = DEV_WORKSPACE) -> None:
    """Like ``make_workspace_live``, but the workspace's sample rows become its live data too (this test's transaction
    only): a live workspace that already holds campaigns, leads and posts, for journeys that combine real Meta sync with
    existing data."""
    from sqlalchemy import update

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:  # unbound: plain Core updates
        for table in Base.metadata.sorted_tables:
            if "is_demo" in table.c and "workspace_id" in table.c:
                s.execute(update(table).where(table.c.workspace_id == workspace_id).values(is_demo=False))
        s.commit()
    make_workspace_live(connection, workspace_id)


@pytest.fixture
def live_dev_workspace_with_data(request):
    """The dev workspace as a live workspace holding the seeded data as live data (``make_workspace_live_with_data``)."""
    if "connection" not in request.fixturenames:
        return None
    make_workspace_live_with_data(request.getfixturevalue("connection"))
    return DEV_WORKSPACE


@pytest.fixture
def live_dev_workspace(request):
    """The dev workspace as a live workspace (see ``make_workspace_live``), for tests that run in the rolled-back test
    transaction (``connection``). Tests that use only ``engine`` (migrations, committed concurrency fixtures) are left
    alone: changing the workspace inside an open transaction would make their DDL / other sessions wait on its locks."""
    if "connection" not in request.fixturenames:
        return None
    make_workspace_live(request.getfixturevalue("connection"))
    return DEV_WORKSPACE


@pytest.fixture
def provider_write_scope():
    """For unit tests that drive a Meta client (mocked transport) directly, outside any service: the provider-write scope a
    live workspace's service would open (DEMO-2 boundary). Services and routes open their own; this never bypasses
    the demo-workspace check of a service, which is tested separately (tests/test_ads_safety.py)."""
    from app.services import demo_policy

    token = demo_policy._scope.set(demo_policy.ProviderWriteScope("ws-test-live", "test"))
    yield
    demo_policy._scope.reset(token)


# ------------------------------------------------------------------------------- no database
@pytest.fixture
def offline_client() -> Iterator[TestClient]:
    """App wired to an unreachable database — for tests that must not need PostgreSQL."""
    app = create_app(make_settings(UNREACHABLE_DB))
    with TestClient(app) as client:
        yield client


# ---------------------------------------------------------------------------------- no real network
class RealNetworkBlocked(RuntimeError):
    pass


@pytest.fixture(autouse=True, scope="session")
def _no_real_network():
    """No test may reach a real host (Meta, AI providers, image services): only ``httpx.MockTransport`` and the
    Starlette test client work. A forgotten mock transport fails loudly instead of calling a real provider (Unit 5)."""
    import httpx

    original, original_async = httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request

    def refuse(self, request):
        if _loopback(request.url.host):  # a local test server (e.g. the Claude CLI bridge) is not the network
            return original(self, request)
        raise RealNetworkBlocked(f"a test tried to reach the real network ({request.url.host}); use httpx.MockTransport")

    async def refuse_async(self, request):
        if _loopback(request.url.host):
            return await original_async(self, request)
        raise RealNetworkBlocked(f"a test tried to reach the real network ({request.url.host}); use httpx.MockTransport")

    httpx.HTTPTransport.handle_request = refuse
    httpx.AsyncHTTPTransport.handle_async_request = refuse_async
    # Second layer for anything that is not httpx (urllib, requests, raw sockets): Python-level name resolution and
    # socket connects are allowed only for loopback (the disposable test PostgreSQL is reached by libpq, Redis by a local
    # socket). libpq's own C-level connection is not affected by this layer; it only ever targets TEST_DATABASE_URL.
    original_getaddrinfo, original_connect, original_connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex

    def getaddrinfo(host, *args, **kwargs):
        if not _loopback(host):
            raise RealNetworkBlocked(f"a test tried to resolve a real host ({host})")
        return original_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _loopback(address[0]):
            raise RealNetworkBlocked(f"a test tried to open a real connection ({address[0]})")
        return original_connect(self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _loopback(address[0]):
            raise RealNetworkBlocked(f"a test tried to open a real connection ({address[0]})")
        return original_connect_ex(self, address)

    socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex = getaddrinfo, connect, connect_ex
    yield
    httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request = original, original_async
    socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex = original_getaddrinfo, original_connect, original_connect_ex


def _loopback(host) -> bool:
    if host is None:
        return True  # passive / wildcard
    name = host.decode() if isinstance(host, bytes) else str(host)
    if name in ("localhost", "testserver", "testclient"):
        return True
    try:
        return ipaddress.ip_address(name.split("%")[0]).is_loopback
    except ValueError:
        return False


# ---------------------------------------------------------------------------------- database
@pytest.fixture(scope="session")
def db_url() -> str:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not configured — PostgreSQL tests not run")
    return TEST_DATABASE_URL


@pytest.fixture(scope="session")
def engine(db_url: str) -> Iterator[Engine]:
    eng = create_engine(db_url, connect_args={"connect_timeout": 3})
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"PostgreSQL at TEST_DATABASE_URL is unreachable ({exc.__class__.__name__}) — database tests not run")
    migrate_and_seed(eng, db_url)
    yield eng
    eng.dispose()


@pytest.fixture
def connection(engine: Engine):
    """One connection + outer transaction per test; rolled back afterwards."""
    conn = engine.connect()
    outer = conn.begin()
    try:
        yield conn
    finally:
        outer.rollback()
        conn.close()


@pytest.fixture
def db_session(connection) -> Iterator[Session]:
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()


def make_app(connection, db_url: str):
    app = create_app(make_settings(db_url))
    # Requests share the test transaction; their commits become savepoints that are rolled back.
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    return app


def sign_in(app, client: TestClient, connection, *, user_id: str, workspace_id: str = DEV_WORKSPACE) -> TestClient:
    """Creates a real server-side session (as /auth/login would) and installs its cookie + CSRF header."""
    from app.core.security import csrf_token_for
    from app.models import User
    from app.services.auth import _new_session

    settings = app.state.settings
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        token, session = _new_session(s, settings, s.get(User, user_id), workspace_id, user_agent="pytest", ip="testclient")
        digest = session.token_hash
        s.commit()
    client.cookies.set(settings.session_cookie_name, token)
    client.headers["X-CSRF-Token"] = csrf_token_for(settings.signing_key, digest)
    return client


@pytest.fixture
def client(connection, db_url: str) -> Iterator[TestClient]:
    """Signed in as Mansi Kanchan, Owner of the development workspace."""
    app = make_app(connection, db_url)
    with TestClient(app) as test_client:
        yield sign_in(app, test_client, connection, user_id="usr_test_usr-mansi")


@pytest.fixture
def anon_client(connection, db_url: str) -> Iterator[TestClient]:
    with TestClient(make_app(connection, db_url)) as test_client:
        yield test_client


@pytest.fixture
def client_as(connection, db_url: str):
    """Factory: ``client_as("usr-rahul")`` → a client signed in as that seeded member's account."""
    opened: list[TestClient] = []

    def _make(member_id: str, workspace_id: str = DEV_WORKSPACE, user_id: str | None = None) -> TestClient:
        app = make_app(connection, db_url)
        test_client = TestClient(app)
        test_client.__enter__()
        opened.append(test_client)
        return sign_in(app, test_client, connection, user_id=user_id or f"usr_test_{member_id}", workspace_id=workspace_id)

    yield _make
    for c in opened:
        c.__exit__(None, None, None)


@pytest.fixture
def empty_client(connection, client: TestClient) -> TestClient:
    """Signed-in client whose workspace exists but holds no data (inside the rolled-back transaction).
    Identity rows (workspace, memberships, users, sessions) are kept — you cannot be signed in without them."""
    keep = {"workspaces", "team_members", "users", "auth_sessions", "invitations"}
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables if t.name not in keep)
    connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    return client


def api(path: str) -> str:
    return f"/api/v1{path}"


@pytest.fixture
def viewer_client(connection, client_as):
    """A Viewer member + account created inside the test transaction, signed in."""
    from app.models import TeamMember, User
    from app.services.auth import hash_password

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        user = User(id="usr_test_viewer", email="viewer@eko.example", name="Vani Viewer", password_hash=hash_password(TEST_PASSWORD))
        s.add(user)
        s.flush()
        s.add(TeamMember(id="usr-viewer", workspace_id=DEV_WORKSPACE, user_id=user.id, name=user.name, email=user.email, role="Analyst",
                         access="Viewer", status="active", last_active_label="Active now", position=99))
        s.commit()
    return client_as("usr-viewer", user_id="usr_test_viewer")


@pytest.fixture(autouse=True)
def _integration_mode_live():
    """Each test starts in live integration mode (B5 tests switch it explicitly); the process mode is restored after."""
    from app.services import demo_policy

    previous = demo_policy._mode
    demo_policy._mode = "live"
    yield
    demo_policy._mode = previous
