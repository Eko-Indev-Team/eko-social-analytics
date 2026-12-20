"""Server-managed OAuth (Meta Unified login, or the legacy Business Login for Instagram), connection lifecycle
and Meta callbacks.

Flow:

1. ``begin_connect`` (authenticated, ``accounts:manage``, CSRF-protected POST) creates a random single-use
   ``state`` — only its SHA-256 digest is stored, bound to the user, session and workspace, valid for
   ``INSTAGRAM_OAUTH_STATE_TTL_SECONDS`` — and returns the official authorization URL.
2. ``complete_callback`` (GET from Instagram's redirect) atomically consumes the state, requires the *same*
   signed-in session that started the flow, handles cancellation/errors, exchanges the code server-side and
   stores the connection(s) in the state's workspace (never a workspace taken from the callback URL).

   * Unified login: code -> system-user token; ``debug_token`` gives scopes/expiry; ``/me/assigned_instagram_accounts``
     lists the accounts the client selected (one connection each, sharing the token).
   * Instagram login: code -> short-lived -> long-lived token; ``/me`` identifies the professional account.

Meta's documentation for this flow defines ``state`` but no PKCE parameters, so PKCE is not used.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError, ConflictError, NotFoundError
from app.core.tenancy import CROSS_WORKSPACE_OPTION, bind_workspace
from app.models import (
    InstagramAccountInsight, InstagramComment, InstagramConnection, InstagramDataDeletionRequest, InstagramMedia, InstagramOAuthState,
    InstagramToken, MetaWebhookEvent, TeamMember,
)
from app.models.enums import IgConnectionStatus
from app.services.audit import record_activity
from app.services.auth import AuthContext, AuthError, authenticate
from app.services.common import utcnow
from app.services.permissions import has_permission

from .crypto import TokenCipher
from .provider import INSTAGRAM_LOGIN_PROFILE_FIELDS, InstagramClient, ProviderError

STATE_PREFIX = "igs_"
PROFILE_FIELDS = INSTAGRAM_LOGIN_PROFILE_FIELDS
PROFESSIONAL_TYPES = {"BUSINESS", "MEDIA_CREATOR", "CREATOR"}


class IntegrationDisabledError(ApiError):
    status_code = 503
    code = "integration_disabled"

    def __init__(self, missing: list[str]) -> None:
        super().__init__("The Instagram integration is not configured on this server.", details={"missing": missing})


def ensure_enabled(settings: Settings) -> None:
    if not settings.instagram_enabled:
        raise IntegrationDisabledError(settings.instagram_missing_config)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ------------------------------------------------------------------------------------ connect
def begin_connect(db: Session, settings: Settings, client: InstagramClient, ctx: AuthContext) -> str:
    ensure_enabled(settings)
    now = utcnow()
    # Housekeeping: expired or used states of this workspace are no longer needed.
    db.execute(delete(InstagramOAuthState).where(
        InstagramOAuthState.id.startswith(STATE_PREFIX, autoescape=True),
        (InstagramOAuthState.expires_at < now) | (InstagramOAuthState.consumed_at.is_not(None))))
    state = secrets.token_urlsafe(32)
    db.add(InstagramOAuthState(
        id=f"{STATE_PREFIX}{secrets.token_hex(8)}", state_hash=_digest(state), workspace_id=ctx.workspace_id, user_id=ctx.user_id,
        member_id=ctx.member_id, session_id=ctx.session_id, created_at=now,
        expires_at=now + timedelta(seconds=settings.instagram_oauth_state_ttl_seconds),
    ))
    return client.authorize_url(state)


@dataclass
class CallbackResult:
    outcome: str  # "connected" or an error reason code (see CALLBACK_REASONS)
    connection_id: str | None = None


# Reason codes the frontend knows how to explain. Nothing else is ever placed in the redirect URL.
CALLBACK_REASONS = {
    "connected", "access_denied", "authorization_failed", "invalid_state", "state_expired", "state_used",
    "session_mismatch", "forbidden", "invalid_callback", "exchange_failed", "permission_missing",
    "not_professional", "account_mismatch", "rate_limited", "provider_unavailable", "integration_disabled", "no_instagram_account", "superseded",
}


def complete_callback(db: Session, settings: Settings, client_factory, cipher_factory, *, state: str | None, code: str | None,
                      error: str | None, session_token: str | None) -> CallbackResult:
    if not settings.instagram_enabled:
        return CallbackResult("integration_disabled")
    if not state or len(state) > 200:
        return CallbackResult("invalid_state")

    # 1. Consume the state atomically — a replayed or concurrent duplicate callback finds nothing to consume.
    now = utcnow()
    row = db.execute(
        update(InstagramOAuthState)
        .where(InstagramOAuthState.state_hash == _digest(state), InstagramOAuthState.consumed_at.is_(None),
               InstagramOAuthState.id.startswith(STATE_PREFIX, autoescape=True))
        .values(consumed_at=now)
        .returning(InstagramOAuthState.workspace_id, InstagramOAuthState.user_id, InstagramOAuthState.member_id,
                   InstagramOAuthState.session_id, InstagramOAuthState.expires_at, InstagramOAuthState.created_at)
        .execution_options(synchronize_session=False)
    ).first()
    db.commit()
    if row is None:
        used = db.scalar(select(InstagramOAuthState.id).where(
            InstagramOAuthState.state_hash == _digest(state),
            InstagramOAuthState.id.startswith(STATE_PREFIX, autoescape=True),
        ))
        return CallbackResult("state_used" if used else "invalid_state")
    workspace_id, user_id, member_id, session_id, expires_at, attempt_at = row
    if expires_at <= now:
        return CallbackResult("state_expired")

    # 2. The callback must arrive in the same signed-in session that started the flow (GET: no CSRF header;
    #    the single-use state is the CSRF protection, the session check defeats login/session swapping).
    try:
        ctx = authenticate(db, settings, token=session_token, method="GET", origin=None, csrf_header=None)
    except AuthError:
        return CallbackResult("session_mismatch")
    if ctx.session_id != session_id or ctx.user_id != user_id or ctx.workspace_id != workspace_id or ctx.member_id != member_id:
        return CallbackResult("session_mismatch")
    if not has_permission(ctx.role, "accounts:manage"):  # role may have changed since the flow started
        return CallbackResult("forbidden")

    # 3. Cancellation / provider-side errors.
    if error:
        return CallbackResult("access_denied" if error == "access_denied" else "authorization_failed")
    code = (code or "").removesuffix("#_").strip()
    if not code or len(code) > 2048:
        return CallbackResult("invalid_callback")

    # 4. Server-side exchange and account identification.
    client: InstagramClient = client_factory()
    try:
        if client.unified:
            return _complete_unified(db, client, cipher_factory, workspace_id=workspace_id, member_id=member_id, now=now, code=code,
                                     config_id=settings.instagram_config_id, attempt_at=attempt_at, facebook_app_id=settings.facebook_app_id)
        short = client.exchange_code(code)
        if "instagram_business_basic" not in short.permissions:
            return CallbackResult("permission_missing")
        long = client.exchange_long_lived(short.access_token)
        profile = client.me(long.access_token, PROFILE_FIELDS)
    except ProviderError as exc:
        return _provider_failure(exc)
    finally:
        client.close()

    ig_user_id = str(profile.get("user_id") or "")
    scoped_id = str(profile.get("id") or "") or short.user_id
    if not ig_user_id or not profile.get("username"):
        return CallbackResult("exchange_failed")
    if short.user_id and scoped_id and short.user_id != scoped_id and short.user_id != ig_user_id:
        return CallbackResult("account_mismatch")  # token and profile disagree about who authorized
    account_type = str(profile.get("account_type") or "").upper() or None
    if account_type and account_type not in PROFESSIONAL_TYPES:
        return CallbackResult("not_professional")

    # 5. Store in the state's workspace.
    bind_workspace(db, workspace_id)
    expires = now + timedelta(seconds=long.expires_in) if long.expires_in else None
    connection = _save_connection(db, cipher_factory(), workspace_id=workspace_id, member_id=member_id, now=now, ig_user_id=ig_user_id,
                                  profile=profile, scoped_id=scoped_id or None, scopes=short.permissions, token=long.access_token,
                                  expires=expires, via="Instagram Login", provenance=Provenance("instagram_login"), attempt_at=attempt_at)
    if connection is None:
        db.rollback()
        return CallbackResult("superseded")  # a newer authorization of this account finished first: nothing was replaced
    db.commit()
    return CallbackResult("connected", connection.id)


def _provider_failure(exc: ProviderError) -> CallbackResult:
    return CallbackResult({"rate_limited": "rate_limited", "unavailable": "provider_unavailable"}.get(exc.kind, "exchange_failed"))


def _complete_unified(db: Session, client: InstagramClient, cipher_factory, *, workspace_id: str, member_id: str, now: datetime,
                      code: str, config_id: str | None = None, attempt_at: datetime | None = None, facebook_app_id: str | None = None) -> CallbackResult:
    """Unified login: one Business Integration System User token covers every Instagram account the client picked;
    each becomes (or updates) its own connection holding an encrypted copy of that token."""
    try:
        token = client.exchange_code_unified(code)
        info = client.inspect_token(token)
        from app.services.credentials import revocation

        grant = revocation.grant_hash(facebook_app_id, info.user_id)
        revocation.lock_grant(db, grant)
        if revocation.blocks_reconnect(db, grant, attempt_at):
            db.rollback()
            return CallbackResult("superseded")
        if not info.is_valid:
            return CallbackResult("exchange_failed")
        if "instagram_basic" not in info.scopes:
            return CallbackResult("permission_missing")
        accounts = client.assigned_instagram_accounts(token)
        if not accounts:
            return CallbackResult("no_instagram_account")
        expires = datetime.fromtimestamp(info.expires_at, tz=timezone.utc) if info.expires_at else None
        if expires is not None and expires <= now:
            return CallbackResult("exchange_failed")
        profiles = [client.profile(token, str(account["id"])) for account in accounts]
    except ProviderError as exc:
        return _provider_failure(exc)
    try:
        # Documented for Business Integration System User tokens; recorded for provenance only (never used to match a
        # deletion request until Meta's signed identifier for Unified login is verified).
        client_business_id = client.business_identity(token)
    except ProviderError:
        client_business_id = None

    validated_profiles: list[tuple[str, dict]] = []
    for account, profile in zip(accounts, profiles, strict=True):
        ig_user_id = str(account["id"])
        if str(profile.get("id") or ig_user_id) != ig_user_id:
            return CallbackResult("account_mismatch")
        if not profile.get("username"):
            profile = {**profile, "username": account.get("username")}
        if not profile.get("username"):
            return CallbackResult("exchange_failed")
        validated_profiles.append((ig_user_id, profile))

    bind_workspace(db, workspace_id)
    cipher = cipher_factory()
    first: InstagramConnection | None = None
    for ig_user_id, profile in validated_profiles:
        connection = _save_connection(db, cipher, workspace_id=workspace_id, member_id=member_id, now=now, ig_user_id=ig_user_id,
                                      profile=profile, scoped_id=None, scopes=info.scopes, token=token, expires=expires,
                                      via="Meta Unified login", provenance=Provenance(
                                          "unified", config_id, client_business_id, info.user_id), attempt_at=attempt_at)
        first = first or connection
    db.commit()
    if first is None:
        return CallbackResult("superseded")  # every account was re-authorized by a newer attempt meanwhile
    return CallbackResult("connected", first.id)


@dataclass(frozen=True)
class Provenance:
    """How a connection's credential was issued (stored per connection, so each one keeps its own Graph host)."""
    auth_mode: str
    config_id: str | None = None
    client_business_id: str | None = None
    provider_user_id: str | None = None


def _save_connection(db: Session, cipher: TokenCipher, *, workspace_id: str, member_id: str, now: datetime, ig_user_id: str,
                     profile: dict, scoped_id: str | None, scopes: list[str], token: str, expires: datetime | None,
                     via: str, provenance: Provenance, attempt_at: datetime | None = None) -> InstagramConnection | None:
    """Store a new grant. Returns None (nothing changed) when a newer OAuth attempt already stored this account's
    credential: an older attempt finishing later never overwrites it (X-5)."""
    table = InstagramConnection.__table__
    shared = db.scalar(select(func.count()).select_from(table).where(
        table.c.ig_user_id == ig_user_id, table.c.workspace_id != workspace_id,
        table.c.status != IgConnectionStatus.disconnected.value,
    ).execution_options(**{CROSS_WORKSPACE_OPTION: True})) or 0
    if shared:
        raise ConflictError("This Instagram account is already connected to another workspace.")
    connection = db.scalar(select(InstagramConnection).where(InstagramConnection.ig_user_id == ig_user_id).with_for_update())
    reconnect = connection is not None
    attempt_at = attempt_at or now
    if connection is not None and connection.disconnected_at and connection.disconnected_at >= attempt_at:
        return None
    if (connection is not None and connection.status != IgConnectionStatus.disconnected
            and connection.credential_attempt_at is not None and connection.credential_attempt_at > attempt_at):
        return None
    if connection is None:
        connection = InstagramConnection(id=f"igc_{secrets.token_hex(8)}", workspace_id=workspace_id, ig_user_id=ig_user_id,
                                         connected_at=now, granted_scopes=[], status=IgConnectionStatus.connected, username="")
        db.add(connection)
    apply_profile(connection, profile, now)
    connection.app_scoped_user_id = scoped_id
    connection.granted_scopes = sorted(set(scopes))
    connection.status = IgConnectionStatus.connected
    connection.connected_by_member_id = member_id
    connection.connected_at = now
    connection.disconnected_at = None
    connection.last_error_code = connection.last_error_message = None
    connection.token_expires_at = expires
    connection.auth_mode, connection.config_id = provenance.auth_mode, provenance.config_id
    connection.client_business_id, connection.provider_user_id = provenance.client_business_id, provenance.provider_user_id
    if connection.webhook_status == "subscribed":
        # A new grant may cover different assets: the subscription must be confirmed again with the new credential.
        connection.webhook_status = "resubscribe_required"
    store_token(db, cipher, connection, token, issued_at=now, expires_at=expires)
    connection.credential_attempt_at = attempt_at
    db.flush()
    record_activity(
        db, workspace_id=workspace_id, category="data_sync", kind="Integration", kind_icon="link", kind_tone="neutral",
        kind_icon_class="text-text-secondary", title="Instagram Account Reconnected" if reconnect else "Instagram Account Connected",
        summary=f"@{connection.username} was connected through {via}.",
        narrative=f"@{connection.username} authorized NADIA with: {', '.join(connection.granted_scopes)}. The access token is stored encrypted.",
        target={"label": f"@{connection.username}", "to": "/accounts", "module": "Accounts"}, actor_id=member_id,
        payload={"type": "INSTAGRAM_CONNECTED", "connection_id": connection.id, "scopes": connection.granted_scopes},
    )
    return connection


def apply_profile(connection: InstagramConnection, profile: dict, now: datetime) -> None:
    """Copy supported /me fields; absent fields become NULL (never 0)."""
    def as_int(key: str) -> int | None:
        value = profile.get(key)
        return int(value) if isinstance(value, int | float) and value >= 0 else None

    connection.username = str(profile.get("username") or connection.username)[:64]
    connection.name = (str(profile["name"])[:200] if profile.get("name") else None)
    connection.account_type = (str(profile["account_type"]).upper()[:32] if profile.get("account_type") else None)
    connection.profile_picture_url = profile.get("profile_picture_url") or None
    connection.followers_count = as_int("followers_count")
    connection.follows_count = as_int("follows_count")
    connection.media_count = as_int("media_count")
    connection.profile_fetched_at = now


def store_token(db: Session, cipher: TokenCipher, connection: InstagramConnection, token: str, *, issued_at: datetime,
                expires_at: datetime | None, refreshed: bool = False) -> None:
    ciphertext, version = cipher.encrypt(token)
    row = db.get(InstagramToken, connection.id)
    if row is None:
        row = InstagramToken(connection_id=connection.id, workspace_id=connection.workspace_id, issued_at=issued_at)
        db.add(row)
    row.ciphertext, row.key_version = ciphertext, version
    row.expires_at = expires_at
    if refreshed:
        row.refreshed_at = issued_at
    else:
        row.issued_at, row.refreshed_at = issued_at, None
        bump_generation(connection)


def bump_generation(connection: InstagramConnection) -> None:
    """A new, revoked or deleted grant: results computed with an older credential must no longer change this connection."""
    connection.credential_generation = (connection.credential_generation or 0) + 1


# ------------------------------------------------------------------------------ disconnect
def get_connection(db: Session, connection_id: str, *, include_disconnected: bool = False, lock: bool = False) -> InstagramConnection:
    connection = db.get(InstagramConnection, connection_id, with_for_update=lock, populate_existing=lock)
    if connection is None or (connection.status == IgConnectionStatus.disconnected and not include_disconnected):
        raise NotFoundError("Instagram account", connection_id)
    return connection


def purge_provider_data(db: Session, connection: InstagramConnection) -> None:
    """Delete the token and every record ingested for this connection (media cascades to insights and comments).
    The connection row stays as a tombstone (username + timestamps) and sync audits remain."""
    db.execute(delete(InstagramToken).where(InstagramToken.connection_id == connection.id))
    db.execute(delete(InstagramAccountInsight).where(InstagramAccountInsight.connection_id == connection.id))
    db.execute(delete(InstagramMedia).where(InstagramMedia.connection_id == connection.id))
    connection.token_expires_at = None
    connection.profile_picture_url = None
    connection.followers_count = connection.follows_count = connection.media_count = None


def disconnect(db: Session, ctx: AuthContext, connection_id: str) -> InstagramConnection:
    connection = get_connection(db, connection_id)
    cancel_active_jobs(db, connection)
    purge_provider_data(db, connection)
    bump_generation(connection)
    connection.status = IgConnectionStatus.disconnected
    connection.disconnected_at = utcnow()
    connection.last_error_code = connection.last_error_message = None
    if connection.webhook_status in ("subscribed", "resubscribe_required"):
        connection.webhook_status = "unsubscribed"
    member = db.get(TeamMember, ctx.member_id)
    record_activity(
        db, workspace_id=ctx.workspace_id, category="data_sync", kind="Integration", kind_icon="link_off", kind_tone="neutral",
        kind_icon_class="text-text-secondary", title="Instagram Account Disconnected",
        summary=f"@{connection.username} was disconnected{f' by {member.name}' if member else ''}.",
        narrative="The encrypted access token and all media, insights and comments fetched for this account were deleted. "
                  "NADIA can no longer call Instagram for it. Revoke the app in Instagram settings to remove Meta's grant too.",
        target={"label": f"@{connection.username}", "to": "/accounts", "module": "Accounts"}, actor_id=ctx.member_id,
        payload={"type": "INSTAGRAM_DISCONNECTED", "connection_id": connection.id},
    )
    return connection


def cancel_active_jobs(db: Session, connection: InstagramConnection) -> None:
    """Queued/retrying jobs are cancelled now; a running job stops at its next checkpoint (it re-checks the
    connection and finds it disconnected) and never writes data after the purge."""
    from app.models import InstagramSyncRun

    now = utcnow()
    db.execute(update(InstagramSyncRun).where(InstagramSyncRun.connection_id == connection.id,
                                              InstagramSyncRun.status.in_(("queued", "retrying")))
               .values(status="cancelled", finished_at=now, error_category="connection_disconnected",
                       error_message="The account was disconnected.", next_retry_at=None)
               .execution_options(synchronize_session=False))
    db.execute(update(InstagramSyncRun).where(InstagramSyncRun.connection_id == connection.id, InstagramSyncRun.status == "running")
               .values(cancel_requested=True).execution_options(synchronize_session=False))


def shared_with_another_workspace(db: Session, connection: InstagramConnection) -> bool:
    """Whether another workspace still has this Instagram account connected.

    Meta's webhook subscription belongs to the account, not to a workspace: unsubscribing it would also stop delivery for
    that other workspace. Reads ids and status only, across workspaces: the one deliberate opt-out of the tenant filter
    (CROSS_WORKSPACE_OPTION)."""
    from app.core.tenancy import CROSS_WORKSPACE_OPTION

    table = InstagramConnection.__table__
    return bool(db.execute(select(func.count()).select_from(table).where(
        table.c.ig_user_id == connection.ig_user_id, table.c.workspace_id != connection.workspace_id,
        table.c.status != IgConnectionStatus.disconnected.value), execution_options={CROSS_WORKSPACE_OPTION: True}).scalar())


def client_for(client, connection: InstagramConnection):
    """Point a provider client at the Graph host of the flow this connection was authorized with."""
    use_flow = getattr(client, "use_flow", None)
    if callable(use_flow):
        use_flow(connection.auth_mode)
    return client


def still_current(db: Session, connection: InstagramConnection, generation: int) -> bool:
    """Lock the connection and report whether the grant a worker started with is still the stored, active one.

    A worker must call this before it changes the connection's status: a sync that finishes after a disconnect,
    deauthorization or reconnect must not mark the newer state connected, failed or needing reauthorization."""
    db.refresh(connection, ["status", "credential_generation"], with_for_update=True)
    return connection.credential_generation == generation and connection.status != IgConnectionStatus.disconnected


def mark_needs_reauth(connection: InstagramConnection, code: str, message: str) -> None:
    connection.status = IgConnectionStatus.needs_reauth
    connection.last_error_code, connection.last_error_message = code, message


# --------------------------------------------------------------------- Meta signed callbacks
class SignedRequestError(ApiError):
    status_code = 400
    code = "invalid_signed_request"

    def __init__(self) -> None:
        super().__init__("The signed_request could not be verified.")


def parse_signed_request(signed_request: str | None, app_secret: str) -> dict:
    """Verify Meta's ``signed_request`` (``<b64url HMAC-SHA256 sig>.<b64url JSON payload>``)."""
    if not signed_request or "." not in signed_request or len(signed_request) > 8192:
        raise SignedRequestError()
    encoded_sig, payload = signed_request.split(".", 1)

    def b64(data: str) -> bytes:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))

    try:
        signature, data = b64(encoded_sig), json.loads(b64(payload))
    except (ValueError, json.JSONDecodeError):
        raise SignedRequestError() from None
    expected = hmac.new(app_secret.encode(), payload.encode(), hashlib.sha256).digest()
    if not isinstance(data, dict) or str(data.get("algorithm", "")).upper() != "HMAC-SHA256" or not hmac.compare_digest(signature, expected):
        raise SignedRequestError()
    if not data.get("user_id"):
        raise SignedRequestError()
    return data


def _connections_for_provider_user(db: Session, provider_user_id: str, *, not_after=None) -> list[InstagramConnection]:
    """Every connection whose credential belongs to the signed user, across workspaces (Meta names no workspace).

    Instagram Login: the app-scoped user ID or the professional account ID. Unified login: the token's user as reported by
    debug_token (``provider_user_id``). The client portfolio (``client_business_id``) is deliberately not matched: Meta has
    not documented that a signed callback carries it, and matching a portfolio would erase other people's connections."""
    from app.services.privacy.deletion import connected_not_after

    return list(db.scalars(select(InstagramConnection).where(
        (InstagramConnection.app_scoped_user_id == provider_user_id) | (InstagramConnection.ig_user_id == provider_user_id)
        | (InstagramConnection.provider_user_id == provider_user_id),
        connected_not_after(not_after)(InstagramConnection.connected_at)).with_for_update()))


def handle_deauthorize(db: Session, settings: Settings, signed_request: str | None) -> int:
    """The user removed the app in Instagram: delete tokens; data is kept until they reconnect or disconnect."""
    data = parse_signed_request(signed_request, settings.instagram_app_secret.get_secret_value())  # type: ignore[union-attr]
    from app.services.credentials import revocation

    affected = 0
    for connection in _connections_for_provider_user(db, str(data["user_id"])):
        revocation.deauthorized(db, settings, str(data["user_id"]), "instagram", connection)
        cancel_active_jobs(db, connection)
        db.execute(delete(InstagramToken).where(InstagramToken.connection_id == connection.id))
        bump_generation(connection)
        if connection.webhook_status in ("subscribed", "resubscribe_required"):
            connection.webhook_status = "resubscribe_required"  # Meta stops delivery when the app is removed
        if connection.status != IgConnectionStatus.disconnected:
            mark_needs_reauth(connection, "app_removed", "NADIA was removed from this Instagram account's apps. Reconnect to resume.")
            connection.token_expires_at = None
        affected += 1
    return affected


def handle_data_deletion(db: Session, settings: Settings, signed_request: str | None) -> InstagramDataDeletionRequest:
    """Meta data-deletion callback: remove the token, identifiers, profile and webhook payloads of the Instagram user, and
    the content ingested through that grant unless a legal hold keeps it; return a receipt (pending when nothing matched)."""
    from app.services.credentials import revocation
    from app.services.privacy import deletion

    data = parse_signed_request(signed_request, settings.instagram_app_secret.get_secret_value())  # type: ignore[union-attr]
    provider_user_id = str(data["user_id"])
    request_hash = deletion.request_digest(signed_request or "")
    revocation.lock_grant(db, deletion.digest(f"instagram_user:{settings.instagram_app_id}:{provider_user_id}"))
    replay = deletion.replayed(db, request_hash)
    if replay is not None:
        return replay  # the same signed request again: nothing new is deleted
    connections = _connections_for_provider_user(db, provider_user_id, not_after=_issued_limit(data))
    if not connections:
        earlier = deletion.previous(db, "instagram", _digest(provider_user_id))
        if earlier is not None:
            return earlier  # a retried request after its original records were removed (or one still unmatched)
        return deletion.new_receipt(db, "instagram", _digest(provider_user_id), request_hash)
    receipt = deletion.new_receipt(db, "instagram", _digest(provider_user_id), request_hash)
    return apply_deletion(db, receipt, connections)


def _issued_limit(data: dict):
    """See app.services.facebook.signed._issued_limit: a grant given after the request is never removed by it."""
    from app.services.facebook.signed import _issued_limit as limit

    return limit(data)


def apply_deletion(db: Session, receipt: InstagramDataDeletionRequest, connections: list[InstagramConnection]) -> InstagramDataDeletionRequest:
    """Apply one deletion to matched connections (the callback, or ``privacy.reapply`` for a pending receipt)."""
    from app.services.privacy import deletion, policies
    from app.services.privacy.classes import CONFIGURABLE_NAMES

    outcome = deletion.Outcome()
    for workspace_id in sorted({c.workspace_id for c in connections}):
        for name in CONFIGURABLE_NAMES:  # same order as purges and hold placement
            policies.take_class_lock(db, workspace_id, name, wait=True)
    account_ids: set[str] = set()
    for connection in connections:
        ws = connection.workspace_id
        account_ids.add(connection.ig_user_id)
        if connection.app_scoped_user_id:
            account_ids.add(connection.app_scoped_user_id)
        cancel_active_jobs(db, connection)
        tokens = db.execute(delete(InstagramToken).where(InstagramToken.connection_id == connection.id)).rowcount or 0
        outcome.add(ws, "provider_credentials", deleted=max(tokens, 1))
        # Media deletion cascades to comments, so a hold on either keeps both (Instagram grant content is otherwise always
        # removed: the existing behaviour, R1.2-7 §7).
        content_out, content_reason = deletion.configurable_decision(db, ws, "platform_content", mandatory_for_provider=True)
        comments_out, comments_reason = deletion.configurable_decision(db, ws, "audience_content", mandatory_for_provider=True)
        media = (InstagramMedia.workspace_id == ws, InstagramMedia.connection_id == connection.id)
        comments = (InstagramComment.workspace_id == ws, InstagramComment.connection_id == connection.id)
        insights = (InstagramAccountInsight.workspace_id == ws, InstagramAccountInsight.connection_id == connection.id)
        if content_out and comments_out:
            outcome.add(ws, "audience_content", deleted=db.scalar(select(func.count()).select_from(InstagramComment).where(*comments)) or 0)
            outcome.add(ws, "platform_content", deleted=db.execute(delete(InstagramAccountInsight).where(*insights)).rowcount or 0)
            outcome.add(ws, "platform_content", deleted=db.execute(delete(InstagramMedia).where(*media)).rowcount or 0)
        else:
            reason = content_reason or comments_reason
            outcome.add(ws, "audience_content", retained=db.scalar(select(func.count()).select_from(InstagramComment).where(*comments)) or 0, reason=reason)
            outcome.add(ws, "platform_content", retained=(db.scalar(select(func.count()).select_from(InstagramMedia).where(*media)) or 0)
                        + (db.scalar(select(func.count()).select_from(InstagramAccountInsight).where(*insights)) or 0), reason=reason)
        bump_generation(connection)
        connection.status = IgConnectionStatus.disconnected
        connection.disconnected_at = utcnow()
        connection.token_expires_at = None
        connection.username = "deleted"
        connection.name = connection.account_type = connection.profile_picture_url = None
        connection.followers_count = connection.follows_count = connection.media_count = None
        outcome.add(ws, "provider_profile", deleted=1)
        connection.app_scoped_user_id = None
        connection.provider_user_id = connection.client_business_id = connection.config_id = None
        connection.webhook_status, connection.webhook_fields = None, None
        connection.ig_user_id = f"deleted-{connection.id}"  # drop the provider identifier, keep uniqueness
        outcome.add(ws, "provider_identity_links", deleted=1)
    db.flush()
    # Payloads tied to the account (Meta names no workspace; the account ids are the person's). Counted on the first workspace.
    removed = db.execute(delete(MetaWebhookEvent).where(MetaWebhookEvent.source == "instagram", MetaWebhookEvent.object == "instagram",
                                                        MetaWebhookEvent.account_id.in_(account_ids))).rowcount or 0
    outcome.add(sorted({c.workspace_id for c in connections})[0], "provider_webhook_payloads", deleted=removed)
    return deletion.finish(receipt, outcome, len(connections))
