"""Google sign-in / sign-up against a fake Google (local RSA key + JWKS stub, no network)."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterator
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.main import create_app
from app.models import ActivityEvent, AuthSession, TeamMember, User
from app.services import google_auth

from .conftest import UNREACHABLE_DB, api, make_settings

CLIENT_ID = "fake-client-id.apps.googleusercontent.com"
KID = "test-key-1"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _jwk() -> dict:
    numbers = _KEY.public_key().public_numbers()
    return {"kty": "RSA", "alg": "RS256", "use": "sig", "kid": KID,
            "n": _b64(numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, "big")), "e": _b64(numbers.e.to_bytes(3, "big"))}


def make_id_token(claims: dict, *, key=_KEY, kid: str = KID) -> str:
    header = _b64(json.dumps({"alg": "RS256", "kid": kid, "typ": "JWT"}).encode())
    payload = _b64(json.dumps(claims).encode())
    signature = key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64(signature)}"


class FakeGoogle:
    """Token endpoint + JWKS. ``claims`` (merged over defaults) shape the next ID token; the nonce is echoed."""

    def __init__(self) -> None:
        self.overrides: dict = {}
        self.nonce: str | None = None
        self.token_requests: list[dict] = []
        self.jwks_requests = 0
        self.sign_with = _KEY

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url == google_auth.JWKS_URL:
            self.jwks_requests += 1
            return httpx.Response(200, json={"keys": [_jwk()]}, headers={"Cache-Control": "public, max-age=3600"})
        if str(request.url) == google_auth.TOKEN_URL:
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            now = int(time.time())
            claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "azp": CLIENT_ID, "sub": "google-sub-1",
                      "email": "new.joiner@eko.co.in", "email_verified": True, "name": "New Joiner", "iat": now, "exp": now + 600,
                      "nonce": self.nonce}
            claims.update(self.overrides)
            return httpx.Response(200, json={"access_token": "fake-access", "id_token": make_id_token(claims, key=self.sign_with),
                                             "token_type": "Bearer", "expires_in": 3599})
        return httpx.Response(404)


def google_app(connection, db_url: str, fake: FakeGoogle, **overrides):
    overrides.setdefault("allowed_email_domains", ["eko.co.in"])
    overrides.setdefault("signup_workspace_id", "ws-eko-india")
    settings = make_settings(db_url, google_client_id=CLIENT_ID, google_client_secret="fake-google-secret-for-tests", **overrides)
    app = create_app(settings)
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    app.state.google_client = google_auth.GoogleClient(settings, http=httpx.Client(transport=httpx.MockTransport(fake.handler)))
    return app


@pytest.fixture
def fake() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
def gclient(connection, db_url, fake) -> Iterator[TestClient]:
    with TestClient(google_app(connection, db_url, fake)) as c:
        yield c


def start(client: TestClient, fake: FakeGoogle, mode: str = "login", next_path: str | None = None) -> dict:
    params = {"mode": mode} | ({"next": next_path} if next_path else {})
    response = client.get(api("/auth/google/start"), params=params, follow_redirects=False)
    assert response.status_code == 303, response.text
    location = urlparse(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == google_auth.AUTHORIZE_URL
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    fake.nonce = query["nonce"]
    return query


def callback(client: TestClient, **params) -> httpx.Response:
    return client.get(api("/auth/google/callback"), params=params, follow_redirects=False)


def outcome(response: httpx.Response) -> tuple[str, dict]:
    assert response.status_code == 303, response.text
    location = urlparse(response.headers["location"])
    return location.path, {k: v[0] for k, v in parse_qs(location.query).items()}


# ------------------------------------------------------------------------------------- no database
def test_providers_and_start_when_not_configured(offline_client):
    assert offline_client.get(api("/auth/providers")).json() == {"password": True, "google": False, "passwordReset": True, "signup": True}
    response = offline_client.get(api("/auth/google/start"), follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].endswith("/login?google=error")


def test_google_needs_id_and_secret_and_derives_the_redirect_uri():
    only_id = make_settings(UNREACHABLE_DB, google_client_id=CLIENT_ID)
    assert not only_id.google_configured
    full = make_settings(UNREACHABLE_DB, google_client_id=CLIENT_ID, google_client_secret="x")
    assert full.google_configured and full.google_callback_url == "http://localhost:8100/api/v1/auth/google/callback"
    with pytest.raises(ValueError):
        make_settings(UNREACHABLE_DB, google_redirect_uri="https://api.example.com/wrong/path")


def test_start_uses_pkce_state_nonce_and_a_signed_flow_cookie():
    app = create_app(make_settings(UNREACHABLE_DB, google_client_id=CLIENT_ID, google_client_secret="fake"))
    with TestClient(app) as c:
        fake = FakeGoogle()
        query = start(c, fake, mode="signup", next_path="https://evil.example")
        assert query["client_id"] == CLIENT_ID and query["code_challenge_method"] == "S256" and len(query["code_challenge"]) == 43
        assert query["scope"] == "openid email profile" and query["redirect_uri"].endswith("/api/v1/auth/google/callback")
        raw = c.cookies.get(google_auth.FLOW_COOKIE)
        flow = google_auth.decode_flow(app.state.settings, raw)
        assert flow.state == query["state"] and flow.nonce == query["nonce"] and flow.mode == "signup"
        assert flow.next == "/dashboard"  # open redirect rejected
        payload, mac = raw.split(".")
        assert google_auth.decode_flow(app.state.settings, f"{payload}.{'0' * len(mac)}") is None  # tampered


# ---------------------------------------------------------------------------------------- database
def test_state_mismatch_is_rejected(gclient, fake, db_session):
    start(gclient, fake)
    path, query = outcome(callback(gclient, state="not-the-state", code="abc"))
    assert path == "/login" and query == {"google": "error"}
    assert fake.token_requests == []  # the code is never exchanged
    assert db_session.scalar(select(User).where(User.email == "new.joiner@eko.co.in")) is None


def test_missing_flow_cookie_is_rejected(gclient, fake):
    query = start(gclient, fake)
    gclient.cookies.clear()
    assert outcome(callback(gclient, state=query["state"], code="abc"))[1] == {"google": "error"}
    assert fake.token_requests == []


def test_nonce_mismatch_is_rejected(gclient, fake, db_session):
    query = start(gclient, fake)
    fake.overrides = {"nonce": "another-nonce"}
    assert outcome(callback(gclient, state=query["state"], code="abc"))[1] == {"google": "error"}
    assert db_session.scalar(select(User).where(User.email == "new.joiner@eko.co.in")) is None


def test_unverified_email_is_rejected(gclient, fake, db_session):
    query = start(gclient, fake)
    fake.overrides = {"email_verified": False}
    assert outcome(callback(gclient, state=query["state"], code="abc"))[1] == {"google": "error"}
    assert db_session.scalar(select(User).where(User.email == "new.joiner@eko.co.in")) is None


@pytest.mark.parametrize("override", [{"aud": "someone-else.apps.googleusercontent.com"}, {"iss": "https://evil.example"},
                                      {"exp": int(time.time()) - 3600}])
def test_wrong_audience_issuer_or_expired_token_is_rejected(gclient, fake, db_session, override):
    query = start(gclient, fake)
    fake.overrides = override
    assert outcome(callback(gclient, state=query["state"], code="abc"))[1] == {"google": "error"}
    assert db_session.scalar(select(User).where(User.email == "new.joiner@eko.co.in")) is None


def test_token_signed_by_another_key_is_rejected(gclient, fake):
    query = start(gclient, fake)
    fake.sign_with = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert outcome(callback(gclient, state=query["state"], code="abc"))[1] == {"google": "error"}


def test_user_cancelled(gclient, fake):
    query = start(gclient, fake, mode="signup")
    path, params = outcome(callback(gclient, state=query["state"], error="access_denied"))
    assert path == "/signup" and params == {"google": "cancelled"}


def test_new_user_files_a_pending_signup_request(gclient, fake, db_session):
    query = start(gclient, fake, mode="signup")
    response = callback(gclient, state=query["state"], code="auth-code")
    path, params = outcome(response)
    assert path == "/signup" and params == {"google": "pending"}
    assert "nadia_session" not in response.headers.get("set-cookie", "")
    form = fake.token_requests[0]
    assert form["code"] == "auth-code" and form["grant_type"] == "authorization_code" and len(form["code_verifier"]) >= 43
    user = db_session.scalar(select(User).where(User.email == "new.joiner@eko.co.in"))
    assert user is not None and user.google_sub == "google-sub-1" and user.password_hash is None and user.name == "New Joiner"
    member = db_session.scalar(select(TeamMember).where(TeamMember.user_id == user.id))
    assert member.status == "pending" and member.access == "Viewer"
    assert db_session.scalar(select(AuthSession).where(AuthSession.user_id == user.id)) is None  # never auto-granted

    # Signing in again before approval only says "pending".
    query = start(gclient, fake)
    assert outcome(callback(gclient, state=query["state"], code="again"))[1] == {"google": "pending"}


def test_domain_not_allowed(gclient, fake, db_session):
    query = start(gclient, fake, mode="signup")
    fake.overrides = {"email": "someone@gmail.com"}
    assert outcome(callback(gclient, state=query["state"], code="abc")) == ("/signup", {"google": "not_allowed"})
    assert db_session.scalar(select(User).where(User.email == "someone@gmail.com")) is None


def test_existing_user_is_linked_on_first_use_and_signed_in(connection, db_url, fake, db_session):
    owner = db_session.get(User, "usr_test_usr-mansi")
    with TestClient(google_app(connection, db_url, fake, allowed_email_domains=[])) as c:
        query = start(c, fake, next_path="/leads?lead=lead-1")
        fake.overrides = {"email": owner.email.upper(), "sub": "google-owner-sub", "name": "Someone Else"}
        response = callback(c, state=query["state"], code="abc")
        assert response.status_code == 303 and response.headers["location"] == "http://localhost:5173/leads?lead=lead-1"
        assert "nadia_session=" in response.headers["set-cookie"]
        me = c.get(api("/auth/me"))
        assert me.status_code == 200 and me.json()["user"]["id"] == owner.id
        db_session.expire_all()
        assert db_session.get(User, owner.id).google_sub == "google-owner-sub"
        kinds = [e.payload.get("type") for e in db_session.scalars(select(ActivityEvent).where(ActivityEvent.category == "security"))]
        assert "AUTH_GOOGLE_LINKED" in kinds

        # A different Google account claiming the same email cannot take the account over.
        query = start(c, fake)
        fake.overrides = {"email": owner.email, "sub": "attacker-sub"}
        assert outcome(callback(c, state=query["state"], code="abc"))[1] == {"google": "error"}


def test_account_without_password_signs_in_with_google(connection, db_url, fake, db_session):
    member = db_session.get(TeamMember, "usr-rahul")
    user = db_session.get(User, member.user_id)
    user.password_hash, user.google_sub = None, "rahul-sub"
    db_session.commit()
    with TestClient(google_app(connection, db_url, fake, allowed_email_domains=[])) as c:
        assert c.post(api("/auth/login"), json={"email": user.email, "password": "anything-at-all-123"}).status_code == 401
        query = start(c, fake)
        fake.overrides = {"email": user.email, "sub": "rahul-sub"}
        assert callback(c, state=query["state"], code="abc").headers["location"] == "http://localhost:5173/dashboard"
        assert c.get(api("/auth/me")).json()["user"]["id"] == user.id


def test_jwks_is_cached(gclient, fake):
    for _ in range(2):
        query = start(gclient, fake)
        callback(gclient, state=query["state"], code="abc")
    assert fake.jwks_requests == 1


# ------------------------------------------------------------------- first-run bootstrap (BOOTSTRAP_OWNER_EMAILS)
def _empty_database(connection) -> None:
    from sqlalchemy import text

    from app.models import Base

    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    connection.execute(text(f"TRUNCATE {tables} CASCADE"))


def test_bootstrap_owner_creates_the_first_workspace_on_an_empty_database(connection, db_url, fake, db_session):
    from app.models import Workspace

    _empty_database(connection)
    with TestClient(google_app(connection, db_url, fake, bootstrap_owner_emails="first.owner@eko.co.in",
                               signup_workspace_id=None)) as c:
        query = start(c, fake)
        fake.overrides = {"email": "First.Owner@eko.co.in", "sub": "boot-sub", "name": "First Owner"}
        response = callback(c, state=query["state"], code="abc")
        assert response.headers["location"] == "http://localhost:5173/dashboard"
        me = c.get(api("/auth/me")).json()
        assert me["user"]["email"] == "first.owner@eko.co.in" and me["role"] == "Owner"
        db_session.expire_all()
        workspace = db_session.get(Workspace, "ws-eko-india")
        assert workspace is not None and workspace.name == "Eko India" and workspace.is_demo is False
        user = db_session.scalar(select(User).where(User.email == "first.owner@eko.co.in"))
        assert user.password_hash is None and user.google_sub == "boot-sub"
        kinds = [e.payload.get("type") for e in db_session.scalars(select(ActivityEvent).where(ActivityEvent.category == "security"))]
        assert "AUTH_BOOTSTRAP_OWNER" in kinds

        # Once a workspace exists, the next listed email is NOT made an owner: it only files a request.
        query = start(c, fake)
        fake.overrides = {"email": "second@eko.co.in", "sub": "second-sub"}
        assert outcome(callback(c, state=query["state"], code="abc"))[1] == {"google": "pending"}
        assert db_session.scalar(select(func.count()).select_from(Workspace)) == 1


def test_bootstrap_is_off_for_unlisted_emails_and_when_a_workspace_exists(connection, db_url, fake, db_session):
    from app.models import Workspace

    # A workspace exists (the seed): a listed email gets the normal pending request, no new workspace.
    with TestClient(google_app(connection, db_url, fake, bootstrap_owner_emails="new.joiner@eko.co.in")) as c:
        query = start(c, fake)
        assert outcome(callback(c, state=query["state"], code="abc"))[1] == {"google": "pending"}
    count = db_session.scalar(select(func.count()).select_from(Workspace))

    # Empty database but the email is not listed: nothing is created.
    _empty_database(connection)
    with TestClient(google_app(connection, db_url, fake, bootstrap_owner_emails="someone.else@eko.co.in",
                               signup_workspace_id=None)) as c:
        query = start(c, fake)
        assert outcome(callback(c, state=query["state"], code="abc"))[1]["google"] in {"signup_disabled", "no_access"}
        db_session.expire_all()
        assert db_session.scalar(select(func.count()).select_from(Workspace)) == 0
    assert count >= 1


def test_flow_cookie_path_follows_the_public_sub_path(connection, db_url, fake):
    """Behind a proxy under /eko-social-analytics/ the browser only returns the flow cookie when its Path is the
    public one; a Path of /api/v1/auth/google made every Google sign-in on the server fail."""
    redirect = "https://indev.eko.in/eko-social-analytics/api/v1/auth/google/callback"
    with TestClient(google_app(connection, db_url, fake, google_redirect_uri=redirect)) as c:
        response = c.get(api("/auth/google/start"), params={"mode": "login"}, follow_redirects=False)
        cookie = response.headers["set-cookie"]
        assert "Path=/eko-social-analytics/api/v1/auth/google;" in cookie or cookie.endswith("Path=/eko-social-analytics/api/v1/auth/google")
    with TestClient(google_app(connection, db_url, fake)) as c:  # local default stays /api/v1/auth/google
        response = c.get(api("/auth/google/start"), params={"mode": "login"}, follow_redirects=False)
        assert "Path=/api/v1/auth/google" in response.headers["set-cookie"]
