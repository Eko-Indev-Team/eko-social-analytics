"""P0-7: the audit trail records where a change came from, truthfully.

* origin names the channel and APP_ENV (never a hard-coded "local development");
* response_status is the real HTTP status of the request, stored after the response;
* IP, user agent and request id come from the request; background work has none;
* no secret (session token, CSRF token) is ever stored on an audit row.
"""

from __future__ import annotations

import logging
import pathlib
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import middleware
from app.core.request_context import BACKGROUND_STATUS, PENDING_RESPONSE, AuditRequestContext, audit_context_var
from app.models import ActivityEvent, Workspace
from app.services import audit

from .conftest import DEV_WORKSPACE, api, make_app, sign_in

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _row(**kw) -> dict:
    return {**dict(workspace_id=DEV_WORKSPACE, category="settings", kind="Test", kind_icon="info", kind_tone="neutral", title="t", summary="s",
                   narrative="n", target={"label": "x", "to": "/", "module": "Test"}, actor_id="mem-x", payload={}), **kw}


class _Db:
    def __init__(self) -> None:
        self.added: list = []

    def add(self, obj) -> None:
        self.added.append(obj)


# ------------------------------------------------------------------------------------------------- unit
def test_origin_names_the_channel_and_the_real_environment(monkeypatch):
    monkeypatch.setattr("app.core.config.get_settings", lambda: SimpleNamespace(app_env="production"))
    assert audit.origin_label() == "NADIA worker · production"  # no request context: background work
    assert audit.origin_label("agents") == "NADIA agents · production"
    token = audit_context_var.set(AuditRequestContext(app_env="production"))
    try:
        assert audit.origin_label() == "NADIA API · production"
    finally:
        audit_context_var.reset(token)
    assert "local development" not in audit.origin_label()


def test_background_rows_say_so_and_carry_no_request_fields(monkeypatch):
    monkeypatch.setattr("app.core.config.get_settings", lambda: SimpleNamespace(app_env="production"))
    event = audit.record_activity(_Db(), **_row())
    assert event.response_status == BACKGROUND_STATUS and event.origin == "NADIA worker · production"
    assert event.ip_address is None and event.user_agent is None and event.request_id is None


def test_request_rows_carry_provenance_and_wait_for_the_real_status():
    ctx = AuditRequestContext(ip_address="203.0.113.7", user_agent="Mozilla/5.0 test", request_id="req12345", app_env="production")
    token = audit_context_var.set(ctx)
    try:
        event = audit.record_activity(_Db(), **_row())
        explicit = audit.record_activity(_Db(), response_status="202 Accepted", **_row())
    finally:
        audit_context_var.reset(token)
    assert event.response_status == PENDING_RESPONSE and event.origin == "NADIA API · production"
    assert (event.ip_address, event.user_agent, event.request_id) == ("203.0.113.7", "Mozilla/5.0 test", "req12345")
    assert ctx.event_ids == [event.id]  # only rows waiting for the status are finalised after the response
    assert explicit.response_status == "202 Accepted"


# --------------------------------------------------------------------------------------------- DB-backed
def _latest(connection, title: str) -> ActivityEvent:
    with Session(bind=connection) as s:
        return s.scalars(select(ActivityEvent).where(ActivityEvent.title == title).order_by(ActivityEvent.occurred_at.desc())).first()


def test_api_write_stores_real_status_ip_user_agent_and_request_id(client, connection):
    settings = client.get(api("/settings")).json()
    settings["general"]["displayName"] = "Eko India (audited)"
    response = client.put(api("/settings"), json=settings, headers={"User-Agent": "NADIA-audit-test/1.0", "X-Request-ID": "audit-req-0001"})
    assert response.status_code == 200 and response.headers["x-request-id"] == "audit-req-0001"
    row = _latest(connection, "Workspace Settings Updated")
    assert row.response_status == "200 OK"
    assert row.origin == "NADIA API · test" and "local development" not in row.origin
    # TestClient's peer is the name "testclient", not an IP address: nothing that is not an IP is ever stored.
    assert row.user_agent == "NADIA-audit-test/1.0" and row.request_id == "audit-req-0001" and row.ip_address is None
    listed = client.get(api("/activity"), params={"limit": 1}).json()[0]
    assert listed["responseStatus"] == "200 OK" and listed["requestId"] == "audit-req-0001" and listed["userAgent"] == "NADIA-audit-test/1.0"


def test_audit_rows_never_store_session_or_csrf_tokens(client, connection):
    settings = client.get(api("/settings")).json()
    settings["general"]["displayName"] = "Eko India (secret check)"
    assert client.put(api("/settings"), json=settings).status_code == 200
    row = _latest(connection, "Workspace Settings Updated")
    secrets = [v for v in client.cookies.values()] + [client.headers["X-CSRF-Token"]]
    stored = " ".join(str(v) for v in (row.origin, row.user_agent, row.request_id, row.ip_address, row.payload, row.narrative, row.response_status))
    assert secrets and not any(s and s in stored for s in secrets)


def test_rolled_back_write_leaves_no_audit_row(client, connection):
    settings = client.get(api("/settings")).json()
    settings["sync"]["intervalHours"] = 5  # invalid: 422 before anything is written
    with Session(bind=connection) as s:
        before = s.scalar(select(ActivityEvent.id).order_by(ActivityEvent.occurred_at.desc()).limit(1))
    assert client.put(api("/settings"), json=settings).status_code == 422
    with Session(bind=connection) as s:
        after = s.scalar(select(ActivityEvent.id).order_by(ActivityEvent.occurred_at.desc()).limit(1))
    assert after == before


# ------------------------------------------------------------------------------- final review regressions
def _settings_put(client, name: str, **headers):
    settings = client.get(api("/settings")).json()
    settings["general"]["displayName"] = name
    return client.put(api("/settings"), json=settings, headers=headers)


def test_audit_row_and_mutation_commit_or_roll_back_together(connection):
    """The audit row is added to the caller's session: a rollback after the write removes both."""
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        before = s.get(Workspace, DEV_WORKSPACE).name
        s.get(Workspace, DEV_WORKSPACE).name = "Renamed, then rolled back"
        event = audit.record_activity(s, **_row(title="rollback-probe"))
        s.flush()
        assert s.get(ActivityEvent, event.id) is not None
        s.rollback()
    with Session(bind=connection) as s:
        assert s.get(Workspace, DEV_WORKSPACE).name == before
        assert s.scalar(select(ActivityEvent.id).where(ActivityEvent.title == "rollback-probe")) is None


def test_client_ip_is_the_peer_address_and_forwarded_headers_from_a_client_are_ignored(connection, db_url):
    """The app never reads X-Forwarded-For itself; only the proxy layer may (and nginx overwrites it, below)."""
    app = make_app(connection, db_url)
    with TestClient(app, client=("203.0.113.9", 50123)) as c:
        sign_in(app, c, connection, user_id="usr_test_usr-mansi")
        spoof = {"X-Forwarded-For": "198.51.100.66", "X-Real-IP": "198.51.100.66", "Forwarded": "for=198.51.100.66"}
        assert _settings_put(c, "Eko India (ip check)", **spoof).status_code == 200
    row = _latest(connection, "Workspace Settings Updated")
    assert row.ip_address == "203.0.113.9"


def test_nginx_overwrites_x_forwarded_for_instead_of_appending_the_clients_value():
    """With FORWARDED_ALLOW_IPS="*" uvicorn takes the leftmost X-Forwarded-For entry: nginx must not pass a client's."""
    conf = (pathlib.Path(__file__).resolve().parents[2] / "frontend" / "deploy" / "nginx.conf").read_text(encoding="utf-8")
    directives = [line.split("#")[0].strip() for line in conf.splitlines()]
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in directives
    assert not any("$proxy_add_x_forwarded_for" in d or "$http_x_forwarded_for" in d for d in directives)


def test_outer_proxy_trust_is_configured_only_through_the_validated_entrypoint_snippet():
    """Behind Eko's outer proxy the real client IP comes from nginx realip, trusting only TRUSTED_PROXY_CIDRS."""
    repo = pathlib.Path(__file__).resolve().parents[2]
    conf = (repo / "frontend" / "deploy" / "nginx.conf").read_text(encoding="utf-8")
    directives = [line.split("#")[0].strip() for line in conf.splitlines()]
    assert "include /tmp/nadia-real-ip*.conf;" in directives
    assert not any(d.startswith(("set_real_ip_from", "real_ip_header")) for d in directives)  # never hard-coded
    script = (repo / "frontend" / "deploy" / "15-nadia-real-ip.sh").read_text(encoding="utf-8")
    assert "\r" not in script and script.startswith("#!/bin/sh") and "set -eu" in script
    assert "0.0.0.0/0" in script and "real_ip_recursive on" in script
    dockerfile = (repo / "Dockerfile").read_text(encoding="utf-8")
    assert "frontend/deploy/15-nadia-real-ip.sh /docker-entrypoint.d/15-nadia-real-ip.sh" in dockerfile
    compose = (repo / "docker-compose.yml").read_text(encoding="utf-8")
    assert "TRUSTED_PROXY_CIDRS: ${TRUSTED_PROXY_CIDRS:-}" in compose


def test_user_agent_control_characters_are_removed_and_length_is_bounded():
    assert middleware._clean_user_agent(b"Mozilla\r\nX-Injected: 1\x1b[31m") == "Mozilla X-Injected: 1 [31m"
    assert middleware._clean_user_agent(b"A" * 1000) == "A" * 300
    assert middleware._clean_user_agent(b"\r\n\t") is None
    assert middleware._client_ip({"client": ("2001:db8::1", 1)}) == "2001:db8::1"
    assert middleware._client_ip({"client": ("not-an-ip; DROP", 1)}) is None
    assert middleware._client_ip({"client": None}) is None


def test_request_id_from_the_client_is_used_only_when_safe(client, connection):
    assert _settings_put(client, "Eko India (rid check)", **{"X-Request-ID": "bad id\twith<script>"}).status_code == 200
    row = _latest(connection, "Workspace Settings Updated")
    assert row.request_id and len(row.request_id) == 16 and all(ch in "0123456789abcdef" for ch in row.request_id)


def test_only_team_managers_see_member_ip_and_user_agent(connection, db_url, viewer_client):
    app = make_app(connection, db_url)
    with TestClient(app, client=("203.0.113.10", 50124)) as owner:
        sign_in(app, owner, connection, user_id="usr_test_usr-mansi")
        assert _settings_put(owner, "Eko India (visibility)", **{"User-Agent": "Owner-Browser/2.0", "X-Request-ID": "vis-req-0001"}).status_code == 200
        mine = owner.get(api("/activity"), params={"limit": 1}).json()[0]
    assert (mine["ipAddress"], mine["userAgent"], mine["requestId"]) == ("203.0.113.10", "Owner-Browser/2.0", "vis-req-0001")
    seen = viewer_client.get(api("/activity"), params={"limit": 1})
    assert seen.status_code == 200
    entry = seen.json()[0]
    assert entry["requestId"] == "vis-req-0001"
    assert "ipAddress" not in entry and "userAgent" not in entry


def test_activity_from_another_workspace_is_never_listed(client, connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        other = "ws-audit-other"
        s.add(Workspace(id=other, name="Other", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 11, 1),
                        reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1), baseline_end=date(2026, 10, 31),
                        baseline_label="Oct", last_synced_label="never"))
        s.flush()
        s.add(ActivityEvent(id="EVT_API_OTHERWS0001", occurred_at=audit.utcnow(), outcome="success", origin="NADIA API · test",
                            response_status="200 OK", ip_address="198.51.100.77", user_agent="Other-WS/1.0", request_id="other-ws-req1",
                            **{**_row(title="other workspace row"), "workspace_id": other}))
        s.commit()
    listed = client.get(api("/activity"), params={"limit": 1000}).json()
    assert all(e["id"] != "EVT_API_OTHERWS0001" for e in listed)


def test_a_failed_status_update_is_logged_and_never_breaks_the_response(caplog):
    import anyio

    def broken_factory():
        raise RuntimeError("database unavailable")

    scope = {"app": SimpleNamespace(state=SimpleNamespace(session_factory=broken_factory))}
    with caplog.at_level(logging.WARNING, logger="nadia.request"):
        anyio.run(middleware._finalize_audit_status, scope, ["EVT_API_X"], 200)
    assert any("could not store the response status on 1 audit row" in r.getMessage() for r in caplog.records)
