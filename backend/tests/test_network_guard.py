"""Unit 5 (T-4): the test suite can never reach a real provider. These tests prove the session-wide guard in
``tests/conftest.py`` **without contacting any real host**: every refused request is refused before name resolution
or a socket connect (both are recorded and must stay empty), and only synthetic values are used.

Covered: httpx sync + async real transports, the Python socket layer (``getaddrinfo``, ``connect``, ``connect_ex``)
that ``urllib`` / ``requests`` / raw sockets use, and Meta clients built without a mock transport. Still working:
``httpx.MockTransport`` (sync + async), the Starlette test client, the disposable PostgreSQL (libpq) and loopback
sockets. Not covered by this guard: C-extension networking other than libpq (none is used by NADIA's code) and
separate OS processes (no test starts one; the Celery tasks run inline in the test process).
"""

from __future__ import annotations

import asyncio
import pathlib
import socket
import urllib.error
import urllib.request

import httpx
import pytest
from sqlalchemy import text

from .conftest import RealNetworkBlocked, make_settings

BACKEND = pathlib.Path(__file__).resolve().parents[1]
SYNTHETIC = "synthetic-not-a-token"


@pytest.fixture
def no_wire(monkeypatch):
    """Record any name resolution / connect that would reach the OS below the guard (must stay empty)."""
    seen: list = []
    import tests.conftest as _c  # noqa: F401 - the guard is installed by the autouse session fixture

    guard_getaddrinfo, guard_connect = socket.getaddrinfo, socket.socket.connect

    def spy_getaddrinfo(host, *a, **k):
        seen.append(("dns", host))
        return guard_getaddrinfo(host, *a, **k)

    def spy_connect(self, address):
        seen.append(("connect", address))
        return guard_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", spy_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", spy_connect)
    return seen


def test_unmocked_sync_httpx_to_meta_is_refused_before_transmission(no_wire):
    with httpx.Client() as client, pytest.raises(RealNetworkBlocked, match="graph.facebook.com"):
        client.get("https://graph.facebook.com/v26.0/me/adaccounts", headers={"Authorization": f"Bearer {SYNTHETIC}"})
    assert no_wire == []  # refused inside the transport: no DNS lookup, no connection


def test_unmocked_async_httpx_is_refused_before_transmission(no_wire):
    async def call():
        async with httpx.AsyncClient() as client:
            await client.post("https://graph.facebook.com/v26.0/act_1/campaigns", json={"name": "synthetic"})

    with pytest.raises(RealNetworkBlocked):
        asyncio.run(call())
    # asyncio's own event-loop socket pair on Windows connects to 127.0.0.1: not network traffic.
    assert [w for w in no_wire if w[0] == "dns" or w[1][0] not in ("127.0.0.1", "::1")] == []


def test_other_http_stacks_are_refused_at_name_resolution():
    with pytest.raises((RealNetworkBlocked, urllib.error.URLError)) as exc:
        urllib.request.urlopen("https://graph.facebook.com/v26.0/me", timeout=1)  # noqa: S310 - refused before DNS
    assert "real host" in str(exc.value) or isinstance(getattr(exc.value, "reason", None), RealNetworkBlocked)
    with pytest.raises(RealNetworkBlocked):
        socket.getaddrinfo("graph.instagram.com", 443)
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RealNetworkBlocked):
            raw.connect(("157.240.0.1", 443))  # an address literal: refused before any packet
        with pytest.raises(RealNetworkBlocked):
            raw.connect_ex(("157.240.0.2", 443))
    finally:
        raw.close()


def test_meta_clients_without_a_mock_transport_are_refused(no_wire, provider_write_scope):
    from app.services.ads.studio.meta import MetaConfig, MetaPublishError, MetaStudioClient

    client = MetaStudioClient(MetaConfig(token=SYNTHETIC, api_version="v26.0", account_id="act_1", page_id=""))  # no transport
    try:
        with pytest.raises((RealNetworkBlocked, MetaPublishError)) as exc:
            client.account_health()
        assert not isinstance(exc.value, MetaPublishError) or "Could not reach" in exc.value.safe_message
    finally:
        client.close()
    assert no_wire == []


def test_mock_transports_and_local_infrastructure_keep_working(db_url):
    seen = []
    mock = httpx.MockTransport(lambda r: seen.append(str(r.url)) or httpx.Response(200, json={"ok": True}))
    with httpx.Client(transport=mock) as client:
        assert client.get("https://graph.facebook.com/v26.0/me").json() == {"ok": True}

    async def async_call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"a": 1}))) as c:
            return (await c.get("https://example.invalid/x")).json()

    assert asyncio.run(async_call()) == {"a": 1} and len(seen) == 1
    from sqlalchemy import create_engine

    engine = create_engine(db_url, connect_args={"connect_timeout": 3})  # the disposable local test PostgreSQL
    try:
        with engine.connect() as c:
            assert c.execute(text("SELECT 1")).scalar() == 1
    finally:
        engine.dispose()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)  # loopback sockets (e.g. Redis) are allowed
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.connect(listener.getsockname())
    finally:
        probe.close()
        listener.close()
    assert make_settings(db_url).app_env == "test"


def test_no_test_starts_another_process_that_would_escape_the_guard():
    offenders = [p.name for p in (BACKEND / "tests").glob("*.py") if p.name != "test_network_guard.py" and any(
        token in p.read_text(encoding="utf-8") for token in ("subprocess", "multiprocessing", "os.system(", "Popen"))]
    assert offenders == []
