"""Facebook Page integration (Part B) against a *fake* Graph API (httpx.MockTransport).

No real Meta credentials, network access or Facebook Page are used: every provider response below is fabricated test
data shaped like the documented Graph API responses.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta
from urllib.parse import parse_qs, parse_qsl, urlparse

import httpx
import pytest
from alembic import command
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.main import create_app
from app.models import FacebookComment, FacebookPage, FacebookPageDaily, FacebookPost, TeamMember, User, Workspace
from app.services.common import utcnow
from app.services.facebook import sync as fb_sync
from app.services.facebook.provider import FacebookClient
from app.services.instagram.crypto import TokenCipher

from .conftest import DEV_WORKSPACE, TEST_PASSWORD, UNREACHABLE_DB, alembic_config, api, make_settings, sign_in

# Real Meta synchronization only happens in live workspaces (demo_policy): these tests run in a live dev workspace.
pytestmark = [pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.usefixtures("live_dev_workspace")]

APP_ID = "5550001"
APP_SECRET = "test-facebook-app-secret-0001"
FERNET_KEY = Fernet.generate_key().decode()
USER_SHORT = "FB-USER-SHORT-TEST-TOKEN"
USER_LONG = "FB-USER-LONG-TEST-TOKEN"
PAGE_ID = "1010"
PAGE2_ID = "2020"
PAGE_TOKEN = "FB-PAGE-TEST-TOKEN-1010"
PAGE2_TOKEN = "FB-PAGE-TEST-TOKEN-2020"
LOGIN_USER_ID = "7700001"  # app-scoped ID of the person who completes the legacy login
ALL_SCOPES = ["pages_show_list", "pages_read_engagement", "pages_manage_posts", "pages_manage_engagement", "read_insights",
              "pages_read_user_content"]
JPEG = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\xff\xc0\x00\x11\x08\x04\x38\x04\x38\x03" + b"\x00" * 64 + b"\xff\xd9"


def graph_time(days: int, hour: int = 10) -> str:
    return (utcnow() - timedelta(days=days)).strftime(f"%Y-%m-%dT{hour:02d}:00:00+0000")


def fb_settings(db_url: str, **overrides):
    values = dict(
        # Facebook Page tokens share the Instagram Fernet keyring, and Instagram's settings are all-or-nothing.
        instagram_app_id="1234567890", instagram_app_secret="test-instagram-app-secret-0001",
        instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback", instagram_graph_api_version="v26.0",
        instagram_token_encryption_key=FERNET_KEY,
        facebook_app_id=APP_ID, facebook_app_secret=APP_SECRET,
        facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback", facebook_retry_backoff_seconds=0,
    )
    values.update(overrides)
    return make_settings(db_url, **values)


class FakeGraph:
    """Routes requests to canned, documented-shape Graph API responses; ``fail`` queues errors per path suffix."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.fail: dict[str, list] = {}
        self.granted = list(ALL_SCOPES)
        self.rejected_metrics: set[str] = {"page_total_media_view_unique", "post_total_media_view_unique"}  # renamed: fallback used
        self.page_tokens = {PAGE_TOKEN: PAGE_ID, PAGE2_TOKEN: PAGE2_ID}
        self.accounts = [
            {"id": PAGE_ID, "name": "Eko Test Page", "category": "Financial service", "followers_count": 5100, "fan_count": 4900,
             "picture": {"data": {"url": "https://cdn.example/page.jpg"}}, "access_token": PAGE_TOKEN, "tasks": ["CREATE_CONTENT"]},
            {"id": PAGE2_ID, "name": "Eko Second Page", "access_token": PAGE2_TOKEN},
        ]
        self.posts = [
            {"id": f"{PAGE_ID}_1", "message": "First post", "permalink_url": "https://facebook.com/p/1", "created_time": graph_time(2),
             "status_type": "added_photos", "full_picture": "https://cdn.example/1.jpg", "shares": {"count": 3}, "is_published": True,
             "likes": {"data": [], "summary": {"total_count": 40}}, "comments": {"data": [], "summary": {"total_count": 3}}},
            {"id": f"{PAGE_ID}_2", "message": "Second post", "created_time": graph_time(5), "status_type": "mobile_status_update",
             "is_published": True, "likes": {"summary": {"total_count": 2}}, "comments": {"summary": {"total_count": 0}}},
        ]
        self.scheduled: list[dict] = [
            {"id": f"{PAGE_ID}_3", "message": "Coming soon", "created_time": graph_time(0),
             "scheduled_publish_time": int((utcnow() + timedelta(days=2)).timestamp()), "is_published": False},
        ]
        self.comments = {
            f"{PAGE_ID}_1": [
                {"id": "c1", "message": "How do I apply?", "created_time": graph_time(1, 11), "from": {"id": "fb-user-id-not-stored", "name": "Asha"},
                 "like_count": 1, "is_hidden": False},
                {"id": "c1r", "message": "DM us!", "created_time": graph_time(1, 12), "from": {"id": PAGE_ID, "name": "Eko Test Page"},
                 "parent": {"id": "c1"}, "like_count": 0},
                {"id": "c2", "message": "Is there a fee?", "created_time": graph_time(1, 13), "from": {"name": "Ravi"}, "like_count": 0},
            ],
        }
        self.posts_page_size: int | None = None  # P1-21a: when set, /posts answers in pages with an ``after`` cursor
        self.transport = httpx.MockTransport(self.handle)

    def count(self, suffix: str, method: str | None = None) -> int:
        return sum(1 for r in self.calls if r.url.path.endswith(suffix) and (method is None or r.method == method))

    def last(self, suffix: str, method: str = "POST") -> httpx.Request:
        return [r for r in self.calls if r.url.path.endswith(suffix) and r.method == method][-1]

    @staticmethod
    def error(code: int, status: int = 400, subcode: int | None = None, headers: dict | None = None) -> httpx.Response:
        err = {"message": "test error", "type": "OAuthException", "code": code}
        if subcode:
            err["error_subcode"] = subcode
        return httpx.Response(status, json={"error": err}, headers=headers)

    def handle(self, request: httpx.Request) -> httpx.Response:  # noqa: C901 — a router
        self.calls.append(request)
        path = request.url.path
        for suffix, queue in self.fail.items():
            if path.endswith(suffix) and queue:
                item = queue.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item
        assert request.url.host in ("graph.facebook.com", "graph-video.facebook.com") and path.startswith("/v26.0/"), path
        assert request.url.host == "graph.facebook.com" or path.endswith("/videos"), "only video uploads use graph-video"
        params = dict(request.url.params)
        parts = path.split("/")[2:]
        if parts == ["oauth", "access_token"]:
            assert params["client_id"] == APP_ID and params["client_secret"] == APP_SECRET
            if params.get("grant_type") == "fb_exchange_token":
                assert params["fb_exchange_token"] == USER_SHORT
                return httpx.Response(200, json={"access_token": USER_LONG, "token_type": "bearer", "expires_in": 5_184_000})
            if params.get("code") != "good-code":
                return self.error(100)
            return httpx.Response(200, json={"access_token": USER_SHORT, "token_type": "bearer"})

        token = params.get("access_token")
        expected = hmac.new(APP_SECRET.encode(), (token or "").encode(), hashlib.sha256).hexdigest()
        assert params.get("appsecret_proof") == expected, "every Graph call must carry appsecret_proof"
        if parts[0] == "me":
            if token != USER_LONG:
                return self.error(190)
            if parts == ["me", "permissions"]:
                return httpx.Response(200, json={"data": [{"permission": p, "status": "granted"} for p in self.granted]
                                                 + [{"permission": "public_profile", "status": "declined"}]})
            if parts == ["me", "accounts"]:
                return httpx.Response(200, json={"data": self.accounts, "paging": {"cursors": {"before": "a"}}})
            if parts == ["me"] and params.get("fields") == "id":
                return httpx.Response(200, json={"id": LOGIN_USER_ID})
        if token not in self.page_tokens:
            return self.error(190)

        if request.method == "DELETE":
            return httpx.Response(200, json={"success": True})
        if request.method == "POST":
            if parts[-1] == "feed":
                return httpx.Response(200, json={"id": f"{parts[0]}_9001"})
            if parts[-1] == "photos":
                return httpx.Response(200, json={"id": "photo-1", "post_id": f"{parts[0]}_9002"})
            if parts[-1] == "videos":
                return httpx.Response(200, json={"id": "video-77"})
            if parts[-1] == "comments":
                return httpx.Response(200, json={"id": f"{parts[0]}-reply"})
            return httpx.Response(200, json={"success": True})

        node = parts[0]
        if len(parts) == 1:
            if node in (PAGE_ID, PAGE2_ID):
                account = next(a for a in self.accounts if a["id"] == node)
                return httpx.Response(200, json={k: v for k, v in account.items() if k not in ("access_token", "tasks")})
            post = next((p for p in self.posts + self.scheduled if p["id"] == node), None)
            if node.endswith("_9001") or node.endswith("_9002"):
                post = {"id": node, "permalink_url": f"https://facebook.com/{node}", "created_time": graph_time(0), "is_published": True}
            return httpx.Response(200, json=post) if post else self.error(100, subcode=33)
        edge = parts[1]
        if edge == "posts":  # pages like Meta: ``limit`` rows (or ``posts_page_size``), then a cursor while more remain
            size, start = self.posts_page_size or int(params.get("limit") or 25), int(params.get("after") or 0)
            paging: dict = {"cursors": {"before": "x"}}
            if start + size < len(self.posts):
                paging = {"cursors": {"before": "x", "after": str(start + size)},
                          "next": f"https://graph.facebook.com/v26.0/{node}/posts?after={start + size}"}
            return httpx.Response(200, json={"data": self.posts[start:start + size], "paging": paging})
        if edge == "scheduled_posts":
            return httpx.Response(200, json={"data": self.scheduled})
        if edge == "comments":
            return httpx.Response(200, json={"data": self.comments.get(node, [])})
        if edge == "insights":
            metrics = params["metric"].split(",")
            if any(m in self.rejected_metrics for m in metrics):
                return self.error(100)
            if node in (PAGE_ID, PAGE2_ID):
                values = {"page_follows": [5000, 5050, 5100], "page_daily_follows_unique": [20, 60, 55],
                          "page_daily_unfollows_unique": [5, 10, 5], "page_impressions_unique": [300, 400, 500],
                          "page_media_view": [900, 1000, 1100], "page_post_engagements": [30, 40, 50], "page_views_total": [7, 8, 9]}
                data = [{"name": m, "period": "day", "values": [{"value": v, "end_time": graph_time(2 - i, 8)}
                                                                 for i, v in enumerate(values[m])]}
                        for m in metrics if m in values]
                return httpx.Response(200, json={"data": data})
            per_post = {"post_impressions_unique": 700, "post_media_view": 1500, "post_engaged_users": 90}
            return httpx.Response(200, json={"data": [{"name": m, "period": "lifetime", "values": [{"value": per_post[m]}]}
                                                      for m in metrics if m in per_post]})
        return self.error(100, subcode=33)


# --------------------------------------------------------------------------------------- fixtures
@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def fb_app(connection, db_url, graph):
    def _make(**overrides):
        app = create_app(fb_settings(db_url, **overrides))
        app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
        app.state.facebook_transport = graph.transport
        app.state.facebook_sleep = lambda _seconds: None
        app.state.dispatched = []
        app.state.job_dispatcher = lambda job_id, countdown=0.0: app.state.dispatched.append((job_id, countdown))
        return app
    return _make


@pytest.fixture
def fb_client_as(fb_app, connection):
    opened: list[TestClient] = []

    def _make(member_id: str = "usr-mansi", app=None, user_id: str | None = None, **overrides) -> TestClient:
        app = app or fb_app(**overrides)
        client = TestClient(app, follow_redirects=False)
        client.__enter__()
        opened.append(client)
        return sign_in(app, client, connection, user_id=user_id or f"usr_test_{member_id}")

    yield _make
    for c in opened:
        c.__exit__(None, None, None)


@pytest.fixture
def owner(fb_client_as) -> TestClient:
    return fb_client_as("usr-mansi")


@pytest.fixture
def viewer(connection, fb_client_as) -> TestClient:
    from app.services.auth import hash_password

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        user = User(id="usr_test_fbviewer", email="fbviewer@eko.example", name="Vani Viewer", password_hash=hash_password(TEST_PASSWORD))
        s.add(user)
        s.flush()
        s.add(TeamMember(id="usr-fbviewer", workspace_id=DEV_WORKSPACE, user_id=user.id, name=user.name, email=user.email, role="Analyst",
                         access="Viewer", status="active", last_active_label="Active now", position=98))
        s.commit()
    return fb_client_as("usr-fbviewer", user_id="usr_test_fbviewer")


def start(client: TestClient) -> str:
    response = client.get(api("/facebook/connect-url"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["url"] == body["authorizationUrl"] and body["expiresInSeconds"] == 600
    url = urlparse(body["url"])
    assert (url.scheme, url.netloc, url.path) == ("https", "www.facebook.com", "/v26.0/dialog/oauth")
    query = parse_qs(url.query)
    assert query["client_id"] == [APP_ID] and query["response_type"] == ["code"]
    assert query["redirect_uri"] == ["http://localhost:8100/api/v1/integrations/facebook/callback"]
    return query["state"][0]


def callback(client: TestClient, **params) -> dict:
    response = client.get(api("/integrations/facebook/callback"), params=params)
    assert response.status_code == 303, response.text
    location = urlparse(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == "http://localhost:5173/accounts"
    assert response.headers["cache-control"] == "no-store"
    return {k: v[0] for k, v in parse_qs(location.query).items()}


def connect(client: TestClient) -> list[str]:
    result = callback(client, code="good-code", state=start(client))
    assert result == {"facebook": "connected", "pages": "2"}, result
    status = client.get(api("/facebook/status")).json()
    return [p["id"] for p in status["pages"]]


def page_by_meta_id(connection, page_id: str = PAGE_ID) -> FacebookPage:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        page = s.scalar(select(FacebookPage).where(FacebookPage.page_id == page_id, FacebookPage.workspace_id == DEV_WORKSPACE))
        s.expunge(page)
        return page


def run_sync(app, page_id: str, **kwargs) -> str:
    """What the Celery task does for one delivery."""
    settings = app.state.settings
    return fb_sync.run_page_sync(
        app.state.session_factory, settings,
        client_factory=lambda: FacebookClient(settings, transport=app.state.facebook_transport, sleep=lambda _s: None),
        cipher_factory=lambda: TokenCipher.from_settings(settings), page_id=page_id, **kwargs)


def count(connection, model, *where) -> int:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


@pytest.fixture
def synced(owner, graph, connection):
    """Owner client with Eko Test Page connected and synced once."""
    connect(owner)
    page = page_by_meta_id(connection)
    assert run_sync(owner.app, page.id) == "ok"
    return owner, page.id


# --------------------------------------------------------------------------------------- settings
def test_settings_are_off_by_default_and_validated():
    base = make_settings(UNREACHABLE_DB)
    assert base.facebook_configured is False
    assert base.facebook_missing_config == ["FACEBOOK_APP_ID", "FACEBOOK_APP_SECRET", "FACEBOOK_REDIRECT_URI", "INSTAGRAM_TOKEN_ENCRYPTION_KEY"]
    assert base.facebook_graph_api_version == "v26.0" and base.facebook_oauth_scopes == [*ALL_SCOPES, "pages_messaging"]  # optional
    assert fb_settings(UNREACHABLE_DB).facebook_configured is True
    assert make_settings(UNREACHABLE_DB, facebook_graph_api_version="", facebook_oauth_scopes="").facebook_graph_api_version == "v26.0"
    with pytest.raises(ValidationError):
        make_settings(UNREACHABLE_DB, facebook_redirect_uri="https://api.example.com/api/v1/integrations/instagram/callback")
    with pytest.raises(ValidationError):
        make_settings(UNREACHABLE_DB, facebook_redirect_uri="http://api.example.com/api/v1/integrations/facebook/callback")
    with pytest.raises(ValidationError):
        make_settings(UNREACHABLE_DB, facebook_graph_api_version="26")


def test_system_user_callback_selects_assets_and_rotates_without_user_exchange(owner, connection):
    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.ads import sync as ads_sync
    from app.services.facebook import business

    token = "MOCK-BUSINESS-FIRST"
    portfolio = "80011"
    scopes = sorted(business.FEATURE_SCOPES)
    calls = []
    valid = True

    def meta(request):
        path = request.url.path.split("/v26.0/")[-1]
        calls.append(path)
        params = request.url.params
        if path == "oauth/access_token":
            assert "grant_type" not in params
            return httpx.Response(200, json={"access_token": token})
        if path == "debug_token":
            assert params["input_token"] == token
            return httpx.Response(200, json={"data": {"app_id": APP_ID, "is_valid": valid, "scopes": scopes}})
        if path == "me":
            assert params["fields"] == "client_business_id"
            return httpx.Response(200, json={"client_business_id": portfolio})
        if path == "me/accounts":
            return httpx.Response(200, json={"data": [{"id": PAGE_ID, "name": "Shared Page", "access_token": PAGE_TOKEN}]})
        if path == "me/adaccounts":
            return httpx.Response(200, json={"data": [{"id": "act_42", "name": "Shared ad account", "user_tasks": ["ADVERTISE", "ANALYZE"]}]})
        if path == f"{PAGE_ID}/leadgen_forms":
            assert params["access_token"] == PAGE_TOKEN
            return httpx.Response(200, json={"data": [{"id": "123", "name": "Instant Form"}]})
        raise AssertionError(path)

    owner.app.state.settings = owner.app.state.settings.model_copy(update={
        "facebook_auth_token_type": "system_user", "facebook_config_id": "9999",
    })
    owner.app.state.facebook_transport = httpx.MockTransport(meta)
    dialog = owner.get(api("/facebook/connect-url")).json()["url"]
    params = parse_qs(urlparse(dialog).query)
    assert params["config_id"] == ["9999"] and "scope" not in params
    assert callback(owner, code="good-code", state=params["state"][0])["facebook"] == "connected"
    assert callback(owner, code="good-code", state=params["state"][0])["reason"] == "state_used"
    status_response = owner.get(api("/facebook/status"))
    assert token not in status_response.text and PAGE_TOKEN not in status_response.text
    assert status_response.json()["business"]["businessId"] == portfolio
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "43"}).status_code == 409
    selected = owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"})
    assert selected.status_code == 200, selected.text
    assert selected.json()["forms"][0]["id"] == "123"
    cipher = TokenCipher.from_settings(owner.app.state.settings)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert row.token_ciphertext != token and cipher.decrypt(row.token_ciphertext, row.token_key_version) == token
        settings = ads_sync.credentials(db, owner.app.state.settings, DEV_WORKSPACE, publish=True)
        assert settings.meta_ads_account_ids == ["act_42"]
        assert settings.meta_ads_access_token.get_secret_value() == token
        assert ads_sync.credentials(db, owner.app.state.settings, "unrelated").meta_ads_access_token is None
    token = "MOCK-BUSINESS-ROTATED"
    assert callback(owner, code="good-code", state=start(owner))["facebook"] == "connected"
    assert owner.get(api("/facebook/status")).json()["business"]["adAccountId"] == "42"
    assert "me/permissions" not in calls
    valid = False
    validation = owner.post(api("/facebook/business/validate"))
    assert validation.status_code == 200 and validation.json()["status"] == "expired"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert row.token_ciphertext is None
        assert db.scalar(select(FacebookPage).where(FacebookPage.page_id == PAGE_ID)).token_ciphertext is None
    assert owner.delete(api("/facebook/business")).status_code == 200
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert row.token_ciphertext is None and row.status == "disconnected"
        with pytest.raises(business.BusinessAccessError):
            ads_sync.credentials(db, owner.app.state.settings, DEV_WORKSPACE)


def test_not_configured_reports_no_pages_and_refuses_connect(client):
    status = client.get(api("/facebook/status"))
    assert status.status_code == 200
    body = status.json()
    assert body["configured"] is False and body["pages"] == [] and "FACEBOOK_APP_ID" in body["missingConfig"]
    response = client.get(api("/facebook/connect-url"))
    assert response.status_code == 503 and response.json()["error"]["code"] == "integration_disabled"


# --------------------------------------------------------------------------------------- connect / OAuth
def test_connect_stores_encrypted_page_tokens_and_never_the_user_token(owner, graph, connection):
    ids = connect(owner)
    assert len(ids) == 2 and all(i.startswith("fbpg_") for i in ids)
    # First sync queued per Page as a durable job (SYNC-1): one job row per Page, and exactly those jobs dispatched.
    jobs = dict(connection.execute(text("SELECT id, page_id FROM facebook_sync_jobs WHERE trigger = 'connect' AND status = 'queued'")).all())
    assert sorted(jobs.values()) == sorted(ids)
    assert sorted(job for job, _ in owner.app.state.dispatched) == sorted(jobs)
    query = parse_qs(urlparse(graph.last("oauth/access_token", "GET").url.__str__()).query)
    assert query["grant_type"] == ["fb_exchange_token"]

    rows = connection.execute(text("SELECT page_id, token_ciphertext, token_key_version, status, granted_scopes FROM facebook_pages "
                                    "ORDER BY page_id")).all()
    assert [r.page_id for r in rows] == [PAGE_ID, PAGE2_ID]
    cipher = TokenCipher.from_settings(owner.app.state.settings)
    for row, token in zip(rows, (PAGE_TOKEN, PAGE2_TOKEN), strict=True):
        assert token not in row.token_ciphertext and row.token_key_version == 1
        assert cipher.decrypt(row.token_ciphertext, row.token_key_version) == token
        assert row.status == "connected" and set(row.granted_scopes) == set(ALL_SCOPES)
    dump = " ".join(str(v) for r in connection.execute(text("SELECT * FROM facebook_pages")).all() for v in r)
    assert USER_LONG not in dump and USER_SHORT not in dump

    status = owner.get(api("/facebook/status")).json()
    page = next(p for p in status["pages"] if p["pageId"] == PAGE_ID)
    assert page["name"] == "Eko Test Page" and page["followersCount"] == 5100 and page["pictureUrl"] == "https://cdn.example/page.jpg"
    assert "token" not in str(page).lower().replace("token_invalid", "")
    assert status["canManage"] and status["canPublish"] and status["configured"]


def test_reconnect_updates_the_same_page_row(owner, connection):
    connect(owner)
    connect(owner)
    assert count(connection, FacebookPage) == 2


def test_state_is_single_use_and_bound_to_the_session(owner, fb_client_as, connection):
    state = start(owner)
    other_session = fb_client_as("usr-mansi", app=owner.app)  # same user, different session
    assert callback(other_session, code="good-code", state=state) == {"facebook": "error", "reason": "session_mismatch"}
    assert callback(owner, code="good-code", state=state) == {"facebook": "error", "reason": "state_used"}
    assert callback(owner, code="good-code", state="forged-state") == {"facebook": "error", "reason": "invalid_state"}
    assert callback(owner, code="good-code") == {"facebook": "error", "reason": "invalid_state"}
    assert count(connection, FacebookPage) == 0


def test_expired_state_and_cancelled_dialog(owner, connection):
    state = start(owner)
    connection.execute(text("UPDATE instagram_oauth_states SET expires_at = now() - interval '1 minute' WHERE id LIKE 'fbs\\_%'"))
    assert callback(owner, code="good-code", state=state)["reason"] == "state_expired"
    assert callback(owner, state=start(owner), error="access_denied")["reason"] == "access_denied"
    assert callback(owner, state=start(owner), code="bad-code")["reason"] == "exchange_failed"


def test_an_instagram_state_cannot_complete_a_facebook_connect(owner):
    response = owner.post(api("/integrations/instagram/connect"))
    assert response.status_code == 200
    ig_state = parse_qs(urlparse(response.json()["authorizationUrl"]).query)["state"][0]
    assert callback(owner, code="good-code", state=ig_state)["reason"] == "invalid_state"


def test_facebook_state_cannot_be_consumed_by_instagram(owner):
    state = start(owner)
    response = owner.get(
        api("/integrations/instagram/callback"), params={"state": state, "code": "good-code"}, follow_redirects=False,
    )
    assert parse_qs(urlparse(response.headers["location"]).query)["reason"] == ["invalid_state"]
    assert callback(owner, code="good-code", state=state)["facebook"] == "connected"


def test_missing_permissions(owner, graph, connection):
    graph.granted = ["pages_show_list"]
    assert callback(owner, code="good-code", state=start(owner))["reason"] == "permission_missing"
    graph.granted = ["pages_show_list", "pages_read_engagement"]
    connect(owner)
    page = page_by_meta_id(connection)
    assert page.status == "action_required" and page.last_error_code == "permission_missing"
    out = next(p for p in owner.get(api("/facebook/status")).json()["pages"] if p["id"] == page.id)
    assert "pages_manage_posts" in out["missingScopes"]


def test_no_pages_selected(owner, graph):
    graph.accounts = []
    assert callback(owner, code="good-code", state=start(owner))["reason"] == "no_pages"


def test_only_admins_connect_and_disconnect(fb_client_as, viewer, synced):
    owner, page_id = synced
    editor = fb_client_as("usr-ananya", app=owner.app)
    admin = fb_client_as("usr-rahul", app=owner.app)
    assert editor.get(api("/facebook/connect-url")).status_code == 403
    assert viewer.get(api("/facebook/connect-url")).status_code == 403
    assert admin.get(api("/facebook/connect-url")).status_code == 200
    assert editor.delete(api(f"/facebook/pages/{page_id}")).status_code == 403
    assert viewer.get(api(f"/facebook/pages/{page_id}/summary")).status_code == 200  # read for every member


def test_disconnect_deletes_token_and_fetched_data(synced, connection):
    owner, page_id = synced
    assert count(connection, FacebookPost) and count(connection, FacebookComment) and count(connection, FacebookPageDaily)
    response = owner.delete(api(f"/facebook/pages/{page_id}"))
    assert response.status_code == 200 and response.json()["status"] == "disconnected"
    row = connection.execute(text("SELECT token_ciphertext, token_key_version FROM facebook_pages WHERE id = :id"), {"id": page_id}).one()
    assert row.token_ciphertext is None and row.token_key_version is None
    for model in (FacebookPost, FacebookComment, FacebookPageDaily):
        assert count(connection, model, model.page_id == page_id) == 0
    assert page_id not in [p["id"] for p in owner.get(api("/facebook/status")).json()["pages"]]
    assert owner.get(api(f"/facebook/pages/{page_id}/summary")).status_code == 404


# --------------------------------------------------------------------------------------- sync
def test_sync_stores_posts_comments_and_daily_insights(synced, connection):
    owner, page_id = synced
    posts = owner.get(api(f"/facebook/pages/{page_id}/posts")).json()
    assert posts["total"] == 3 and {p["status"] for p in posts["items"]} == {"published", "scheduled"}
    first = next(p for p in posts["items"] if p["fbPostId"] == f"{PAGE_ID}_1")
    assert (first["likes"], first["comments"], first["shares"]) == (40, 3, 3)
    assert (first["reach"], first["impressions"], first["engagedUsers"]) == (700, 1500, 90)  # reach via the fallback metric
    second = next(p for p in posts["items"] if p["fbPostId"] == f"{PAGE_ID}_2")
    assert second["shares"] is None  # Meta did not return it: null, never 0

    comments = owner.get(api(f"/facebook/pages/{page_id}/comments?status=all")).json()
    assert comments["total"] == 3
    c1 = next(c for c in comments["items"] if c["fbCommentId"] == "c1")
    assert c1["repliedByPage"] is True and c1["ourReplyId"] == "c1r" and c1["authorName"] == "Asha"
    unreplied = owner.get(api(f"/facebook/pages/{page_id}/comments?status=unreplied")).json()
    assert [c["fbCommentId"] for c in unreplied["items"]] == ["c2"]
    # Facebook user ids are not stored or returned. (A distinctive fake id: a short one like "77" can appear by chance
    # inside random row ids or timestamps, which made this check flaky.)
    assert "fb-user-id-not-stored" not in str(comments)

    summary = owner.get(api(f"/facebook/pages/{page_id}/summary?days=30")).json()
    m = summary["metrics"]
    # 3 synced days of a 30-day period: sums are partial (never zero-filled), the net change needs every day (M-5).
    assert summary["followers"] == 5100 and m["followers"]["status"] == "reported"
    assert m["newFollowers"] == {**m["newFollowers"], "value": 135, "status": "partial"} and m["unfollows"]["value"] == 20
    assert summary["followersDelta"] is None and m["netFollowers"]["status"] == "unavailable"
    assert m["views"]["value"] == 3000 and m["views"]["status"] == "partial"  # page_media_view: views, not impressions (M-1)
    assert m["engagements"]["value"] == 120 and m["pageViews"]["value"] == 24
    # Daily unique reach is never added up, so no period rate is derived from it (M-2, M-3).
    assert m["reach"] == {**m["reach"], "value": None, "status": "unavailable", "reason": "not_additive"}
    assert m["engagementRate"]["reason"] == "not_additive"
    assert summary["reach"] is None and summary["impressions"] is None and summary["engagementRate"] is None
    # One explicit period ending yesterday in the workspace timezone; one daily point per day (M-9, M-13).
    period = summary["period"]
    assert period["days"] == 30 and period["timezone"] and len(summary["daily"]) == 30
    assert summary["daily"][0]["date"] == period["dateFrom"] and summary["daily"][-1]["date"] == period["dateTo"]
    reported = [d for d in summary["daily"] if d["reach"] is not None]
    assert sorted(d["reach"] for d in reported) == [300, 400, 500]  # the rest are null, not 0


def test_sync_is_idempotent(synced, connection, graph):
    owner, page_id = synced
    before = {m.__name__: count(connection, m) for m in (FacebookPost, FacebookComment, FacebookPageDaily)}
    assert run_sync(owner.app, page_id, include_insights=True) == "ok"
    assert run_sync(owner.app, page_id, include_insights=True) == "ok"
    assert {m.__name__: count(connection, m) for m in (FacebookPost, FacebookComment, FacebookPageDaily)} == before


def test_sync_reads_every_page_of_posts_and_gives_old_posts_insights(synced, connection, graph):
    """Meta returns posts a page at a time: every page is read (one call only ever stored the newest 50), and posts
    older than the insight window still get their views/reach once, a batch per run."""
    owner, page_id = synced
    graph.posts = [{"id": f"{PAGE_ID}_h{i}", "message": f"History {i}", "created_time": graph_time(10 + i), "is_published": True,
                    "likes": {"summary": {"total_count": 1}}, "comments": {"summary": {"total_count": 0}}} for i in range(120)]
    calls = graph.count(f"{PAGE_ID}/posts")
    assert run_sync(owner.app, page_id) == "ok"
    assert graph.count(f"{PAGE_ID}/posts") - calls == 3  # 50 + 50 + 20, following Meta's cursor
    published = (FacebookPost.page_id == page_id, FacebookPost.status == "published")
    assert count(connection, FacebookPost, *published) == 120  # every post read: the two Meta no longer has are deleted
    with_views = (*published, FacebookPost.impressions.is_not(None))
    assert count(connection, FacebookPost, *with_views) == 50  # the newest 25 + a batch of 25 older posts
    for _ in range(3):
        assert run_sync(owner.app, page_id) == "ok"
    assert count(connection, FacebookPost, *with_views) == 120


def test_rotating_window_gives_every_post_a_turn():
    from app.services.facebook.sync import rotating_window

    items, seen = list(range(10)), set()
    for hour in range(4):
        window = rotating_window(items, 3, utcnow() + timedelta(hours=hour))
        assert len(window) == 3
        seen |= set(window)
    assert seen == set(items)
    assert rotating_window(items[:2], 3, utcnow()) == [0, 1] and rotating_window(items, 0, utcnow()) == []


def test_insights_run_once_a_day_and_deletions_are_detected(synced, connection, graph):
    owner, page_id = synced
    insight_calls = graph.count(f"{PAGE_ID}/insights")
    graph.comments[f"{PAGE_ID}_1"] = [c for c in graph.comments[f"{PAGE_ID}_1"] if c["id"] != "c2"]  # deleted on Facebook
    graph.posts = graph.posts[:1]  # second post deleted
    graph.scheduled = []           # scheduled post cancelled
    assert run_sync(owner.app, page_id) == "ok"
    assert graph.count(f"{PAGE_ID}/insights") == insight_calls  # already synced today
    statuses = dict(connection.execute(text("SELECT fb_post_id, status FROM facebook_posts WHERE page_id = :p"), {"p": page_id}).all())
    assert statuses == {f"{PAGE_ID}_1": "published", f"{PAGE_ID}_2": "deleted", f"{PAGE_ID}_3": "deleted"}
    assert count(connection, FacebookComment, FacebookComment.fb_comment_id == "c2") == 0


def test_expired_token_marks_the_page_expired(synced, connection, graph):
    owner, page_id = synced
    graph.fail[f"/{PAGE_ID}"] = [FakeGraph.error(190, 400, subcode=463)]
    assert run_sync(owner.app, page_id) == "expired"
    page = owner.get(api("/facebook/status")).json()["pages"]
    assert next(p for p in page if p["id"] == page_id)["status"] == "expired"
    assert run_sync(owner.app, page_id) == "skipped"  # expired pages are not synced until reconnected
    assert fb_sync.due_pages(Session(bind=connection, join_transaction_mode="create_savepoint"), owner.app.state.settings,
                             now=utcnow() + timedelta(days=1)).count(page_id) == 0


def test_http_401_also_means_expired(synced, graph, connection):
    owner, page_id = synced
    graph.fail[f"/{PAGE_ID}"] = [httpx.Response(401, json={"error": {"message": "x", "type": "OAuthException"}})]
    assert run_sync(owner.app, page_id) == "expired"


def test_rate_limit_raises_retry_later_and_keeps_the_page_connected(synced, graph, connection):
    owner, page_id = synced
    graph.fail[f"/{PAGE_ID}"] = [FakeGraph.error(32, 400, headers={"retry-after": "120"})]
    with pytest.raises(fb_sync.RetryLater) as info:
        run_sync(owner.app, page_id)
    assert info.value.seconds == 120 and info.value.code == "rate_limited"
    page = connection.execute(text("SELECT status, last_error_code FROM facebook_pages WHERE id = :id"), {"id": page_id}).one()
    assert page.status == "connected" and page.last_error_code == "rate_limited"
    graph.fail[f"/{PAGE_ID}"] = [httpx.Response(503, json={})] * 3  # outage: in-request retries exhausted
    with pytest.raises(fb_sync.RetryLater) as info:
        run_sync(owner.app, page_id, attempt=2)
    assert info.value.seconds == 240 and info.value.code == "unavailable"


def test_scheduler_dispatches_only_due_connected_pages(synced, fb_app, connection):
    owner, page_id = synced
    sent: list[str] = []
    # The post-connect jobs ran (``synced`` runs the sync directly): close them so the Pages have no active job.
    connection.execute(text("UPDATE facebook_sync_jobs SET status = 'succeeded', finished_at = now() WHERE status = 'queued'"))

    def page_of(job_id: str) -> str:
        return connection.execute(text("SELECT page_id FROM facebook_sync_jobs WHERE id = :id"), {"id": job_id}).scalar_one()

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert fb_sync.schedule_due(s, owner.app.state.settings, lambda job, _c=0.0: sent.append(job)) == 1
        assert [page_of(j) for j in sent] != [page_id]  # just synced; the second (never synced) Page is due
        assert fb_sync.schedule_due(s, owner.app.state.settings, lambda job, _c=0.0: sent.append(job)) == 0  # its job is active
        s.execute(text("UPDATE facebook_pages SET posts_synced_at = now() - interval '2 hours'"))
        sent.clear()
        assert fb_sync.schedule_due(s, owner.app.state.settings, lambda job, _c=0.0: sent.append(job)) == 1
        assert [page_of(j) for j in sent] == [page_id]  # the other Page still has its queued job: never a duplicate
    from app.worker.queue import TASK_FB_SYNC_PAGE, task_for_job
    assert all(j.startswith("fbj_") and task_for_job(j) == TASK_FB_SYNC_PAGE for j in sent)


# --------------------------------------------------------------------------------------- posting
def test_text_link_photo_and_scheduled_posts_send_the_documented_payloads(synced, graph, connection):
    owner, page_id = synced
    text_post = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Hello from Eko"})
    assert text_post.status_code == 201, text_post.text
    body = text_post.json()
    assert body["status"] == "published" and body["fbPostId"] == f"{PAGE_ID}_9001" and body["permalink"].startswith("https://")
    assert parse_qs(graph.last(f"{PAGE_ID}/feed").content.decode()) == {"message": ["Hello from Eko"]}

    link_post = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Read more", "link": "https://eko.example/apply"})
    assert link_post.status_code == 201
    assert parse_qs(graph.last(f"{PAGE_ID}/feed").content.decode()) == {"message": ["Read more"], "link": ["https://eko.example/apply"]}

    when = (utcnow() + timedelta(days=2)).replace(microsecond=0)
    scheduled = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Later", "scheduledAt": when.isoformat()})
    assert scheduled.status_code == 201 and scheduled.json()["status"] == "scheduled"
    form = parse_qs(graph.last(f"{PAGE_ID}/feed").content.decode())
    assert form == {"message": ["Later"], "published": ["false"], "scheduled_publish_time": [str(int(when.timestamp()))]}

    asset = owner.put(api("/facebook/assets"), content=JPEG, headers={"content-type": "image/jpeg"})
    assert asset.status_code == 201, asset.text
    photo = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Photo!", "imageAssetId": asset.json()["id"]})
    assert photo.status_code == 201 and photo.json()["fbPostId"] == f"{PAGE_ID}_9002"
    request = graph.last(f"{PAGE_ID}/photos")
    assert request.headers["content-type"].startswith("multipart/form-data") and JPEG in request.content and b"Photo!" in request.content
    assert "access_token" in dict(request.url.params) and b"access_token" not in request.content

    listed = owner.get(api(f"/facebook/pages/{page_id}/posts?status=scheduled")).json()
    assert {p["message"] for p in listed["items"]} >= {"Later", "Coming soon"}


@pytest.mark.parametrize("payload, message", [
    ({}, "Write some text"),
    ({"message": "x", "link": "ftp://nope"}, "full web address"),
    ({"message": "x", "scheduledAt": "2020-01-01T00:00:00Z"}, "10 minutes and 30 days"),
])
def test_invalid_posts_are_rejected_before_calling_meta(synced, graph, payload, message):
    owner, page_id = synced
    calls = len(graph.calls)
    response = owner.post(api(f"/facebook/pages/{page_id}/posts"), json=payload)
    assert response.status_code == 422 and message in response.json()["error"]["message"]
    assert len(graph.calls) == calls


def test_link_and_picture_together_are_rejected(synced):
    owner, page_id = synced
    asset = owner.put(api("/facebook/assets"), content=JPEG, headers={"content-type": "image/jpeg"}).json()
    response = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "x", "link": "https://a.example", "imageAssetId": asset["id"]})
    assert response.status_code == 422


def test_viewer_cannot_post_editor_can(synced, viewer, fb_client_as):
    owner, page_id = synced
    assert viewer.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "hi"}).status_code == 403
    assert viewer.put(api("/facebook/assets"), content=JPEG, headers={"content-type": "image/jpeg"}).status_code == 403
    editor = fb_client_as("usr-ananya", app=owner.app)
    assert editor.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "hi"}).status_code == 201
    assert editor.get(api("/facebook/status")).json()["canPublish"] is True
    assert viewer.get(api("/facebook/status")).json()["canPublish"] is False


def test_delete_and_resync_a_post(synced, graph, connection):
    owner, page_id = synced
    post = next(p for p in owner.get(api(f"/facebook/pages/{page_id}/posts")).json()["items"] if p["fbPostId"] == f"{PAGE_ID}_1")
    graph.posts[0]["likes"] = {"summary": {"total_count": 99}}
    refreshed = owner.post(api(f"/facebook/posts/{post['id']}/sync"))
    assert refreshed.status_code == 200 and refreshed.json()["likes"] == 99
    # B6: this post came from the Page (not created in NADIA): the Owner setting "full" and a typed DELETE are both needed.
    assert post["createdInNadia"] is False
    refused = owner.delete(api(f"/facebook/posts/{post['id']}"))
    assert refused.status_code == 409 and refused.json()["error"]["details"]["reason"] == "external_not_allowed", refused.text
    set_external_control(connection, "full")
    assert owner.delete(api(f"/facebook/posts/{post['id']}")).status_code == 422
    assert owner.delete(api(f"/facebook/posts/{post['id']}?confirm=delete")).status_code == 422
    assert graph.count(f"/{PAGE_ID}_1", "DELETE") == 0
    deleted = owner.delete(api(f"/facebook/posts/{post['id']}?confirm=DELETE"))
    assert deleted.status_code == 200 and deleted.json() == {"ok": True, "id": post["id"]}
    assert graph.count(f"/{PAGE_ID}_1", "DELETE") == 1
    assert count(connection, FacebookComment, FacebookComment.post_id == post["id"]) == 0
    remaining = owner.get(api(f"/facebook/pages/{page_id}/posts")).json()["items"]
    assert post["id"] not in [p["id"] for p in remaining]


def set_external_control(connection, mode: str) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.get(Workspace, DEV_WORKSPACE).external_ads_control = mode
        s.commit()


def test_a_post_used_by_an_ad_is_never_deleted(synced, graph, connection):
    """B6: deleting a post an ad runs would break the ad: refused even with "full" and DELETE, nothing sent to Facebook."""
    from app.core.tenancy import bind_workspace
    from app.models import AdsMetaAd

    owner, page_id = synced
    post = next(p for p in owner.get(api(f"/facebook/pages/{page_id}/posts")).json()["items"] if p["fbPostId"] == f"{PAGE_ID}_1")
    set_external_control(connection, "full")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="ad_boost_1", campaign_id="90001", campaign_name="Boost", ad_name="Boosted post",
                        status="ACTIVE", channel="other", metrics={}, breakdowns={}, targeting={},
                        creative={"effective_object_story_id": f"{PAGE_ID}_1"}, last_seen_at=utcnow()))
        s.commit()
    r = owner.delete(api(f"/facebook/posts/{post['id']}?confirm=DELETE"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "post_used_by_ad" and "Boosted post" in r.text, r.text
    assert graph.count(f"/{PAGE_ID}_1", "DELETE") == 0


def test_expired_token_during_an_action_is_reported_and_recorded(synced, graph):
    owner, page_id = synced
    graph.page_tokens.pop(PAGE_TOKEN)  # Meta revoked the Page token
    response = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "hi"})
    assert response.status_code == 409 and response.json()["error"]["code"] == "facebook_token_expired"
    status = next(p for p in owner.get(api("/facebook/status")).json()["pages"] if p["id"] == page_id)
    assert status["status"] == "expired"
    again = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "hi"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "facebook_page_not_connected"


# --------------------------------------------------------------------------------------- comments
def test_reply_hide_unhide_and_delete_comments(synced, graph, connection, viewer):
    owner, page_id = synced
    comments = owner.get(api(f"/facebook/pages/{page_id}/comments?status=unreplied")).json()["items"]
    c2 = comments[0]
    assert viewer.post(api(f"/facebook/comments/{c2['id']}/reply"), json={"message": "no"}).status_code == 403

    replied = owner.post(api(f"/facebook/comments/{c2['id']}/reply"), json={"message": "No fee, apply today."})
    assert replied.status_code == 200 and replied.json()["repliedByPage"] is True and replied.json()["ourReplyId"] == "c2-reply"
    assert parse_qs(graph.last("c2/comments").content.decode()) == {"message": ["No fee, apply today."]}
    assert owner.get(api(f"/facebook/pages/{page_id}/comments?status=unreplied")).json()["total"] == 0

    hidden = owner.post(api(f"/facebook/comments/{c2['id']}/hide"), json={"hidden": True})
    assert hidden.status_code == 200 and hidden.json()["isHidden"] is True
    assert parse_qs(graph.last("/c2").content.decode()) == {"is_hidden": ["true"]}
    shown = owner.post(api(f"/facebook/comments/{c2['id']}/hide"), json={"hidden": False})
    assert shown.json()["isHidden"] is False and parse_qs(graph.last("/c2").content.decode()) == {"is_hidden": ["false"]}

    reply_row = connection.execute(text("SELECT id FROM facebook_comments WHERE fb_comment_id = 'c2-reply'")).scalar_one()
    assert owner.delete(api(f"/facebook/comments/{reply_row}")).status_code == 200  # deleting our reply …
    assert owner.get(api(f"/facebook/pages/{page_id}/comments?status=unreplied")).json()["total"] == 1  # … makes c2 unreplied again
    assert owner.delete(api(f"/facebook/comments/{c2['id']}")).json() == {"ok": True, "id": c2["id"]}
    assert graph.count("/c2", "DELETE") == 1
    assert count(connection, FacebookComment, FacebookComment.fb_comment_id == "c2") == 0
    assert owner.post(api("/facebook/comments/fbcm_00/reply"), json={"message": "x"}).status_code == 404


# --------------------------------------------------------------------------------------- isolation
OTHER = "ws-fb-other"


@pytest.fixture
def other_page(connection):
    """A connected Page (with one post and comment) in a second workspace."""
    from datetime import date

    cipher = TokenCipher(FERNET_KEY, 1)
    ciphertext, version = cipher.encrypt("OTHER-PAGE-TOKEN")
    now = utcnow()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=OTHER, name="Other Co", plan="Starter", timezone="UTC", currency="USD", reporting_start=date(2024, 10, 1),
                        reporting_end=date(2024, 10, 31), reporting_label="Oct 2024", baseline_start=date(2024, 9, 1),
                        baseline_end=date(2024, 9, 30), baseline_label="Sep 2024", last_synced_label="never"))
        s.flush()
        s.add(FacebookPage(id="fbpg_0e1f2a", workspace_id=OTHER, page_id=PAGE_ID, name="Other Page", status="connected", connected_at=now,
                           granted_scopes=ALL_SCOPES, token_ciphertext=ciphertext, token_key_version=version, followers_count=1))
        s.flush()
        s.add(FacebookPost(id="fbpo_0e1f2a", workspace_id=OTHER, page_id="fbpg_0e1f2a", fb_post_id=f"{PAGE_ID}_77", status="published"))
        s.flush()
        s.add(FacebookComment(id="fbcm_0e1f2a", workspace_id=OTHER, page_id="fbpg_0e1f2a", post_id="fbpo_0e1f2a", fb_comment_id="c-other",
                              from_page=False, is_hidden=False, replied_by_page=False))
        s.commit()
    return "fbpg_0e1f2a"


def test_another_workspaces_page_posts_and_comments_are_invisible(synced, other_page, graph):
    owner, _ = synced
    assert "fbpg_0e1f2a" not in [p["id"] for p in owner.get(api("/facebook/status")).json()["pages"]]
    calls = len(graph.calls)
    for method, path, body in [
        ("get", "/facebook/pages/fbpg_0e1f2a/summary", None), ("get", "/facebook/pages/fbpg_0e1f2a/posts", None),
        ("get", "/facebook/pages/fbpg_0e1f2a/comments", None), ("post", "/facebook/pages/fbpg_0e1f2a/posts", {"message": "x"}),
        ("delete", "/facebook/pages/fbpg_0e1f2a", None), ("delete", "/facebook/posts/fbpo_0e1f2a", None),
        ("post", "/facebook/posts/fbpo_0e1f2a/sync", None), ("post", "/facebook/comments/fbcm_0e1f2a/reply", {"message": "x"}),
        ("post", "/facebook/comments/fbcm_0e1f2a/hide", {"hidden": True}), ("delete", "/facebook/comments/fbcm_0e1f2a", None),
    ]:
        response = getattr(owner, method)(api(path), **({"json": body} if body is not None else {}))
        assert response.status_code == 404, (method, path, response.status_code)
    assert len(graph.calls) == calls  # nothing reached Meta


def test_the_same_page_can_be_connected_in_two_workspaces(synced, other_page, connection):
    assert count(connection, FacebookPage, FacebookPage.page_id == PAGE_ID) == 2


# --------------------------------------------------------------------------------------- worker wiring + migration
def test_beat_schedule_and_routing_include_facebook():
    from app.worker.queue import TASK_FB_SCHEDULE, TASK_FB_SYNC_PAGE, build_celery, task_for_job

    app = build_celery("redis://localhost:6379/0", facebook_interval_minutes=30)
    schedule = {entry["task"]: entry["schedule"] for entry in app.conf.beat_schedule.values()}
    assert schedule[TASK_FB_SCHEDULE] == 1800.0
    assert task_for_job("fbpg_0123abcd") == TASK_FB_SYNC_PAGE


def test_facebook_migration_downgrades_and_upgrades(engine, db_url):
    cfg = alembic_config(db_url)
    tables = ("facebook_pages", "facebook_posts", "facebook_comments", "facebook_page_daily")
    command.downgrade(cfg, "b3f1c9d2e4a7")
    present = set(inspect(engine).get_table_names())
    assert not present & set(tables)
    command.upgrade(cfg, "head")
    inspector = inspect(engine)
    assert set(tables) <= set(inspector.get_table_names())
    uniques = {tuple(u["column_names"]) for t in tables for u in inspector.get_unique_constraints(t)}
    assert {("workspace_id", "page_id"), ("page_id", "fb_post_id"), ("page_id", "fb_comment_id"), ("page_id", "date")} <= uniques


# ------------------------------------------------- Page-only onboarding, signed callbacks, Instagram ad identity
SYSTEM_USER_ID = "61550000000009"


def fb_signed_request(payload: dict, secret: str = APP_SECRET) -> str:
    import base64
    import json

    body = base64.urlsafe_b64encode(json.dumps({"algorithm": "HMAC-SHA256", **payload}).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    return f"{sig}.{body}"


class BusinessMeta:
    """Facebook Login for Business (System-user) responses; ``scopes`` decides whether ad accounts may be listed."""

    def __init__(self, scopes) -> None:
        self.scopes = sorted(scopes)
        self.linked_instagram: dict | None = {"id": "17841400000000777", "username": "kiosk_ig"}
        self.pixels: list[dict] = [{"id": "5550001", "name": "Kiosk site"}, {"id": "bad-id", "name": "ignored"}]
        self.calls: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path.split("/v26.0/")[-1]
        params = request.url.params
        if path == "oauth/access_token":
            return httpx.Response(200, json={"access_token": "MOCK-BUSINESS-TOKEN"})
        if path == "debug_token":
            return httpx.Response(200, json={"data": {"app_id": APP_ID, "is_valid": True, "scopes": self.scopes,
                                                      "user_id": SYSTEM_USER_ID}})
        if path == "me" and params["fields"] == "client_business_id":
            return httpx.Response(200, json={"client_business_id": "80021"})
        if path == "me/accounts":
            return httpx.Response(200, json={"data": [{"id": PAGE_ID, "name": "Kiosk Page", "access_token": PAGE_TOKEN}]})
        if path == "me/adaccounts":
            assert "ads_read" in self.scopes, "a Page-only grant must not list ad accounts"
            return httpx.Response(200, json={"data": [{"id": "act_42", "account_id": "42", "name": "Kiosk ads"}]})
        if path == f"{PAGE_ID}/leadgen_forms":
            return httpx.Response(200, json={"data": []})
        if path == PAGE_ID and params["fields"].startswith("instagram_business_account"):
            assert params["access_token"] == PAGE_TOKEN
            return httpx.Response(200, json={"id": PAGE_ID, **({"instagram_business_account": self.linked_instagram}
                                                               if self.linked_instagram else {})})
        if path == f"{PAGE_ID}/subscribed_apps":
            return httpx.Response(200, json={"success": True})
        if path == "act_42/adspixels" and request.method == "GET":
            return httpx.Response(200, json={"data": self.pixels})
        raise AssertionError(f"{request.method} {path}")


def business_owner(owner, meta: BusinessMeta):
    owner.app.state.settings = owner.app.state.settings.model_copy(update={
        "facebook_auth_token_type": "system_user", "facebook_config_id": "9999"})
    owner.app.state.facebook_transport = httpx.MockTransport(meta.handle)
    assert callback(owner, code="good-code", state=start(owner))["facebook"] == "connected"
    return owner


def test_page_only_business_connection_enables_organic_features_without_ads(owner, connection):
    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.ads import sync as ads_sync
    from app.services.facebook import business

    meta = BusinessMeta(business.REQUIRED_SCOPES | {"pages_manage_metadata", "pages_manage_posts"})
    business_owner(owner, meta)
    status = owner.get(api("/facebook/status")).json()["business"]
    assert status["adAccounts"] == [] and status["adsAvailable"] is False
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"}).status_code == 409
    selected = owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID})
    assert selected.status_code == 200, selected.text
    assert selected.json()["pageId"] == PAGE_ID and selected.json()["adAccountId"] is None
    assert not any(r.url.path.endswith("/me/adaccounts") for r in meta.calls)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert row.provider_user_id == SYSTEM_USER_ID and row.credential_generation >= 1
        assert db.scalar(select(FacebookPage).where(FacebookPage.page_id == PAGE_ID)).status == "connected"
        with pytest.raises(business.BusinessAccessError, match="Page-only"):
            ads_sync.credentials(db, owner.app.state.settings, DEV_WORKSPACE)
    assert owner.get(api("/facebook/business/instagram-identities")).status_code == 409


def test_facebook_signed_deauthorization_and_deletion(owner, connection, fb_app):
    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.facebook import business

    business_owner(owner, BusinessMeta(business.FEATURE_SCOPES))
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"}).status_code == 200
    with Session(bind=connection) as db:
        generation = db.get(FacebookBusinessConnection, DEV_WORKSPACE).credential_generation
    with TestClient(fb_app()) as meta_client:
        url = api("/integrations/facebook/deauthorize")
        assert meta_client.post(url, data={"signed_request": fb_signed_request({"user_id": SYSTEM_USER_ID}, "wrong")}).status_code == 400
        assert meta_client.post(url, data={"signed_request": "not-signed"}).status_code == 400
        assert meta_client.post(url, data={"signed_request": fb_signed_request({"user_id": "123"})}).json()["connections"] == 0
        assert meta_client.post(url, data={"signed_request": fb_signed_request({"user_id": SYSTEM_USER_ID})}).json()["connections"] == 1
    with Session(bind=connection) as db:
        row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert row.status == "expired" and row.token_ciphertext is None and row.credential_generation > generation
        assert db.scalar(select(FacebookPage).where(FacebookPage.page_id == PAGE_ID)).token_ciphertext is None

    with TestClient(fb_app()) as meta_client:
        url = api("/integrations/facebook/data-deletion")
        unmatched = meta_client.post(url, data={"signed_request": fb_signed_request({"user_id": "123"})}).json()
        assert meta_client.get(api(f"/integrations/facebook/data-deletion/{unmatched['confirmationCode']}")).json()["status"] == "pending"
        receipt = meta_client.post(url, data={"signed_request": fb_signed_request({"user_id": SYSTEM_USER_ID})}).json()
        assert receipt["url"].endswith(f"/integrations/facebook/data-deletion/{receipt['confirmationCode']}")
        state = meta_client.get(api(f"/integrations/facebook/data-deletion/{receipt['confirmationCode']}")).json()
        assert state["status"] == "completed" and state["completedAt"]
        # Receipts are per app: the Instagram status page never reveals a Facebook receipt.
        assert meta_client.get(api(f"/integrations/instagram/data-deletion/{receipt['confirmationCode']}")).status_code == 404
        assert meta_client.post(url, data={"signed_request": fb_signed_request({"user_id": SYSTEM_USER_ID})}).json() == receipt
    with Session(bind=connection) as db:
        row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert row.status == "disconnected" and row.provider_user_id is None and row.token_ciphertext is None


def test_legacy_login_identity_is_recorded_and_honoured_by_deauthorization(owner, connection, fb_app):
    connect(owner)
    with Session(bind=connection) as db:
        assert {p.provider_user_id for p in db.scalars(select(FacebookPage))} == {LOGIN_USER_ID}
    with TestClient(fb_app()) as meta_client:
        response = meta_client.post(api("/integrations/facebook/deauthorize"),
                                    data={"signed_request": fb_signed_request({"user_id": LOGIN_USER_ID})})
        assert response.json()["connections"] == 2
    with Session(bind=connection) as db:
        pages = list(db.scalars(select(FacebookPage)))
        assert all(p.status == "expired" and p.token_ciphertext is None and p.last_error_code == "app_removed" for p in pages)


def test_instagram_ad_identity_is_chosen_from_the_page_and_rechecked(owner, connection):
    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.facebook import business

    meta = BusinessMeta(business.FEATURE_SCOPES)
    business_owner(owner, meta)
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"}).status_code == 200
    identities = owner.get(api("/facebook/business/instagram-identities"))
    assert identities.status_code == 200 and identities.json() == [{"id": "17841400000000777", "username": "kiosk_ig"}]
    wrong = owner.put(api("/facebook/business/instagram-identity"), json={"instagramActorId": "17841400000000999"})
    assert wrong.status_code == 409
    chosen = owner.put(api("/facebook/business/instagram-identity"), json={"instagramActorId": "17841400000000777"})
    assert chosen.status_code == 200 and chosen.json()["instagramActorId"] == "17841400000000777"

    # Reconnecting keeps a still-valid identity; the Page losing the link clears it at publish-time verification.
    assert callback(owner, code="good-code", state=start(owner))["facebook"] == "connected"
    assert owner.get(api("/facebook/status")).json()["business"]["instagramActorId"] == "17841400000000777"
    meta.linked_instagram = None
    client = FacebookClient(owner.app.state.settings, transport=owner.app.state.facebook_transport)
    try:
        with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
            with pytest.raises(business.BusinessAccessError, match="no longer links"):
                business.verified_instagram_actor(db, owner.app.state.settings, client, DEV_WORKSPACE)
            assert db.get(FacebookBusinessConnection, DEV_WORKSPACE).instagram_actor_id is None
    finally:
        client.close()
    cleared = owner.put(api("/facebook/business/instagram-identity"), json={"instagramActorId": None})
    assert cleared.status_code == 200 and cleared.json()["instagramActorId"] is None


def test_workspace_pixel_is_discovered_selected_and_rechecked(owner, connection):
    """ADS-OAUTH-2: Pixels come from the workspace's own ad account (GET only); a selection Meta stops listing is cleared."""
    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.facebook import business

    meta = BusinessMeta(business.FEATURE_SCOPES)
    business_owner(owner, meta)
    assert owner.get(api("/facebook/business/pixels")).status_code == 409  # no ad account selected yet
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"}).status_code == 200
    found = owner.get(api("/facebook/business/pixels"))
    assert found.status_code == 200 and found.json() == [{"id": "5550001", "name": "Kiosk site"}]
    assert owner.put(api("/facebook/business/pixel"), json={"pixelId": "5550999"}).status_code == 409
    chosen = owner.put(api("/facebook/business/pixel"), json={"pixelId": "5550001"})
    assert chosen.status_code == 200 and chosen.json()["pixelId"] == "5550001" and chosen.json()["pixelVerifiedAt"]
    assert all(r.method == "GET" for r in meta.calls if "adspixels" in r.url.path)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        scoped = business.ads_settings(db, owner.app.state.settings, DEV_WORKSPACE)
        assert scoped is not None and scoped.meta_ads_pixel_id == "5550001"

    # Reconnecting keeps a still-assigned Pixel.
    assert callback(owner, code="good-code", state=start(owner))["facebook"] == "connected"
    assert owner.get(api("/facebook/status")).json()["business"]["pixelId"] == "5550001"

    # Meta no longer lists it: the publish-time check refuses and clears it.
    meta.pixels = []
    client = FacebookClient(owner.app.state.settings, transport=owner.app.state.facebook_transport)
    try:
        with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
            with pytest.raises(business.BusinessAccessError, match="no longer available"):
                business.verified_pixel(db, owner.app.state.settings, client, DEV_WORKSPACE)
            row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
            assert row.pixel_id is None and row.pixels == []
    finally:
        client.close()
    cleared = owner.put(api("/facebook/business/pixel"), json={"pixelId": None})
    assert cleared.status_code == 200 and cleared.json()["pixelId"] is None


def test_pixel_selection_is_dropped_when_the_ad_account_changes(owner, connection):
    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.facebook import business

    meta = BusinessMeta(business.FEATURE_SCOPES)
    business_owner(owner, meta)
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"}).status_code == 200
    assert owner.put(api("/facebook/business/pixel"), json={"pixelId": "5550001"}).status_code == 200
    # Page only (no ad account): the Pixel belonged to the old account's assignments.
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": None}).status_code == 200
    with Session(bind=connection) as db:
        row = db.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert row.pixel_id is None and row.pixels == [] and row.pixel_verified_at is None


def test_page_webhook_subscription_lifecycle(owner, connection):
    from app.services.facebook import business

    meta = BusinessMeta(business.FEATURE_SCOPES)
    business_owner(owner, meta)
    assert owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"}).status_code == 200
    subscribed = owner.post(api("/facebook/business/subscribe"))
    assert subscribed.status_code == 200 and subscribed.json()["subscribedFields"] == ["feed", "leadgen"]
    assert owner.get(api("/facebook/status")).json()["business"]["pageWebhookStatus"] == "subscribed"
    assert callback(owner, code="good-code", state=start(owner))["facebook"] == "connected"
    assert owner.get(api("/facebook/status")).json()["business"]["pageWebhookStatus"] == "resubscribe_required"
    removed = owner.delete(api("/facebook/business/subscribe"))
    assert removed.status_code == 200 and removed.json()["webhookStatus"] == "unsubscribed"
    assert [r.method for r in meta.calls if r.url.path.endswith("/subscribed_apps")] == ["POST", "DELETE"]


def test_a_page_owned_by_another_workspace_is_refused_without_changing_its_owner(owner, other_page, connection):
    from app.services.facebook import business

    meta = BusinessMeta(business.FEATURE_SCOPES)
    business_owner(owner, meta)
    refused = owner.put(api("/facebook/business/assets"), json={"pageId": PAGE_ID, "adAccountId": "42"})
    assert refused.status_code == 409 and "another workspace" in refused.json()["error"]["message"].lower()
    assert owner.get(api("/facebook/status")).json()["business"]["pageId"] is None
    assert not [r for r in meta.calls if r.url.path.endswith("/subscribed_apps")]
    with Session(bind=connection) as db:
        page = db.get(FacebookPage, other_page)
        assert page.status == "connected" and page.token_ciphertext is not None


def test_posts_sync_stores_every_page(owner, graph, connection):
    """P1-21a: the posts sync follows Meta's cursor across pages; nothing past the first page is lost or marked deleted."""
    graph.posts = [{"id": f"{PAGE_ID}_{100 + i}", "message": f"Post {i}", "created_time": graph_time(i % 20), "is_published": True,
                    "likes": {"summary": {"total_count": 0}}, "comments": {"summary": {"total_count": 0}}} for i in range(7)]
    graph.posts_page_size = 3
    connect(owner)
    page = page_by_meta_id(connection)
    assert run_sync(owner.app, page.id) == "ok"
    stored = owner.get(api(f"/facebook/pages/{page.id}/posts?pageSize=50")).json()["items"]
    assert sorted(p["fbPostId"] for p in stored if p["status"] == "published") == sorted(p["id"] for p in graph.posts)
    assert [r.url.params.get("after") for r in graph.calls if r.url.path.endswith(f"/{PAGE_ID}/posts")] == [None, "3", "6"]


def test_edit_a_post_only_after_meta_confirms(synced, graph, connection, viewer):
    """P1-21c: the stored text changes only when Meta answers success; failures leave it as it was; Viewer cannot edit;
    a post made outside NADIA needs the Owner's "full" setting."""
    owner, page_id = synced
    post = next(p for p in owner.get(api(f"/facebook/pages/{page_id}/posts")).json()["items"] if p["fbPostId"] == f"{PAGE_ID}_1")
    path = api(f"/facebook/posts/{post['id']}")
    assert viewer.patch(path, json={"message": "x"}).status_code == 403
    refused = owner.patch(path, json={"message": "New text"})
    assert refused.status_code == 409 and refused.json()["error"]["details"]["reason"] == "external_not_allowed"
    set_external_control(connection, "full")
    assert graph.count(f"/{PAGE_ID}_1", "POST") == 0

    graph.fail[f"/{PAGE_ID}_1"] = [graph.error(200, status=403)]
    failed = owner.patch(path, json={"message": "New text"})
    assert failed.status_code >= 400
    graph.fail[f"/{PAGE_ID}_1"] = [httpx.Response(200, json={"success": False})]
    assert owner.patch(path, json={"message": "New text"}).status_code >= 400
    assert next(p for p in owner.get(api(f"/facebook/pages/{page_id}/posts")).json()["items"] if p["id"] == post["id"])["message"] == "First post"

    ok = owner.patch(path, json={"message": "  New text  "})
    assert ok.status_code == 200, ok.text
    assert ok.json()["message"] == "New text"
    sent = graph.last(f"/{PAGE_ID}_1", "POST")
    assert dict(parse_qsl(sent.content.decode()))["message"] == "New text"
    assert owner.patch(path, json={"message": ""}).status_code == 422



def test_facebook_pictures_and_videos_larger_than_the_general_body_limit_upload(owner):
    """A real phone photo is ~2 MB and a video tens of MB: the 1 MB request limit must not apply to these two uploads."""
    big_jpeg = JPEG[:-2] + b"\x00" * 2_000_000 + b"\xff\xd9"
    asset = owner.put(api("/facebook/assets"), content=big_jpeg, headers={"content-type": "image/jpeg"})
    assert asset.status_code == 201, asset.text
    big_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 3_000_000
    video = owner.put(api("/facebook/videos"), content=big_mp4, headers={"content-type": "video/mp4"})
    assert video.status_code == 201, video.text
    too_big = JPEG[:-2] + b"\x00" * (9 * 1024 * 1024) + b"\xff\xd9"
    assert owner.put(api("/facebook/assets"), content=too_big, headers={"content-type": "image/jpeg"}).status_code == 413
    # Everything else keeps the 1 MB limit.
    assert owner.put(api("/facebook/business/pixel"), content=b"{}" + b" " * 1_100_000,
                     headers={"content-type": "application/json"}).status_code == 413


def test_nginx_lets_facebook_post_uploads_through():
    import pathlib

    conf = (pathlib.Path(__file__).resolve().parents[2] / "frontend" / "deploy" / "nginx.conf").read_text(encoding="utf-8")
    for path, size in (("/api/v1/facebook/assets", "9m"), ("/api/v1/facebook/videos", "51m")):
        block = conf.split(f"location = {path} {{", 1)[1].split("}", 1)[0]
        assert f"client_max_body_size {size};" in block and "proxy_pass http://api:8000;" in block
