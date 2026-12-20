"""Instagram API with Unified login (Meta apps created since late 2026), against a *mocked* Meta.

No real Meta credentials, network access or Instagram account are used: every provider response below is
fabricated test data shaped like the documented responses (developers.facebook.com/documentation/instagram-platform/
instagram-api-with-unified-login). The fixtures and helpers come from ``test_instagram``; ``meta`` is overridden
here with a Facebook-host fake, and every app is built with ``INSTAGRAM_CONFIG_ID`` set.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import InstagramConnection, InstagramMention, InstagramToken
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher
from app.services.instagram.provider import InstagramClient, ProviderError

from .conftest import UNREACHABLE_DB, api
from .test_instagram import (  # noqa: F401 — imported fixtures
    APP_SECRET, FERNET_KEY, IG_ID, LONG, FakeMeta, callback, ig_app, ig_client_as, ig_settings, owner, run_job, signed_request, sync,
)

# Real Meta synchronization only happens in live workspaces (demo_policy): these tests run in a live dev workspace.
pytestmark = [pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.usefixtures("live_dev_workspace")]

CONFIG_ID = "987654321012345"
SUAT = LONG  # the base fake accepts this token on Graph reads
SECOND_IG_ID = "17841400000000002"
SYSTEM_USER_ID = "61550000000001"  # debug_token user_id of the Business Integration System User token
CLIENT_BUSINESS_ID = "880000000000001"  # the client's business portfolio
UNIFIED_SCOPES = ["instagram_basic", "instagram_manage_insights", "instagram_manage_comments", "instagram_manage_messages"]


class FakeUnifiedMeta(FakeMeta):
    """Facebook-host token, debug_token and assigned-accounts endpoints; Graph reads reuse the base fake."""

    def __init__(self) -> None:
        super().__init__()
        self.scopes = list(UNIFIED_SCOPES)
        self.expires_at = 0  # Meta reports 0 for a token that does not expire
        self.data_access_expires_at = 0
        self.token_app_id = "1234567890"
        self.accounts = [{"id": IG_ID, "username": "eko_live_test"}]
        # The Facebook-host IG User node has no user_id / account_type.
        self.profiles = {
            IG_ID: {"id": IG_ID, "username": "eko_live_test", "name": "Eko Live (test)", "followers_count": 1200,
                    "follows_count": 10, "media_count": 3},
            SECOND_IG_ID: {"id": SECOND_IG_ID, "username": "eko_second_test", "followers_count": 50},
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        host, path, params = request.url.host, request.url.path, dict(request.url.params)
        assert host == "graph.facebook.com", f"unexpected host {host}"  # never graph.instagram.com / api.instagram.com
        if path == f"/v26.0/{IG_ID}/tags":
            if params.get("after") == "tag-page-2":
                return httpx.Response(200, json={"data": [
                    {"id": "tag-media-2", "caption": "Second tag", "media_type": "IMAGE", "permalink": "https://instagram.test/t2"},
                    {"id": "tag-media-1", "caption": "Updated tag", "media_type": "IMAGE", "permalink": "https://instagram.test/t1"},
                ]})
            return httpx.Response(200, json={"data": [
                {"id": "tag-media-1", "caption": "Updated tag", "media_type": "IMAGE", "permalink": "https://instagram.test/t1"},
            ], "paging": {"cursors": {"after": "tag-page-2"}, "next": "https://graph.facebook.com/next"}})
        if path == "/v26.0/oauth/access_token":
            self.calls.append(request)
            assert params["client_id"] == "1234567890" and params["client_secret"] == APP_SECRET
            assert params["redirect_uri"] == "https://api.example.test/api/v1/integrations/instagram/callback"
            if params["code"] != "good-code":
                return httpx.Response(400, json={"error": {"message": "Invalid verification code", "type": "OAuthException", "code": 100}})
            return httpx.Response(200, json={"access_token": SUAT, "token_type": "bearer"})
        if path == "/v26.0/debug_token":
            self.calls.append(request)
            assert params["access_token"] == f"1234567890|{APP_SECRET}" and params["input_token"] == SUAT
            return httpx.Response(200, json={"data": {"app_id": self.token_app_id, "type": "SYSTEM_USER", "is_valid": True,
                                                      "expires_at": self.expires_at, "data_access_expires_at": self.data_access_expires_at,
                                                      "scopes": self.scopes, "user_id": SYSTEM_USER_ID}})
        if path == "/v26.0/me" and params.get("fields") == "client_business_id":
            self.calls.append(request)
            assert params["access_token"] == SUAT
            return httpx.Response(200, json={"client_business_id": CLIENT_BUSINESS_ID, "id": SYSTEM_USER_ID})
        if path == "/v26.0/me/assigned_instagram_accounts":
            self.calls.append(request)
            assert params["access_token"] == SUAT
            return httpx.Response(200, json={"data": self.accounts, "paging": {"cursors": {"before": "a", "after": "b"}}})
        if path in (f"/v26.0/{IG_ID}/subscribed_apps", f"/v26.0/{SECOND_IG_ID}/subscribed_apps"):
            self.calls.append(request)
            return httpx.Response(200, json={"success": True})
        if path in (f"/v26.0/{IG_ID}", f"/v26.0/{SECOND_IG_ID}"):
            self.calls.append(request)
            assert "user_id" not in params["fields"] and "account_type" not in params["fields"]
            return httpx.Response(200, json=self.profiles[path.rsplit("/", 1)[1]])
        assert path != "/v26.0/me", "/me is the system user with Unified login, never the Instagram account"
        return super().handle(request)


@pytest.fixture
def meta() -> FakeUnifiedMeta:
    return FakeUnifiedMeta()


UNIFIED = {"instagram_config_id": CONFIG_ID,
           "instagram_redirect_uri": "https://api.example.test/api/v1/integrations/instagram/callback"}


@pytest.fixture
def unified_owner(ig_client_as):
    return ig_client_as("usr-mansi", **UNIFIED)


def start_unified(client) -> str:
    response = client.post(api("/integrations/instagram/connect"))
    assert response.status_code == 200, response.text
    url = urlparse(response.json()["authorizationUrl"])
    assert (url.scheme, url.netloc, url.path) == ("https", "www.facebook.com", "/dialog/oauth")
    query = parse_qs(url.query)
    assert query["client_id"] == ["1234567890"] and query["config_id"] == [CONFIG_ID] and query["response_type"] == ["code"]
    assert query["redirect_uri"] == [UNIFIED["instagram_redirect_uri"]]
    assert "scope" not in query  # permissions come from the dashboard configuration
    return query["state"][0]


def test_configuration_selects_unified_login():
    settings = ig_settings(UNREACHABLE_DB, **UNIFIED)
    assert settings.instagram_enabled and settings.instagram_login_flow == "unified"
    assert settings.instagram_requested_scopes == ["instagram_basic", "instagram_manage_insights", "instagram_manage_comments"]
    assert ig_settings(UNREACHABLE_DB).instagram_login_flow == "instagram"
    assert ig_settings(UNREACHABLE_DB, instagram_config_id="  ").instagram_login_flow == "instagram"  # blank = unset
    with pytest.raises(ValidationError, match="INSTAGRAM_CONFIG_ID"):
        ig_settings(UNREACHABLE_DB, instagram_config_id="my-config")


def test_unified_token_inspection_requires_the_configured_app_and_uses_earliest_expiry(meta):
    client = InstagramClient(ig_settings(UNREACHABLE_DB, **UNIFIED), transport=httpx.MockTransport(meta.handle))
    try:
        meta.expires_at = 2_000_000_000
        meta.data_access_expires_at = 1_900_000_000
        assert client.inspect_token(SUAT).expires_at == meta.data_access_expires_at
        meta.token_app_id = None
        assert not client.inspect_token(SUAT).is_valid
        meta.token_app_id = "1234567890"
        meta.data_access_expires_at = True
        with pytest.raises(ProviderError) as error:
            client.inspect_token(SUAT)
        assert error.value.kind == "bad_response"
    finally:
        client.close()


@pytest.mark.parametrize("live_comments", [False, True])
def test_unified_subscription_uses_the_professional_account(live_comments, provider_write_scope):
    expected = ["comments", "mentions"] + (["live_comments"] if live_comments else [])

    def subscribe(request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.host, request.url.path) == (
            "POST", "graph.facebook.com", f"/v26.0/{IG_ID}/subscribed_apps",
        )
        assert parse_qs(request.content.decode()) == {"subscribed_fields": [",".join(expected)], "access_token": [SUAT]}
        return httpx.Response(200, json={"success": True})

    client = InstagramClient(ig_settings(UNREACHABLE_DB, **UNIFIED), transport=httpx.MockTransport(subscribe))
    try:
        assert client.subscribe_webhooks(SUAT, IG_ID, live_comments=live_comments) == expected
    finally:
        client.close()


def test_status_reports_the_unified_permissions(unified_owner):
    status = unified_owner.get(api("/integrations/instagram/status")).json()
    assert status["enabled"] and status["requestedScopes"] == ["instagram_basic", "instagram_manage_insights", "instagram_manage_comments"]


def test_unified_connect_flow_stores_an_encrypted_non_expiring_token(unified_owner, connection, meta):
    result = callback(unified_owner, code="good-code#_", state=start_unified(unified_owner))
    assert result["instagram"] == "connected", result
    with Session(bind=connection) as s:
        conn = s.get(InstagramConnection, result["account"])
        token = s.get(InstagramToken, conn.id)
        assert conn.ig_user_id == IG_ID and conn.username == "eko_live_test" and conn.followers_count == 1200
        assert conn.account_type is None and conn.app_scoped_user_id is None
        assert conn.granted_scopes == sorted(UNIFIED_SCOPES)
        assert conn.token_expires_at is None and token.expires_at is None  # expires_at 0 = does not expire
        assert SUAT not in token.ciphertext and TokenCipher(FERNET_KEY, 1).decrypt(token.ciphertext, token.key_version) == SUAT
    account = unified_owner.get(api(f"/integrations/instagram/accounts/{result['account']}")).json()
    assert account["insightsAvailable"] and account["commentsAvailable"]
    body = unified_owner.get(api("/integrations/instagram/accounts")).text
    assert SUAT not in body and APP_SECRET not in body


def test_every_selected_account_becomes_a_connection(unified_owner, connection, meta):
    meta.accounts = [{"id": IG_ID, "username": "eko_live_test"}, {"id": SECOND_IG_ID, "username": "eko_second_test"}]
    meta.expires_at = int((utcnow() + timedelta(days=60)).timestamp())
    assert callback(unified_owner, code="good-code", state=start_unified(unified_owner))["instagram"] == "connected"
    with Session(bind=connection) as s:
        rows = {c.ig_user_id: c for c in s.scalars(select(InstagramConnection))}
        assert set(rows) == {IG_ID, SECOND_IG_ID} and rows[SECOND_IG_ID].username == "eko_second_test"
        assert all(c.token_expires_at and c.token_expires_at > utcnow() + timedelta(days=59) for c in rows.values())
        assert s.scalar(select(func.count()).select_from(InstagramToken)) == 2


def test_unified_callback_failures(unified_owner, connection, meta):
    assert callback(unified_owner, code="bad-code", state=start_unified(unified_owner)) == {"instagram": "error", "reason": "exchange_failed"}
    meta.accounts = []
    assert callback(unified_owner, code="good-code", state=start_unified(unified_owner)) == {"instagram": "error", "reason": "no_instagram_account"}
    meta.accounts = [{"id": IG_ID, "username": "eko_live_test"}]
    meta.scopes = ["instagram_manage_messages"]
    assert callback(unified_owner, code="good-code", state=start_unified(unified_owner)) == {"instagram": "error", "reason": "permission_missing"}
    meta.scopes = list(UNIFIED_SCOPES)
    meta.data_access_expires_at = int((utcnow() - timedelta(minutes=5)).timestamp())
    assert callback(unified_owner, code="good-code", state=start_unified(unified_owner)) == {"instagram": "error", "reason": "exchange_failed"}
    meta.data_access_expires_at = 0
    meta.token_app_id = None
    assert callback(unified_owner, code="good-code", state=start_unified(unified_owner)) == {"instagram": "error", "reason": "exchange_failed"}
    meta.token_app_id = "5555555555"  # token issued to a different app
    assert callback(unified_owner, code="good-code", state=start_unified(unified_owner)) == {"instagram": "error", "reason": "exchange_failed"}
    with Session(bind=connection) as s:
        assert s.scalar(select(func.count()).select_from(InstagramConnection)) == 0


def test_unified_sync_reads_from_graph_facebook_and_never_refreshes(unified_owner, connection, meta):
    account = callback(unified_owner, code="good-code", state=start_unified(unified_owner))["account"]
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:  # near expiry and old: legacy would refresh
        s.execute(update(InstagramToken).values(issued_at=utcnow() - timedelta(days=50), expires_at=utcnow() + timedelta(days=5)))
        s.commit()
    run = sync(unified_owner, account)
    assert run["status"] in ("succeeded", "partially_succeeded"), run
    assert run["mediaFetched"] == 3 and run["commentsFetched"] == 3
    assert meta.count("/refresh_access_token") == 0
    assert meta.count(f"/{IG_ID}/insights") >= 1 and meta.count(f"/{IG_ID}/media") >= 1
    assert not any(w["code"] == "insights_not_granted" for w in run["warnings"])


def test_tags_sync_resumes_pagination_and_deduplicates(unified_owner, connection, meta):
    account = connect_unified(unified_owner)
    assert sync(unified_owner, account)["status"] in ("succeeded", "partially_succeeded")
    with Session(bind=connection) as s:
        rows = list(s.scalars(select(InstagramMention).where(InstagramMention.connection_id == account, InstagramMention.kind == "tag")))
        assert [(row.ig_media_id, row.caption) for row in rows] == [("tag-media-1", "Updated tag")]
    assert sync(unified_owner, account)["status"] in ("succeeded", "partially_succeeded")
    assert sync(unified_owner, account)["status"] in ("succeeded", "partially_succeeded")
    with Session(bind=connection) as s:
        rows = list(s.scalars(select(InstagramMention).where(InstagramMention.connection_id == account, InstagramMention.kind == "tag")))
        assert {(row.ig_media_id, row.caption) for row in rows} == {("tag-media-1", "Updated tag"), ("tag-media-2", "Second tag")}
        assert len(rows) == 2


# ------------------------------------------------------------------ provenance, identity, webhooks, revocation races
def connect_unified(client) -> str:
    result = callback(client, code="good-code", state=start_unified(client))
    assert result["instagram"] == "connected", result
    return result["account"]


def test_client_follows_the_flow_recorded_on_the_connection():
    from app.services.instagram.provider import FB_GRAPH_HOST, GRAPH_HOST

    client = InstagramClient(ig_settings(UNREACHABLE_DB, **UNIFIED))
    try:
        assert client.unified and not client.supports_refresh
        assert client.use_flow(None).unified  # unrecorded (legacy rows): the server's configured flow
        client.use_flow("instagram_login")
        assert not client.unified and client.supports_refresh and client._host == GRAPH_HOST  # noqa: SLF001
        client.use_flow("unified")
        assert client.unified and client._host == FB_GRAPH_HOST  # noqa: SLF001
        client.use_flow("something-else")
        assert client.unified
    finally:
        client.close()


def test_unified_connection_records_its_provenance(unified_owner, connection, meta):
    account = connect_unified(unified_owner)
    with Session(bind=connection) as s:
        row = s.get(InstagramConnection, account)
        assert (row.auth_mode, row.config_id, row.client_business_id, row.provider_user_id) == (
            "unified", CONFIG_ID, CLIENT_BUSINESS_ID, SYSTEM_USER_ID)
        first_generation = row.credential_generation
        assert first_generation >= 1
    assert unified_owner.get(api(f"/integrations/instagram/accounts/{account}")).json()["authMode"] == "unified"
    connect_unified(unified_owner)  # a new grant replaces the credential: a new generation
    with Session(bind=connection) as s:
        assert s.get(InstagramConnection, account).credential_generation == first_generation + 1


def test_unified_deletion_matches_the_token_user_never_the_portfolio(unified_owner, ig_app, connection, meta):
    from fastapi.testclient import TestClient

    account = connect_unified(unified_owner)
    with TestClient(ig_app(**UNIFIED)) as meta_client:
        portfolio = meta_client.post(api("/integrations/instagram/data-deletion"),
                                     data={"signed_request": signed_request({"user_id": CLIENT_BUSINESS_ID})})
        assert portfolio.status_code == 200
        code = portfolio.json()["confirmationCode"]
        assert meta_client.get(api(f"/integrations/instagram/data-deletion/{code}")).json()["status"] == "pending"
        with Session(bind=connection) as s:
            assert s.get(InstagramConnection, account).status.value == "connected"
        matched = meta_client.post(api("/integrations/instagram/data-deletion"),
                                   data={"signed_request": signed_request({"user_id": SYSTEM_USER_ID})})
        code = matched.json()["confirmationCode"]
        assert meta_client.get(api(f"/integrations/instagram/data-deletion/{code}")).json()["status"] == "completed"
    with Session(bind=connection) as s:
        row = s.get(InstagramConnection, account)
        assert row.status.value == "disconnected" and row.username == "deleted"
        assert (row.provider_user_id, row.client_business_id, row.config_id) == (None, None, None)
        assert s.get(InstagramToken, account) is None


def test_webhook_subscription_lifecycle(unified_owner, connection, meta):
    account = connect_unified(unified_owner)
    base = api(f"/integrations/instagram/accounts/{account}/webhooks")
    subscribed = unified_owner.post(f"{base}/subscribe")
    assert subscribed.status_code == 200, subscribed.text
    assert subscribed.json() == {"subscribedFields": ["comments", "mentions"], "webhookStatus": "subscribed"}
    request = [r for r in meta.calls if r.url.path.endswith("/subscribed_apps")][-1]
    assert request.method == "POST" and b"subscribed_fields=comments%2Cmentions" in request.content
    detail = unified_owner.get(api(f"/integrations/instagram/accounts/{account}")).json()
    assert detail["webhookStatus"] == "subscribed" and detail["webhookFields"] == ["comments", "mentions"]

    connect_unified(unified_owner)  # a new grant: the subscription must be confirmed again
    assert unified_owner.get(api(f"/integrations/instagram/accounts/{account}")).json()["webhookStatus"] == "resubscribe_required"

    removed = unified_owner.post(f"{base}/unsubscribe")
    assert removed.status_code == 200 and removed.json()["webhookStatus"] == "unsubscribed"
    assert [r for r in meta.calls if r.url.path.endswith("/subscribed_apps")][-1].method == "DELETE"

    assert unified_owner.post(f"{base}/subscribe").status_code == 200
    deletes = sum(1 for r in meta.calls if r.url.path.endswith("/subscribed_apps") and r.method == "DELETE")
    assert unified_owner.post(api(f"/integrations/instagram/accounts/{account}/disconnect")).status_code == 200
    assert sum(1 for r in meta.calls if r.url.path.endswith("/subscribed_apps") and r.method == "DELETE") == deletes + 1
    with Session(bind=connection) as s:
        assert s.get(InstagramConnection, account).webhook_status == "unsubscribed"


def test_webhook_subscription_needs_an_admin(unified_owner, ig_client_as, connection, meta):
    """AC-P1-23c: an Editor can neither subscribe nor unsubscribe, and Meta is never called for them."""
    account = connect_unified(unified_owner)
    editor = ig_client_as("usr-ananya", **UNIFIED)
    before = len(meta.calls)
    for action in ("subscribe", "unsubscribe"):
        response = editor.post(api(f"/integrations/instagram/accounts/{account}/webhooks/{action}"))
        assert response.status_code == 403, response.text
    assert len(meta.calls) == before
    admin = ig_client_as("usr-rahul", **UNIFIED)
    assert admin.post(api(f"/integrations/instagram/accounts/{account}/webhooks/subscribe")).status_code == 200


def _queued_job(client, account: str) -> str:
    response = client.post(api(f"/integrations/instagram/accounts/{account}/sync"))
    assert response.status_code == 202, response.text
    return response.json()["job"]["id"]


def _engine_that(monkeypatch, connection, change, *, raise_error=None):
    """Replace the sync engine: it changes the connection from another session (a concurrent request) mid-run."""
    from app.models.enums import IgSyncStatus
    from app.services.instagram import jobs

    class Engine:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def run(self):
            with Session(bind=connection, join_transaction_mode="create_savepoint") as other:
                change(other)
                other.commit()
            if raise_error is not None:
                raise raise_error
            return IgSyncStatus.succeeded

    monkeypatch.setattr(jobs, "SyncEngine", Engine)


def test_a_sync_finishing_after_deauthorization_does_not_reconnect_the_account(unified_owner, connection, meta, monkeypatch):
    from app.services.instagram import connections as ig_conn

    account = connect_unified(unified_owner)
    job = _queued_job(unified_owner, account)
    settings = unified_owner.app.state.settings
    _engine_that(monkeypatch, connection, lambda db: ig_conn.handle_deauthorize(
        db, settings, signed_request({"user_id": SYSTEM_USER_ID})))
    assert run_job(unified_owner.app, job) == "cancelled"  # deauthorization stops the running job at its next checkpoint
    with Session(bind=connection) as s:
        row = s.get(InstagramConnection, account)
        assert row.status.value == "needs_reauth" and row.last_error_code == "app_removed"


def test_a_stale_token_rejection_does_not_invalidate_a_newer_grant(unified_owner, connection, meta, monkeypatch):
    from app.services.instagram.connections import bump_generation

    account = connect_unified(unified_owner)
    job = _queued_job(unified_owner, account)

    def reconnect(db):
        bump_generation(db.get(InstagramConnection, account))

    _engine_that(monkeypatch, connection, reconnect, raise_error=ProviderError("token_invalid"))
    assert run_job(unified_owner.app, job) == "failed"
    with Session(bind=connection) as s:
        assert s.get(InstagramConnection, account).status.value == "connected"
    status = unified_owner.get(api(f"/sync-jobs/{job}")).json()
    assert "authorization changed" in status["errorMessage"]


def test_a_disconnect_during_a_sync_is_never_undone(unified_owner, connection, meta, monkeypatch):
    from types import SimpleNamespace

    from app.services.instagram import connections as ig_conn

    account = connect_unified(unified_owner)
    job = _queued_job(unified_owner, account)

    def disconnect(db):
        row = db.get(InstagramConnection, account)
        ig_conn.disconnect(db, SimpleNamespace(member_id=row.connected_by_member_id, workspace_id=row.workspace_id), account)

    _engine_that(monkeypatch, connection, disconnect)
    assert run_job(unified_owner.app, job) == "cancelled"
    with Session(bind=connection) as s:
        assert s.get(InstagramConnection, account).status.value == "disconnected"
        assert s.get(InstagramToken, account) is None


def test_an_instagram_account_owned_by_another_workspace_is_refused_without_changing_its_owner(unified_owner, connection, meta):
    from datetime import date

    from app.models import Workspace
    from app.core.errors import ConflictError
    from app.services.instagram import connections as ig_connections

    account = connect_unified(unified_owner)
    base = api(f"/integrations/instagram/accounts/{account}")
    assert unified_owner.post(f"{base}/webhooks/subscribe").status_code == 200
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id="ws-ig-shared", name="Shared IG Co", plan="Starter", timezone="UTC", currency="USD",
                        reporting_start=date(2026, 9, 1), reporting_end=date(2026, 9, 30), reporting_label="Sep",
                        baseline_start=date(2026, 8, 1), baseline_end=date(2026, 8, 31), baseline_label="Aug", last_synced_label="never"))
        s.flush()
        with pytest.raises(ConflictError, match="already connected to another workspace"):
            ig_connections._save_connection(
                s, TokenCipher(FERNET_KEY, 1), workspace_id="ws-ig-shared", member_id="usr_test_owner", now=utcnow(),
                ig_user_id=IG_ID, profile={"id": IG_ID, "username": "eko_live_test"}, scoped_id=None,
                scopes=list(UNIFIED_SCOPES), token=SUAT, expires=None, via="unified",
                provenance=ig_connections.Provenance(auth_mode="unified"))
    with Session(bind=connection) as s:
        saved = s.get(InstagramConnection, account)
        assert saved.status.value == "connected" and saved.webhook_status == "subscribed"
    assert not any(r.url.path.endswith("/subscribed_apps") and r.method == "DELETE" for r in meta.calls)
