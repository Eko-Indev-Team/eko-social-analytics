"""Facebook Login for Business: connect, callback and disconnect for Facebook Pages.

Flow (mirrors the Instagram connect in ``app.services.instagram.connections``):

1. ``begin_connect`` (signed-in Admin+, ``accounts:manage``) creates a random single-use ``state``. Only its SHA-256 digest is
   stored, bound to the user, session and workspace (``instagram_oauth_states`` rows with an ``fbs_`` id, so the Instagram
   and Facebook flows can never consume each other's states). Returns the Facebook dialog URL.
2. ``complete_callback`` (GET from Facebook's redirect) consumes the state atomically, requires the same signed-in session,
   exchanges code → short-lived user token → long-lived user token, checks the granted permissions, reads ``/me/accounts``
   and stores each Page's long-lived Page token, Fernet-encrypted. The user token is only held in memory during the exchange.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, object_session

from app.core.config import FACEBOOK_OPTIONAL_SCOPES, FACEBOOK_REQUIRED_SCOPES, Settings
from app.core.errors import ApiError, ConflictError, NotFoundError
from app.core.tenancy import CROSS_WORKSPACE_OPTION, bind_workspace
from app.models import FacebookPage, FacebookPageDaily, FacebookPost, InstagramOAuthState, TeamMember
from app.services.audit import record_activity
from app.services.auth import AuthContext, AuthError, authenticate
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher, TokenDecryptError
from app.services.permissions import has_permission

from . import business
from .provider import FacebookClient, FacebookError

STATE_PREFIX = "fbs_"
SYSTEM_STATE_PREFIX = "fbs_sys_"
STATE_TTL_SECONDS = 600
ACTIVE_STATUSES = ("connected", "action_required")

# Reason codes the frontend can explain; nothing else is ever placed in the redirect URL.
CALLBACK_REASONS = {
    "connected", "access_denied", "authorization_failed", "invalid_state", "state_expired", "state_used", "session_mismatch",
    "forbidden", "invalid_callback", "exchange_failed", "permission_missing", "no_pages", "rate_limited", "provider_unavailable",
    "integration_disabled", "superseded", "grant_revocation_unresolved", "grant_revoked", "connection_busy",
}
# How long the OAuth callback waits for a running Ads sync to step aside (kept under the usual 60 s proxy read timeout).
CALLBACK_LOCK_WAIT = "30000ms"


class FacebookDisabledError(ApiError):
    status_code = 503
    code = "integration_disabled"

    def __init__(self, missing: list[str]) -> None:
        super().__init__("The Facebook Page integration is not configured on this server.", details={"missing": missing})


class PageNotUsableError(ConflictError):
    code = "facebook_page_not_connected"


def ensure_configured(settings: Settings) -> None:
    if not settings.facebook_configured:
        raise FacebookDisabledError(settings.facebook_missing_config)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def missing_scopes(settings: Settings, granted: list[str] | None) -> list[str]:
    """Configured permissions the Page was not granted (empty with a Login for Business config: Meta decides there).
    Optional permissions (``pages_messaging``) are never reported: a Page works without them."""
    wanted = FACEBOOK_REQUIRED_SCOPES if settings.facebook_config_id else tuple(settings.facebook_oauth_scopes)
    have = set(granted or [])
    return [scope for scope in dict.fromkeys(wanted) if scope not in have and scope not in FACEBOOK_OPTIONAL_SCOPES]


# ------------------------------------------------------------------------------------ connect
def begin_connect(db: Session, settings: Settings, client: FacebookClient, ctx: AuthContext) -> str:
    ensure_configured(settings)
    now = utcnow()
    db.execute(delete(InstagramOAuthState).where(
        InstagramOAuthState.id.startswith(STATE_PREFIX, autoescape=True),
        (InstagramOAuthState.expires_at < now) | (InstagramOAuthState.consumed_at.is_not(None))))
    state = secrets.token_urlsafe(32)
    prefix = SYSTEM_STATE_PREFIX if settings.facebook_auth_token_type == "system_user" else STATE_PREFIX
    db.add(InstagramOAuthState(
        id=f"{prefix}{secrets.token_hex(8)}", state_hash=_digest(state), workspace_id=ctx.workspace_id, user_id=ctx.user_id,
        member_id=ctx.member_id, session_id=ctx.session_id, created_at=now, expires_at=now + timedelta(seconds=STATE_TTL_SECONDS),
    ))
    return client.authorize_url(state)


@dataclass
class CallbackResult:
    outcome: str
    page_ids: list[str] = field(default_factory=list)


def complete_callback(db: Session, settings: Settings, client_factory, cipher_factory, *, state: str | None, code: str | None,
                      error: str | None, session_token: str | None) -> CallbackResult:
    if not settings.facebook_configured:
        return CallbackResult("integration_disabled")
    if not state or len(state) > 200:
        return CallbackResult("invalid_state")

    # Bind the authentication strategy to the issued state, including across a configuration change.
    system_state = InstagramOAuthState.id.startswith(SYSTEM_STATE_PREFIX, autoescape=True)
    strategy_state = system_state if settings.facebook_auth_token_type == "system_user" else ~system_state
    now = utcnow()
    row = db.execute(
        update(InstagramOAuthState)
        .where(InstagramOAuthState.state_hash == _digest(state), InstagramOAuthState.consumed_at.is_(None),
               InstagramOAuthState.id.startswith(STATE_PREFIX, autoescape=True), strategy_state)
        .values(consumed_at=now)
        .returning(InstagramOAuthState.workspace_id, InstagramOAuthState.user_id, InstagramOAuthState.member_id,
                   InstagramOAuthState.session_id, InstagramOAuthState.expires_at, InstagramOAuthState.created_at)
        .execution_options(synchronize_session=False)
    ).first()
    db.commit()
    if row is None:
        used = db.scalar(select(InstagramOAuthState.id).where(InstagramOAuthState.state_hash == _digest(state),
                                                               InstagramOAuthState.id.startswith(STATE_PREFIX, autoescape=True),
                                                               strategy_state))
        return CallbackResult("state_used" if used else "invalid_state")
    workspace_id, user_id, member_id, session_id, expires_at, attempt_at = row
    if expires_at <= now:
        return CallbackResult("state_expired")

    # 2. Same signed-in session that started the flow; role re-checked (it may have changed meanwhile).
    try:
        ctx = authenticate(db, settings, token=session_token, method="GET", origin=None, csrf_header=None)
    except AuthError:
        return CallbackResult("session_mismatch")
    if ctx.session_id != session_id or ctx.user_id != user_id or ctx.workspace_id != workspace_id or ctx.member_id != member_id:
        return CallbackResult("session_mismatch")
    if not has_permission(ctx.role, "accounts:manage"):
        return CallbackResult("forbidden")

    # 3. Cancellation / provider-side errors.
    if error:
        return CallbackResult("access_denied" if error == "access_denied" else "authorization_failed")
    code = (code or "").removesuffix("#_").strip()
    if not code or len(code) > 2048:
        return CallbackResult("invalid_callback")

    # 4. Server-side exchange. The user token never leaves this function.
    client: FacebookClient = client_factory()
    try:
        token = client.exchange_code(code)
        if settings.facebook_auth_token_type == "system_user":
            if not settings.facebook_config_id:
                return CallbackResult("integration_disabled")
            bind_workspace(db, workspace_id)
            # A running Ads sync holds the business connection row for its whole run. Wait for it instead of failing:
            # the sync sees this waiting reconnect and stops early (ads.sync.YieldWatch). Transaction-local.
            db.execute(select(func.set_config("lock_timeout", CALLBACK_LOCK_WAIT, True)))
            try:
                onboarded = business.onboard(db, settings, client, cipher_factory(), ctx, token, attempt_at=attempt_at)
            except OperationalError as exc:
                if getattr(getattr(exc, "orig", None), "sqlstate", None) != "55P03":  # lock_not_available
                    raise
                db.rollback()
                return CallbackResult("connection_busy")  # nothing was stored; connecting again works
            if not onboarded:
                db.rollback()
                return CallbackResult("superseded")  # a newer authorization of this workspace finished first
            db.commit()
            return CallbackResult("connected")
        user_token = client.exchange_long_lived(token)
        granted = client.granted_permissions(user_token)
        if any(scope not in granted for scope in FACEBOOK_REQUIRED_SCOPES):
            return CallbackResult("permission_missing")
        pages = client.pages(user_token)
        try:
            provider_user_id = client.user_id(user_token)
        except FacebookError:
            provider_user_id = None  # recorded only to honour signed deauthorization/deletion requests
    except business.BusinessAccessError:
        db.rollback()
        return CallbackResult("permission_missing")
    except FacebookError as exc:
        return CallbackResult({"rate_limited": "rate_limited", "unavailable": "provider_unavailable"}.get(exc.kind, "exchange_failed"))
    finally:
        client.close()
    del user_token

    usable = [p for p in pages if isinstance(p.get("access_token"), str) and p["access_token"] and p.get("id") and p.get("name")]
    if not usable:
        return CallbackResult("no_pages")

    # 5. Store in the state's workspace.
    bind_workspace(db, workspace_id)
    # P1-19: serialize with disconnects and removals of the same grant (always the first lock taken), and never store a
    # token that a removal at Meta may already have invalidated or may still invalidate.
    from app.services.credentials import revocation

    if not provider_user_id and settings.meta_grant_revocation_enabled:
        db.rollback()
        return CallbackResult("grant_revocation_unresolved")
    ghash = revocation.grant_hash(settings.facebook_app_id, provider_user_id)
    revocation.lock_grant(db, ghash)
    blocked = revocation.blocks_reconnect(db, ghash, attempt_at)
    if blocked:
        db.rollback()
        return CallbackResult(blocked)
    cipher = cipher_factory()
    saved = [save_page(db, settings, cipher, workspace_id=workspace_id, member_id=member_id, now=now, data=p, scopes=granted,
                       provider_user_id=provider_user_id, attempt_at=attempt_at) for p in usable]
    ids = [page.id for page, stored in saved if stored]
    db.commit()
    if not ids:
        return CallbackResult("superseded")  # a newer authorization of these Pages finished first: nothing was replaced
    return CallbackResult("connected", ids)


def apply_page_profile(page: FacebookPage, data: dict) -> None:
    """Copy the Page fields Meta returned; absent counts become NULL (never 0)."""
    def as_int(key: str) -> int | None:
        value = data.get(key)
        return int(value) if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0 else None

    if data.get("name"):
        page.name = str(data["name"])[:200]
    page.category = str(data["category"])[:200] if data.get("category") else None
    picture = data.get("picture")
    url = picture.get("data", {}).get("url") if isinstance(picture, dict) and isinstance(picture.get("data"), dict) else None
    page.picture_url = url if isinstance(url, str) and url.startswith("https://") else None
    page.followers_count = as_int("followers_count")
    page.fan_count = as_int("fan_count")


def save_page(db: Session, settings: Settings, cipher: TokenCipher, *, workspace_id: str, member_id: str, now: datetime, data: dict,
              scopes: list[str], provider_user_id: str | None = None, attempt_at: datetime | None = None) -> tuple[FacebookPage, bool]:
    """Store a Page token. Returns (page, stored): ``stored`` is False when a newer OAuth attempt already replaced this
    Page's token (an older attempt finishing later never overwrites it)."""
    page_id = str(data["id"])
    table = FacebookPage.__table__
    shared = db.scalar(select(func.count()).select_from(table).where(
        table.c.page_id == page_id, table.c.workspace_id != workspace_id, table.c.status != "disconnected",
    ).execution_options(**{CROSS_WORKSPACE_OPTION: True})) or 0
    if shared:
        raise ConflictError("This Facebook Page is already connected to another workspace.")
    page = db.scalar(select(FacebookPage).where(FacebookPage.page_id == page_id).with_for_update())
    reconnect = page is not None
    attempt_at = attempt_at or now
    if page is not None and page.disconnected_at and page.disconnected_at >= attempt_at:
        return page, False
    if page is not None and page.status != "disconnected" and page.credential_attempt_at is not None and page.credential_attempt_at > attempt_at:
        return page, False
    if page is None:
        page = FacebookPage(id=f"fbpg_{secrets.token_hex(8)}", workspace_id=workspace_id, page_id=page_id, name="", status="connected",
                            connected_at=now, granted_scopes=[])
        db.add(page)
    apply_page_profile(page, data)
    page.granted_scopes = sorted(set(scopes))
    page.status = "action_required" if missing_scopes(settings, page.granted_scopes) else "connected"
    page.connected_by_member_id = member_id
    page.connected_at = now
    page.disconnected_at = None
    page.last_error_code = page.last_error = None
    if page.status == "action_required":
        page.last_error_code = "permission_missing"
        page.last_error = "Some Page permissions were not granted: " + ", ".join(missing_scopes(settings, page.granted_scopes)) + "."
    page.token_ciphertext, page.token_key_version = cipher.encrypt(str(data["access_token"]))
    page.credential_attempt_at = attempt_at
    bump_generation(page)  # a new credential: jobs and checks started with the old one may no longer change this Page
    # Business Integration connections keep their identity on facebook_business_connections instead.
    page.provider_user_id = provider_user_id
    if page.webhook_status == "subscribed":
        page.webhook_status = "resubscribe_required"  # a new token/grant: confirm the subscription again
    db.flush()
    from . import jobs

    jobs.retire_stale(db, [page.id])  # queued syncs of the previous credential end without running
    record_activity(
        db, workspace_id=workspace_id, category="data_sync", kind="Integration", kind_icon="link", kind_tone="neutral",
        kind_icon_class="text-text-secondary", title="Facebook Page Reconnected" if reconnect else "Facebook Page Connected",
        summary=f"The Facebook Page {page.name} was connected through Facebook Login for Business.",
        narrative=f"{page.name} authorized NADIA with: {', '.join(page.granted_scopes) or 'no permissions'}. The Page token is stored encrypted.",
        target={"label": page.name, "to": "/facebook", "module": "Facebook"}, actor_id=member_id,
        payload={"type": "FACEBOOK_PAGE_CONNECTED", "page_id": page.id, "scopes": page.granted_scopes},
    )
    return page, True


# ------------------------------------------------------------------------------ page access
def get_page(db: Session, page_id: str, *, include_disconnected: bool = False, lock: bool = False) -> FacebookPage:
    page = db.get(FacebookPage, page_id, with_for_update=lock, populate_existing=lock)
    if page is None or (page.status == "disconnected" and not include_disconnected):
        raise NotFoundError("Facebook Page", page_id)
    return page


def usable_page(db: Session, page_id: str) -> FacebookPage:
    page = get_page(db, page_id)
    if page.status not in ACTIVE_STATUSES:
        raise PageNotUsableError("This Facebook Page needs to be reconnected before NADIA can act on it.",
                                 details={"status": page.status})
    return page


def page_token(cipher: TokenCipher, page: FacebookPage) -> str:
    db = object_session(page)
    row = business.connection(db, page.workspace_id) if db is not None else None
    if row is not None:
        from app.models.facebook_business import FacebookBusinessAsset

        selected = db.get(FacebookBusinessAsset, (page.workspace_id, business.PAGE, page.page_id))
        if selected is None:
            raise TokenDecryptError("This Facebook Page is no longer selected in the business connection.")
        if business.status(row) != "connected":
            raise TokenDecryptError("The Facebook business connection needs reauthorization.")
    if not page.token_ciphertext or page.token_key_version is None:
        raise TokenDecryptError("no token stored")
    return cipher.decrypt(page.token_ciphertext, page.token_key_version)


def shared_with_another_workspace(db: Session, page: FacebookPage) -> bool:
    """Whether another workspace still has this Page connected (Meta's Page webhook subscription is shared by all of them).
    Reads ids and status only, across workspaces: the one deliberate opt-out of the tenant filter (CROSS_WORKSPACE_OPTION)."""
    from app.core.tenancy import CROSS_WORKSPACE_OPTION

    table = FacebookPage.__table__
    return bool(db.execute(select(func.count()).select_from(table).where(
        table.c.page_id == page.page_id, table.c.workspace_id != page.workspace_id, table.c.status != "disconnected"),
        execution_options={CROSS_WORKSPACE_OPTION: True}).scalar())


def bump_generation(page: FacebookPage) -> None:
    """X-5: the stored Page token was replaced, revoked or removed: work started with the old one must not change the Page."""
    page.credential_generation = (page.credential_generation or 0) + 1


def still_current(db: Session, page: FacebookPage, generation: int) -> bool:
    """Lock the Page and report whether the credential a worker started with is still the stored, usable one.
    Call it immediately before persisting a provider outcome (never hold the lock during the HTTP call)."""
    db.refresh(page, ["status", "credential_generation"], with_for_update=True)
    return page.credential_generation == generation and page.status != "disconnected"


def mark_expired(page: FacebookPage, message: str | None = None) -> None:
    page.status = "expired"
    page.last_error_code = "token_invalid"
    page.last_error = message or FacebookError.MESSAGES["token_invalid"]


def mark_action_required(page: FacebookPage, message: str | None = None) -> None:
    page.status = "action_required"
    page.last_error_code = "permission_missing"
    page.last_error = message or FacebookError.MESSAGES["permission_denied"]


# ------------------------------------------------------------------------------ disconnect
def disconnect(db: Session, ctx: AuthContext, page_id: str) -> FacebookPage:
    """Deletes the encrypted token and every post, comment and daily row fetched for this Page (the row stays as a tombstone)."""
    row = business.connection(db, ctx.workspace_id, lock=True)
    page = get_page(db, page_id, lock=True)
    if row is not None and row.page_id == page.page_id:
        business.disconnect_business(db, ctx.workspace_id)
    elif row is not None:
        from app.models.facebook_business import FacebookBusinessAsset

        db.delete(db.get(FacebookBusinessAsset, (ctx.workspace_id, business.PAGE, page.page_id)))
    db.execute(delete(FacebookPageDaily).where(FacebookPageDaily.page_id == page.id))
    db.execute(delete(FacebookPost).where(FacebookPost.page_id == page.id))  # comments cascade
    page.token_ciphertext = None
    page.token_key_version = None
    bump_generation(page)  # queued jobs and in-flight checks of the old credential end without effect
    page.status = "disconnected"
    page.disconnected_at = utcnow()
    page.followers_count = page.fan_count = None
    if page.webhook_status in ("subscribed", "resubscribe_required"):
        page.webhook_status = "unsubscribed"
    page.last_error_code = page.last_error = None
    db.flush()
    from . import jobs

    jobs.retire_stale(db, [page.id])  # queued syncs stop; a running one is fenced by the generation before it commits
    member = db.get(TeamMember, ctx.member_id)
    record_activity(
        db, workspace_id=ctx.workspace_id, category="data_sync", kind="Integration", kind_icon="link_off", kind_tone="neutral",
        kind_icon_class="text-text-secondary", title="Facebook Page Disconnected",
        summary=f"The Facebook Page {page.name} was disconnected{f' by {member.name}' if member else ''}.",
        narrative="The encrypted Page token and all posts, comments and insights fetched for this Page were deleted. "
                  "Remove NADIA under Facebook Settings > Business integrations to revoke Meta's grant too.",
        target={"label": page.name, "to": "/facebook", "module": "Facebook"}, actor_id=ctx.member_id,
        payload={"type": "FACEBOOK_PAGE_DISCONNECTED", "page_id": page.id},
    )
    return page
