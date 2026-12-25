"""Google sign-in / sign-up (OAuth 2.0 authorization code flow + PKCE, OpenID Connect ID token).

Flow:
1. ``GET /auth/google/start`` creates ``state``, ``nonce`` and a PKCE ``code_verifier``. They travel in a short-lived,
   HMAC-signed, HttpOnly cookie scoped to ``<API>/auth/google`` (nothing is stored server-side before sign-in).
2. ``GET /auth/google/callback`` checks the cookie signature/expiry and the ``state``, exchanges the code (with the
   verifier and the client secret) and verifies the ID token: RS256 signature against Google's JWKS (cached),
   ``iss``, ``aud``, ``exp``/``iat``, ``nonce`` and ``email_verified``.
3. Existing account: the Google ``sub`` is linked on first use, then the normal session cookie is issued.
   No account: exactly like ``POST /auth/signup`` — allowed domains only, a *pending* membership an Owner/Admin
   must approve. Google never grants access by itself.

Tokens, codes and ID tokens are never logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.names import name_from_email
from app.models import AuthSession, TeamMember, User, Workspace

from . import auth as svc
from .common import utcnow

logger = logging.getLogger("nadia.auth.google")

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})
FLOW_COOKIE = "nadia_google_flow"
FLOW_TTL_SECONDS = 600
CLOCK_SKEW_SECONDS = 60

Mode = Literal["login", "signup"]
# Values of ?google= on the frontend redirect. "signed_in" is never sent (success lands on the app page itself).
OUTCOMES = frozenset({"pending", "not_allowed", "no_access", "signup_disabled", "cancelled", "error"})


class GoogleAuthError(Exception):
    """Anything that must end the flow with ?google=<outcome>. The message is for logs only (no secrets)."""

    def __init__(self, outcome: str, reason: str) -> None:
        super().__init__(reason)
        self.outcome = outcome if outcome in OUTCOMES else "error"


# ------------------------------------------------------------------------------------ helpers
def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def safe_next(raw: str | None) -> str:
    """Only same-app paths (mirrors the frontend's safeNext): no absolute / protocol-relative URLs or control chars."""
    if not raw or not raw.startswith("/") or raw.startswith("//") or any(c == "\\" or ord(c) < 0x20 for c in raw) or len(raw) > 500:
        return "/dashboard"
    if raw.startswith(("/login", "/signup", "/accept-invite", "/forgot-password", "/reset-password")):
        return "/dashboard"
    return raw


# ------------------------------------------------------------------------------- flow cookie
@dataclass(frozen=True)
class FlowState:
    state: str
    nonce: str
    code_verifier: str
    mode: Mode
    next: str
    expires: int


def new_flow(mode: str, next_path: str | None) -> FlowState:
    return FlowState(state=secrets.token_urlsafe(32), nonce=secrets.token_urlsafe(32), code_verifier=secrets.token_urlsafe(64),
                     mode="signup" if mode == "signup" else "login", next=safe_next(next_path), expires=int(time.time()) + FLOW_TTL_SECONDS)


def _flow_mac(settings: Settings, payload: str) -> str:
    return hmac.new(settings.signing_key, f"google-flow:{payload}".encode(), hashlib.sha256).hexdigest()


def encode_flow(settings: Settings, flow: FlowState) -> str:
    payload = _b64url(json.dumps({"s": flow.state, "n": flow.nonce, "v": flow.code_verifier, "m": flow.mode, "x": flow.next,
                                  "e": flow.expires}, separators=(",", ":")).encode())
    return f"{payload}.{_flow_mac(settings, payload)}"


def decode_flow(settings: Settings, raw: str | None) -> FlowState | None:
    """The signed flow cookie, or None when it is missing, tampered with or expired."""
    if not raw or raw.count(".") != 1 or len(raw) > 2000:
        return None
    payload, mac = raw.split(".")
    if not hmac.compare_digest(_flow_mac(settings, payload), mac):
        return None
    try:
        data = json.loads(_b64url_decode(payload))
        flow = FlowState(state=str(data["s"]), nonce=str(data["n"]), code_verifier=str(data["v"]),
                         mode="signup" if data["m"] == "signup" else "login", next=safe_next(str(data["x"])), expires=int(data["e"]))
    except (ValueError, KeyError, TypeError):
        return None
    return flow if flow.expires >= int(time.time()) else None


def authorize_url(settings: Settings, flow: FlowState) -> str:
    challenge = _b64url(hashlib.sha256(flow.code_verifier.encode()).digest())
    params = {
        "client_id": settings.google_client_id, "redirect_uri": settings.google_callback_url, "response_type": "code",
        "scope": "openid email profile", "state": flow.state, "nonce": flow.nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


# ------------------------------------------------------------------------------- Google client
class GoogleClient:
    """Token exchange + JWKS (cached per process, refreshed on an unknown key id at most once a minute)."""

    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self._settings = settings
        self._http = http or httpx.Client(timeout=settings.google_http_timeout_seconds)
        self._lock = threading.Lock()
        self._keys: dict[str, dict[str, Any]] = {}
        self._keys_expire_at = 0.0
        self._last_fetch = 0.0

    def exchange_code(self, code: str, code_verifier: str) -> dict[str, Any]:
        settings = self._settings
        try:
            response = self._http.post(TOKEN_URL, data={
                "code": code, "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value() if settings.google_client_secret else "",
                "redirect_uri": settings.google_callback_url, "grant_type": "authorization_code", "code_verifier": code_verifier,
            }, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise GoogleAuthError("error", f"token endpoint unreachable ({exc.__class__.__name__})") from None
        if response.status_code != 200:
            raise GoogleAuthError("error", f"token endpoint answered {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise GoogleAuthError("error", "token endpoint returned invalid JSON") from None

    def _fetch_keys(self) -> None:
        try:
            response = self._http.get(JWKS_URL, headers={"Accept": "application/json"})
            response.raise_for_status()
            keys = {k["kid"]: k for k in response.json().get("keys", []) if isinstance(k, dict) and k.get("kid")}
        except (httpx.HTTPError, ValueError, KeyError, AttributeError) as exc:
            raise GoogleAuthError("error", f"JWKS unavailable ({exc.__class__.__name__})") from None
        max_age = 3600
        for part in response.headers.get("cache-control", "").split(","):
            name, _, value = part.strip().partition("=")
            if name == "max-age" and value.isdigit():
                max_age = min(int(value), 24 * 3600)
        now = time.monotonic()
        self._keys, self._keys_expire_at, self._last_fetch = keys, now + max_age, now

    def signing_key(self, kid: str) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            if not self._keys or now >= self._keys_expire_at or (kid not in self._keys and now - self._last_fetch > 60):
                self._fetch_keys()
            key = self._keys.get(kid)
        if key is None:
            raise GoogleAuthError("error", "ID token signed with an unknown key")
        return key


def verify_id_token(settings: Settings, client: GoogleClient, id_token: str, *, nonce: str) -> dict[str, Any]:
    """Validates a Google ID token and returns its claims. Raises GoogleAuthError on any problem."""
    try:
        header_b64, payload_b64, signature_b64 = id_token.split(".")
        header = json.loads(_b64url_decode(header_b64))
        claims = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(signature_b64)
    except ValueError:
        raise GoogleAuthError("error", "malformed ID token") from None
    if not isinstance(header, dict) or not isinstance(claims, dict) or header.get("alg") != "RS256" or not header.get("kid"):
        raise GoogleAuthError("error", "unexpected ID token header")
    jwk = client.signing_key(str(header["kid"]))
    if jwk.get("kty") != "RSA" or jwk.get("alg", "RS256") != "RS256":
        raise GoogleAuthError("error", "unexpected JWKS key type")
    try:
        public_key = rsa.RSAPublicNumbers(int.from_bytes(_b64url_decode(jwk["e"]), "big"),
                                          int.from_bytes(_b64url_decode(jwk["n"]), "big")).public_key()
        public_key.verify(signature, f"{header_b64}.{payload_b64}".encode(), padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, KeyError, ValueError):
        raise GoogleAuthError("error", "ID token signature is invalid") from None

    now = time.time()
    if claims.get("iss") not in ISSUERS:
        raise GoogleAuthError("error", "ID token issuer mismatch")
    aud = claims.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if settings.google_client_id not in audiences or (len(audiences) > 1 and claims.get("azp") != settings.google_client_id):
        raise GoogleAuthError("error", "ID token audience mismatch")
    try:
        exp, iat = float(claims["exp"]), float(claims.get("iat", now))
    except (KeyError, TypeError, ValueError):
        raise GoogleAuthError("error", "ID token has no valid expiry") from None
    if exp < now - CLOCK_SKEW_SECONDS or iat > now + CLOCK_SKEW_SECONDS:
        raise GoogleAuthError("error", "ID token expired or not yet valid")
    if not isinstance(claims.get("nonce"), str) or not hmac.compare_digest(claims["nonce"], nonce):
        raise GoogleAuthError("error", "ID token nonce mismatch")
    if claims.get("email_verified") not in (True, "true"):
        raise GoogleAuthError("error", "Google email is not verified")
    if not isinstance(claims.get("sub"), str) or not claims["sub"] or not isinstance(claims.get("email"), str) or "@" not in claims["email"]:
        raise GoogleAuthError("error", "ID token lacks sub/email")
    return claims


# ------------------------------------------------------------------------------- account logic
@dataclass
class GoogleResult:
    outcome: Literal["signed_in", "pending"]
    user: User | None = None
    member: TeamMember | None = None
    token: str | None = None
    session: AuthSession | None = None
    linked: bool = False
    new_request: TeamMember | None = None
    bootstrapped: bool = False


def complete_sign_in(db: Session, settings: Settings, claims: dict[str, Any], *, ip: str | None, user_agent: str | None) -> GoogleResult:
    """Signs in (linking the Google account on first use) or files a pending sign-up request."""
    sub, email = str(claims["sub"]), str(claims["email"]).strip().lower()
    if not settings.email_domain_allowed(email):
        raise GoogleAuthError("not_allowed", "email domain not allowed")

    user = db.scalar(select(User).where(User.google_sub == sub))
    linked = False
    if user is None:
        user = svc.find_user_by_email(db, email)
        if user is not None:
            if user.google_sub and user.google_sub != sub:
                raise GoogleAuthError("error", "account already linked to a different Google account")
            user.google_sub, linked = sub, True

    bootstrapped = False
    if user is None:
        if not _can_bootstrap(db, settings, email):
            return _request_access(db, settings, claims, email=email, sub=sub)
        user = _bootstrap_owner(db, settings, claims, email=email, sub=sub)
        bootstrapped = True

    if not user.is_active:
        raise GoogleAuthError("no_access", "account disabled")
    membership = svc._active_membership(db, user.id)
    if membership is None:
        pending = db.scalar(select(TeamMember.id).where(TeamMember.user_id == user.id, TeamMember.status == "pending").limit(1))
        raise GoogleAuthError("pending" if pending else "no_access", "no active membership")
    user.last_login_at = utcnow()
    membership.last_active_label = "Active now"
    token, session = svc._new_session(db, settings, user, membership.workspace_id, user_agent=user_agent, ip=ip)
    return GoogleResult(outcome="signed_in", user=user, member=membership, token=token, session=session, linked=linked,
                        bootstrapped=bootstrapped)


def _can_bootstrap(db: Session, settings: Settings, email: str) -> bool:
    """True only while the database has no workspace at all and the email is listed in BOOTSTRAP_OWNER_EMAILS."""
    if email not in settings.bootstrap_owner_emails:
        return False
    return db.scalar(select(Workspace.id).limit(1)) is None


def _bootstrap_owner(db: Session, settings: Settings, claims: dict[str, Any], *, email: str, sub: str) -> User:
    """First run: create the (real, empty) workspace and its Owner, signed in with Google only (no password yet)."""
    name = " ".join(str(claims.get("name") or "").split())[:160] or name_from_email(email)
    workspace = svc.create_workspace(db, workspace_id=settings.bootstrap_workspace_id, name=settings.bootstrap_workspace_name,
                                     created_by="Google first-run setup")
    user = User(id=f"usr_{secrets.token_hex(8)}", email=email, name=name, password_hash=None, google_sub=sub)
    db.add(user)
    db.flush()
    db.add(TeamMember(id=f"mem_{secrets.token_hex(6)}", workspace_id=workspace.id, user_id=user.id, name=name, email=email,
                      role="Workspace owner", access="Owner", status="active", last_active_label="Active now", position=0))
    db.flush()
    return user


def _request_access(db: Session, settings: Settings, claims: dict[str, Any], *, email: str, sub: str) -> GoogleResult:
    if not settings.signup_enabled:
        raise GoogleAuthError("signup_disabled", "self sign-up disabled")
    workspace = svc.signup_workspace(db, settings)
    if workspace is None:
        raise GoogleAuthError("signup_disabled", "no sign-up workspace configured")
    name = " ".join(str(claims.get("name") or "").split())[:160] or name_from_email(email)
    member = svc.request_access(db, workspace, email=email, name=name, password_hash=None, google_sub=sub)
    return GoogleResult(outcome="pending", new_request=member)
