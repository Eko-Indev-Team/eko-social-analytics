"""P1-19. Synthetic identities only. No network even for the simulated successful DELETE."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import uuid4

import httpx
import pytest
from alembic import command
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.tenancy import bind_workspace
from app.models import CredentialRevocation, FacebookPage, Workspace
from app.services.common import utcnow
from app.services.credentials import revocation as r
from app.services.demo_policy import ProviderWriteUnscoped
from .conftest import DEV_WORKSPACE, alembic_config, api, make_settings
from .test_facebook import (  # noqa: F401
    APP_ID, APP_SECRET, LOGIN_USER_ID, connect, fb_app, fb_client_as, graph, owner, viewer,
)

pytestmark = [pytest.mark.usefixtures("live_dev_workspace")]


@pytest.mark.parametrize("code,body,state", [
    (200, True, "confirmed"), (200, {"success": True}, "confirmed"), (200, {}, "unknown"),
    (200, {"success": True, "error": {}}, "unknown"), (500, True, "unknown"), (408, {}, "unknown"),
    (403, {"error": {"code": 200, "message": "sensitive"}}, "failed"), (302, {}, "unknown"),
])
def test_outcomes(code, body, state):
    result = r.classify(httpx.Response(code, json=body))
    assert result.outcome == state and "sensitive" not in repr(result)


def test_provider_boundary(db_url):
    with r.RevocationClient(make_settings(db_url)) as client, pytest.raises(ProviderWriteUnscoped):
        client.revoke("123")


def test_history_scoped(owner, viewer):
    assert viewer.get(api("/revocations")).status_code == 403
    assert owner.get(api("/revocations")).json() == []
    assert owner.get(api("/revocations/preview/facebook_page/missing")).status_code == 404


def test_shared_last_and_manual(owner, connection):
    first, second = connect(owner)
    url = api("/revocations/preview/facebook_page/")
    assert owner.get(url + first).json()["revocation"]["shared"]
    for pid, state in [(first, "skipped_shared"), (second, "local_only")]:
        res = owner.delete(api("/facebook/pages/" + pid))
        assert res.status_code == 200, res.text
        assert res.json()["revocation"]["state"] == state
    history = owner.get(api("/revocations")).json()
    assert len(history) == 2 and LOGIN_USER_ID not in str(history)
    rid = next(e["id"] for e in history if e["state"] == "local_only")
    endpoint = api(f"/revocations/{rid}/resolve")
    assert owner.post(endpoint, json={}).status_code == 422
    result = owner.post(endpoint, json={"confirm": True, "statement": "do-not-save-private-input"})
    assert result.json()["evidenceKind"] == "human" and "do-not-save" not in result.text
    assert owner.post(endpoint, json={"confirm": True, "statement": "already resolved"}).status_code == 409


@pytest.fixture
def live_workspaces(engine):
    ids = ["rev_" + uuid4().hex for _ in range(2)]
    with Session(engine) as db:
        template = db.get(Workspace, DEV_WORKSPACE)
        for wid in ids:
            values = {c.name: getattr(template, c.name) for c in Workspace.__table__.columns}
            db.add(Workspace(**{**values, "id": wid, "name": wid, "is_demo": False}))
        db.commit()
    try:
        yield ids
    finally:
        with engine.begin() as conn:
            conn.execute(delete(Workspace).where(Workspace.id.in_(ids)))


def page(wid, subject, status="connected"):
    return FacebookPage(id=wid, workspace_id=wid, page_id=wid, provider_user_id=subject, name="Synthetic",
                        connected_at=utcnow(), status=status, credential_generation=4,
                        token_ciphertext="mock" if status == "connected" else None)


def pending(wid, subject):
    return CredentialRevocation(id=wid, workspace_id=wid, connection_kind="facebook_page", connection_id=wid,
                                connection_label="Synthetic", contract="facebook_user_permissions", state="pending",
                                credential_generation=4, subject=subject, grant_hash=r.grant_hash(APP_ID, subject), requested=True)


def test_cross_workspace(engine, db_url, live_workspaces):
    a, b = live_workspaces
    with Session(engine) as db:
        db.add_all([page(a, "123"), page(b, "123")])
        db.commit()
        bind_workspace(db, a)
        out = r.preview(db, make_settings(db_url, facebook_app_id=APP_ID), "facebook_page", a, workspace_id=a)
        assert out["revocation"]["shared"] and not out["revocation"]["shared_in_workspace"]
        assert b not in str(out)
        assert db.get(FacebookPage, b) is None


@pytest.mark.parametrize("timeout", [False, True])
def test_commit_grant_lock_and_reconnect(engine, db_url, live_workspaces, timeout):
    a, b = live_workspaces
    settings = make_settings(db_url, facebook_app_id=APP_ID, facebook_app_secret=APP_SECRET, meta_grant_revocation_enabled=True)
    start = utcnow()
    with Session(engine) as db:
        db.add_all([page(a, "123", "disconnected"), pending(a, "123")])
        db.commit()
    entered, release, waiting = Event(), Event(), Event()
    calls = []

    def send(req):
        calls.append(req.method)
        assert "access_token" not in str(req.url)
        with Session(engine) as other:
            assert other.get(FacebookPage, a).token_ciphertext is None
            assert other.get(CredentialRevocation, a).state == "in_progress"
        entered.set()
        assert release.wait(10)
        if timeout:
            raise httpx.ReadTimeout("sensitive")
        return httpx.Response(200, json=True)

    def sender():
        with Session(engine) as db:
            bind_workspace(db, a)
            return r.execute(db, settings, a, transport=httpx.MockTransport(send)).state

    def reconnect():
        with Session(engine) as db:
            bind_workspace(db, b)
            key = r.grant_hash(APP_ID, "123")
            waiting.set()
            r.lock_grant(db, key)
            return r.blocks_reconnect(db, key, start)

    with ThreadPoolExecutor(max_workers=3) as pool:
        sent = pool.submit(sender)
        if not entered.wait(5):
            pytest.fail(str(sent.result()))
        blocked = pool.submit(reconnect)
        duplicate = pool.submit(sender)
        try:
            assert waiting.wait(3) and not blocked.done()
        finally:
            release.set()
        assert sent.result() == ("unknown" if timeout else "confirmed")
        duplicate.result()
        assert blocked.result() == ("grant_revocation_unresolved" if timeout else "grant_revoked")
    assert calls == ["DELETE"]
    with Session(engine) as db:
        row = db.get(CredentialRevocation, a)
        assert "sensitive" not in str(r.revocation_out(row))
        assert not r.revocation_out(row)["can_retry"]


def test_reap_and_rollback(engine, db_url, live_workspaces):
    a, b = live_workspaces
    cfg = alembic_config(db_url)
    with Session(engine) as db:
        row = pending(a, "123")
        row.created_at = utcnow() - timedelta(hours=1)
        second = pending(b, "456")
        second.state, second.lease_expires_at = "in_progress", row.created_at
        db.add_all([row, second])
        db.commit()
    with pytest.raises(RuntimeError, match="Resolve open"):
        command.downgrade(cfg, "b5d2f8a4c6e1")
    assert r.reap_expired(sessionmaker(engine)) == 2
    with Session(engine) as db:
        assert db.get(CredentialRevocation, a).state == "not_sent"
        assert db.get(CredentialRevocation, b).state == "unknown"
        bind_workspace(db, b)
        attested = r.resolve_manually(db, b, member_id="test", member_name="Test", statement="provider settings", confirm=True)
        db.commit()
        assert attested.state == "unknown" and r.revocation_out(attested)["evidence_kind"] == "human"
        assert r.blocks_reconnect(db, attested.grant_hash, utcnow()) == "grant_revocation_unresolved"
        db.rollback()
    with pytest.raises(RuntimeError, match="Resolve open"):
        command.downgrade(cfg, "b5d2f8a4c6e1")
    # Separate the rollback fixture from the unresolved transmission above.
    with Session(engine) as db:
        db.delete(db.get(CredentialRevocation, b))
        db.flush()
        local = pending(b, "789")
        local.state, local.subject = "local_only", None
        db.add(local)
        db.flush()
        bind_workspace(db, b)
        r.resolve_manually(db, b, member_id="test", member_name="Test", statement="provider settings", confirm=True)
        db.commit()
    try:
        command.downgrade(cfg, "b5d2f8a4c6e1")
    finally:
        command.upgrade(cfg, "head")
    with Session(engine) as db:
        assert set(db.scalars(text("SELECT version_num FROM alembic_version"))) == {"f1a3c5e7b9d2"}
        assert set(db.scalars(select(CredentialRevocation.state))) == {"not_sent", "manually_resolved"}


def test_ads_guard_and_preservation(connection, db_url):
    from app.services.ads import operations
    with Session(connection) as db:
        bind_workspace(db, DEV_WORKSPACE)
        for name in ("pending", "unknown", "in_progress"):
            operations.begin(db, workspace_id=DEV_WORKSPACE, operation="pause", target_key=name, draft_id=None, request={},
                             idempotency_key=name, member_id=None, credential={"kind": "facebook_business"})
        from app.models import AdsOperation
        ops = list(db.scalars(select(AdsOperation)))
        for op in ops:
            op.state = op.target_key
        db.flush()
        impact = r.ads_impact(db, make_settings(db_url), "facebook_business", None, workspace_id=DEV_WORKSPACE, lock=True)
        assert len(impact["open_operations"]) == 3 and impact["ads_may_continue"]
        with pytest.raises(r.DisconnectConfirmationRequired):
            r.require_confirmation(impact, False)
        plan = r.Plan("facebook_business", DEV_WORKSPACE, "test", DEV_WORKSPACE, r.CONTRACTS["business_integration"])
        r.protect_ad_operations(db, impact, plan)
        assert {op.target_key: op.state for op in ops} == {
            "pending": "rejected", "unknown": "reconciliation_required", "in_progress": "in_progress"}
        stale = next(op for op in ops if op.state == "in_progress")
        stale.lease_expires_at = utcnow() - timedelta(minutes=10)
        db.flush()
        assert operations.reap_expired(db) == 1
        assert stale.state == "reconciliation_required" and stale.next_reconcile_at is None


def test_last_disconnect_sends_once(fb_client_as):
    sent = []
    client = fb_client_as(meta_grant_revocation_enabled=True)
    def mock(request):
        sent.append(request.method)
        return httpx.Response(200, json=True)
    client.app.state.revocation_transport = httpx.MockTransport(mock)
    first, second = connect(client)
    for pid, state in [(first, "skipped_shared"), (second, "confirmed")]:
        preview = client.get(api("/revocations/preview/facebook_page/" + pid)).json()
        generation = preview["revocation"]["generation"]
        assert client.delete(api(f"/facebook/pages/{pid}?revoke=true&generation={generation + 1}")).status_code == 409
        result = client.delete(api(f"/facebook/pages/{pid}?revoke=true&generation={generation}"))
        assert result.json()["revocation"]["state"] == state
    assert sent == ["DELETE"]


@pytest.mark.parametrize("failure", ["timeout", "refused"])
def test_human_resolution_never_replays_unknown(fb_client_as, failure):
    owner_client = fb_client_as(meta_grant_revocation_enabled=True)
    calls = []
    def send(request):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        if failure == "timeout":
            raise httpx.ReadTimeout("private")
        return httpx.Response(403, json={"error": {"code": 200, "message": "private"}})
    owner_client.app.state.revocation_transport = httpx.MockTransport(send)
    first, last = connect(owner_client)
    owner_client.delete(api("/facebook/pages/" + first))
    generation = owner_client.get(api("/revocations/preview/facebook_page/" + last)).json()["revocation"]["generation"]
    res = owner_client.delete(api(f"/facebook/pages/{last}?revoke=true&generation={generation}"))
    row = res.json()["revocation"]
    assert row["state"] == ("unknown" if failure == "timeout" else "failed")
    assert "private" not in res.text
    url = api("/revocations/" + row["id"])
    if failure == "timeout":
        assert owner_client.post(url + "/retry", json={"confirm": True}).status_code == 409
        assert owner_client.post(url + "/check").json()["state"] == "unknown"
    assert owner_client.post(url + "/resolve", json={"confirm": True, "statement": "provider settings"}).json()["evidenceKind"] == "human"
    assert calls.count("DELETE") == 1


def test_generation_mismatch_retires_pending(engine, live_workspaces, db_url):
    a, _ = live_workspaces
    settings = make_settings(db_url, facebook_app_id=APP_ID, facebook_app_secret=APP_SECRET, meta_grant_revocation_enabled=True)
    with Session(engine) as db:
        changed = page(a, "123", "disconnected")
        changed.credential_generation += 1
        db.add_all([changed, pending(a, "123")])
        db.commit()
        bind_workspace(db, a)
        result = r.execute(db, settings, a, transport=httpx.MockTransport(lambda _: pytest.fail("sent")))
        assert (result.state, result.reason) == ("not_sent", "credential_changed")


def test_recovery_between_intent_and_transmit(engine, live_workspaces, db_url, monkeypatch):
    a, _ = live_workspaces
    settings = make_settings(db_url, facebook_app_id=APP_ID, facebook_app_secret=APP_SECRET, meta_grant_revocation_enabled=True)
    with Session(engine) as db:
        db.add_all([page(a, "123", "disconnected"), pending(a, "123")])
        db.commit()
        bind_workspace(db, a)
        lock = r.lock_grant
        count = 0
        def delay(session, key):
            nonlocal count
            count += 1
            if count == 2:
                assert r.reap_expired(sessionmaker(engine), now=utcnow() + r.LEASE * 2) == 1
            lock(session, key)
        monkeypatch.setattr(r, "lock_grant", delay)
        result = r.execute(db, settings, a, transport=httpx.MockTransport(lambda _: pytest.fail("stale sender")))
        assert result.state == "unknown"
