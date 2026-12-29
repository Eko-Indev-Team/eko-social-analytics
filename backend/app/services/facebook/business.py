"""Business Integration credentials and asset selection for Facebook Login for Business."""

from datetime import UTC, datetime

from pydantic import SecretStr
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError
from app.models.facebook import FacebookPage
from app.models.facebook_business import FacebookBusinessAsset, FacebookBusinessConnection
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher, TokenDecryptError


class BusinessAccessError(ConflictError):
    code = "facebook_business_access_unavailable"


# Discovery minimum: a Page-only configuration (no ad account) is valid. Ads additionally need ads_read.
REQUIRED_SCOPES = frozenset({"business_management", "pages_show_list", "pages_read_engagement"})
ADS_SCOPE = "ads_read"


FEATURE_SCOPES = REQUIRED_SCOPES | {ADS_SCOPE, "ads_management", "leads_retrieval", "pages_manage_ads", "pages_manage_engagement",
                                    "pages_manage_metadata", "pages_manage_posts", "pages_read_user_content", "read_insights",
                                    "pages_messaging"}  # optional: the messaging inbox (docs/MESSAGING.md)


def connection(db: Session, workspace_id: str, *, lock: bool = False) -> FacebookBusinessConnection | None:
    stmt = select(FacebookBusinessConnection).where(FacebookBusinessConnection.workspace_id == workspace_id)
    return db.scalar(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)


def status(row: FacebookBusinessConnection) -> str:
    if row.status == "connected" and any(
        expiry is not None and expiry <= utcnow() for expiry in (row.expires_at, row.data_access_expires_at)
    ):
        return "expired"
    return row.status


def _expiry(value: object) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if isinstance(value, int) and 0 < value < 253402300799 else None


def _assets(rows: list[dict], *, accounts: bool = False) -> list[dict]:
    assets = {}
    for row in rows:
        asset_id = str(row.get("account_id" if accounts else "id") or row.get("id") or "").removeprefix("act_")
        if asset_id.isascii() and asset_id.isdigit() and len(asset_id) <= 32:
            assets[asset_id] = {"id": asset_id, "name": str(row.get("name") or asset_id)[:200],
                                "tasks": [t for t in (row.get("user_tasks" if accounts else "tasks") or []) if isinstance(t, str)]}
    return list(assets.values())


def _digits(value: object) -> str | None:
    text = str(value) if isinstance(value, str | int) and not isinstance(value, bool) else ""
    return text if text.isascii() and text.isdigit() and len(text) <= 32 else None


def _page_owned_elsewhere(db: Session, workspace_id: str, page_id: str) -> bool:
    from app.core.tenancy import CROSS_WORKSPACE_OPTION

    table = FacebookBusinessAsset.__table__
    return bool(db.execute(select(func.count()).select_from(table).where(
        table.c.asset_type == PAGE, table.c.asset_id == page_id, table.c.workspace_id != workspace_id),
        execution_options={CROSS_WORKSPACE_OPTION: True}).scalar())


def bump_generation(row: FacebookBusinessConnection) -> None:
    """The stored grant was replaced or revoked: results computed with an older credential must not change this row."""
    row.credential_generation = (row.credential_generation or 0) + 1


def drop_page_token(db: Session, row: FacebookBusinessConnection) -> None:
    if row.page_id:
        db.execute(update(FacebookPage).where(
            FacebookPage.workspace_id == row.workspace_id, FacebookPage.page_id == row.page_id,
        ).values(status="disconnected", token_ciphertext=None, token_key_version=None, disconnected_at=utcnow(),
                 credential_generation=FacebookPage.credential_generation + 1))
        from . import jobs

        ids = list(db.scalars(select(FacebookPage.id).where(FacebookPage.workspace_id == row.workspace_id, FacebookPage.page_id == row.page_id)))
        jobs.retire_stale(db, ids)  # queued syncs of the removed Page token end without running


def _granular_scopes(info: dict) -> dict[str, list[str]]:
    grants: dict[str, set[str]] = {}
    for grant in info.get("granular_scopes") or []:
        if isinstance(grant, dict) and isinstance(grant.get("scope"), str) and isinstance(grant.get("target_ids"), list):
            grants.setdefault(grant["scope"], set()).update(str(i) for i in grant["target_ids"] if str(i).isdigit())
    return {scope: sorted(ids) for scope, ids in grants.items()}


def onboard(db: Session, settings: Settings, client, cipher: TokenCipher, ctx, token: str, *, attempt_at: datetime | None = None) -> bool:
    """Store a Business Integration credential. Returns False (nothing changed) when a newer OAuth attempt for this
    workspace already completed: an older attempt finishing later never overwrites it."""
    workspace_id = ctx.workspace_id
    info = client.token_info(token)
    if info.get("is_valid") is not True or str(info.get("app_id")) != settings.facebook_app_id:
        raise BusinessAccessError("Meta did not validate the credential for this app.")
    scopes = {s for s in (info.get("scopes") or []) if isinstance(s, str)}
    if not REQUIRED_SCOPES <= scopes:
        raise BusinessAccessError("The Facebook business login did not grant the required Page discovery permissions.")
    business_id = str(client.business_identity(token).get("client_business_id") or "")
    if not business_id.isascii() or not business_id.isdigit() or len(business_id) > 32:
        raise BusinessAccessError("Use a Facebook Login for Business System-user configuration.")
    expires = _expiry(info.get("expires_at"))
    data_expires = _expiry(info.get("data_access_expires_at"))
    if any(value is not None and value <= utcnow() for value in (expires, data_expires)):
        raise BusinessAccessError("This credential has expired. Reauthorize the business.")
    page_data = [p for p in client.pages(token) if p.get("access_token")]
    pages = _assets(page_data)
    # Page-only configurations grant no ads permission; an ad account is then simply not offered.
    accounts = _assets(client.business_ad_accounts(token), accounts=True) if ADS_SCOPE in scopes else []
    if not pages:
        raise BusinessAccessError("Authorize at least one Page.")
    granular = _granular_scopes(info)
    from app.services.credentials import revocation

    grant = revocation.grant_hash(settings.facebook_app_id, _digits(info.get("user_id")))
    revocation.lock_grant(db, grant)
    if revocation.blocks_reconnect(db, grant, attempt_at):
        return False
    row = connection(db, workspace_id, lock=True)
    attempt_at = attempt_at or utcnow()
    if (row is not None and row.credential_attempt_at is not None
            and row.credential_attempt_at > attempt_at):
        return False
    previous_selection: tuple[str | None, str | None, str | None] = (None, None, None)
    previous_pixel: str | None = None
    previous_pages: set[str] = set()
    if row is None:
        row = FacebookBusinessConnection(workspace_id=workspace_id, instagram_actors=[])
        db.add(row)
    else:
        if row.business_id == business_id:
            previous_selection = (row.page_id, row.ad_account_id, row.instagram_actor_id)
            previous_pixel = row.pixel_id
            previous_pages = {asset.asset_id for asset in selected_pages(db, row)}
        # P1-24: another business (or an account it no longer grants) keeps none of the selected ad accounts.
        kept = {str(a["id"]) for a in accounts} if row.business_id == business_id else set()
        db.execute(delete(FacebookBusinessAsset).where(FacebookBusinessAsset.workspace_id == workspace_id,
                                                       FacebookBusinessAsset.asset_type == AD_ACCOUNT,
                                                       FacebookBusinessAsset.asset_id.not_in(kept or {""})))
        allowed_pages = {str(p["id"]) for p in pages} if row.business_id == business_id else set()
        db.execute(delete(FacebookBusinessAsset).where(FacebookBusinessAsset.workspace_id == workspace_id,
                                                       FacebookBusinessAsset.asset_type == PAGE,
                                                       FacebookBusinessAsset.asset_id.not_in(allowed_pages or {""})))
        if not allowed_pages and previous_pages:
            stale = list(db.scalars(select(FacebookPage.id).where(FacebookPage.workspace_id == workspace_id,
                                                                  FacebookPage.page_id.in_(previous_pages))))
            db.execute(update(FacebookPage).where(FacebookPage.id.in_(stale)).values(
                status="disconnected", token_ciphertext=None, token_key_version=None, disconnected_at=utcnow(),
                credential_generation=FacebookPage.credential_generation + 1))
            from . import jobs

            jobs.retire_stale(db, stale)
        drop_page_token(db, row)
    bump_generation(row)
    row.credential_attempt_at = attempt_at
    row.provider_user_id = _digits(info.get("user_id"))
    row.instagram_actors, row.instagram_actor_id = [], None
    row.business_id, row.token_type, row.status = business_id, "system_user", "connected"
    row.token_ciphertext, row.token_key_version = cipher.encrypt(token)
    row.expires_at, row.data_access_expires_at = expires, data_expires
    row.scopes, row.granular_scopes, row.pages, row.ad_accounts = sorted(scopes), granular, pages, accounts
    row.forms, row.page_id, row.ad_account_id, row.forms_sync = [], None, None, {}
    flush_assets(db)
    page_id, ad_account_id, actor_id = previous_selection
    if page_id in {p["id"] for p in pages}:
        # Restore the previous selection; an ad account that is no longer granted leaves a Page-only selection.
        select_assets(db, settings, client, ctx, page_id, ad_account_id if ad_account_id in {a["id"] for a in accounts} else None)
        if actor_id:
            from .provider import FacebookError

            try:
                select_instagram_actor(db, settings, client, ctx.workspace_id, actor_id)
            except (BusinessAccessError, FacebookError):
                pass  # not restorable now (link removed or Meta unavailable): it must be chosen again
        if previous_pixel and row.ad_account_id == ad_account_id:
            from .provider import FacebookError

            try:
                select_pixel(db, settings, client, ctx.workspace_id, previous_pixel)
            except (BusinessAccessError, FacebookError):
                pass  # ADS-OAUTH-2: no longer assigned or Meta unavailable: an Admin chooses it again
        for page_id in sorted(previous_pages - {row.page_id}):
            data = next((p for p in page_data if str(p.get("id")) == page_id), None)
            if data is not None and db.get(FacebookBusinessAsset, (workspace_id, PAGE, page_id)) is not None:
                scopes = [s for s in row.scopes if s not in row.granular_scopes or page_id in row.granular_scopes[s]]
                from .connections import save_page

                save_page(db, settings, cipher, workspace_id=workspace_id, member_id=ctx.member_id,
                          now=utcnow(), data=data, scopes=scopes)
    return True


def flush_assets(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        raise BusinessAccessError("This Facebook portfolio or asset is already connected.") from exc


def credential(row: FacebookBusinessConnection, settings: Settings, *scopes: str) -> str:
    if status(row) != "connected" or not row.token_ciphertext or row.token_key_version is None:
        raise BusinessAccessError("Reauthorize the Facebook business connection.")
    if not set(scopes) <= set(row.scopes):
        raise BusinessAccessError("The Facebook business connection is missing required permissions.")
    try:
        return TokenCipher.from_settings(settings).decrypt(row.token_ciphertext, row.token_key_version)
    except TokenDecryptError as exc:
        raise BusinessAccessError("Reauthorize the Facebook business connection.") from exc


def select_assets(db: Session, settings: Settings, client, ctx, page_id: str, ad_account_id: str | None) -> None:
    """Select the workspace's Page and, optionally, its ad account (None = Page only: organic features, no Ads)."""
    from .connections import save_page

    row = connection(db, ctx.workspace_id, lock=True)
    if row is None:
        raise BusinessAccessError("Connect a Facebook business first.")
    token = credential(row, settings, "pages_show_list", "pages_read_engagement", *([ADS_SCOPE] if ad_account_id else []))
    legacy_accounts = {a.removeprefix("act_") for a in settings.meta_ads_account_ids}
    legacy_accounts.add((settings.meta_ads_publish_account_id or "").removeprefix("act_"))
    legacy_accounts.discard("")
    if settings.meta_ads_configured and (page_id == settings.meta_ads_page_id or (ad_account_id and ad_account_id in legacy_accounts)):
        from app.services.ads.sync import owns_ads

        if not owns_ads(db, settings, ctx.workspace_id):
            raise BusinessAccessError("A selected asset is reserved for another workspace.")
    if page_id not in {p["id"] for p in row.pages} or (ad_account_id and ad_account_id not in {a["id"] for a in row.ad_accounts}):
        raise BusinessAccessError("Select assets authorized by this Facebook business connection.")
    if _page_owned_elsewhere(db, ctx.workspace_id, page_id):
        raise BusinessAccessError("This Facebook Page is already connected to another workspace.")
    page = next((p for p in client.pages(token) if str(p.get("id")) == page_id and p.get("access_token") and p.get("name")), None)
    if page is None or (ad_account_id and ad_account_id not in {a["id"] for a in _assets(client.business_ad_accounts(token), accounts=True)}):
        raise BusinessAccessError("Meta no longer grants access to one of the selected assets.")
    if row.ad_account_id != ad_account_id:
        # ADS-OAUTH-2: a Pixel belongs to the ad account's assignments: another account needs it discovered and chosen again.
        row.pixels, row.pixel_id, row.pixel_verified_at = [], None, None
    if row.page_id != page_id:
        # The Instagram ad identity is linked to the Page: a different Page needs it chosen again.
        row.instagram_actors, row.instagram_actor_id = [], None
    scopes = [s for s in row.scopes if s not in row.granular_scopes or page_id in row.granular_scopes[s]]
    forms = _assets(client.lead_forms(str(page["access_token"]), page_id)) if "leads_retrieval" in scopes else []
    _replace_default_account(db, row, ad_account_id, member_id=ctx.member_id)
    row.page_id, row.ad_account_id, row.forms = page_id, ad_account_id, forms
    try:
        if db.get(FacebookBusinessAsset, (ctx.workspace_id, PAGE, page_id)) is None:
            db.add(FacebookBusinessAsset(workspace_id=ctx.workspace_id, asset_type=PAGE, asset_id=page_id,
                                         selected_by=ctx.member_id))
            db.flush()
    except IntegrityError as exc:
        raise BusinessAccessError("This Facebook Page is already connected to another workspace.") from exc
    # ADS-OAUTH-3: a new Page selection starts a new discovery history (forms of the old Page are not carried over).
    row.forms_sync = {"refreshedAt": utcnow().isoformat(), "trigger": "select", "added": 0, "partial": False, "error": None} \
        if "leads_retrieval" in scopes else {}
    flush_assets(db)
    save_page(db, settings, TokenCipher.from_settings(settings), workspace_id=ctx.workspace_id,
              member_id=ctx.member_id, now=utcnow(), data=page, scopes=scopes)


# ------------------------------------------------------------------------------------ P1-24: several ad accounts
AD_ACCOUNT = "ad_account"
PAGE = "page"
ENVIRONMENTS = ("production", "sandbox")


def selected_pages(db: Session, row: FacebookBusinessConnection) -> list[FacebookBusinessAsset]:
    rows = db.scalars(select(FacebookBusinessAsset).where(FacebookBusinessAsset.workspace_id == row.workspace_id,
                                                          FacebookBusinessAsset.asset_type == PAGE)).all()
    return sorted(rows, key=lambda a: (a.asset_id != row.page_id, a.asset_id))


def add_page(db: Session, settings: Settings, client, cipher: TokenCipher, ctx, page_id: str) -> None:
    """Save one additional Page already authorized by this workspace's current Business grant.

    The global ``(asset_type, asset_id)`` constraint enforces D-3 across workspaces.
    """
    row = connection(db, ctx.workspace_id, lock=True)
    if row is None:
        raise BusinessAccessError("Connect a Facebook business first.")
    token = credential(row, settings, "pages_show_list", "pages_read_engagement")
    if page_id not in {p["id"] for p in row.pages or []}:
        raise BusinessAccessError("Select a Page authorized by this Facebook business connection.")
    page = next((p for p in client.pages(token) if str(p.get("id")) == page_id and p.get("access_token") and p.get("name")), None)
    if page is None:
        raise BusinessAccessError("Meta no longer grants access to this Page.")
    from app.core.tenancy import CROSS_WORKSPACE_OPTION

    table = FacebookPage.__table__
    asset_table = FacebookBusinessAsset.__table__
    selected_elsewhere = db.execute(select(func.count()).select_from(asset_table).where(
        asset_table.c.asset_type == PAGE, asset_table.c.asset_id == page_id,
        asset_table.c.workspace_id != ctx.workspace_id),
        execution_options={CROSS_WORKSPACE_OPTION: True}).scalar() or 0
    shared = db.scalar(select(func.count()).select_from(table).where(
        table.c.page_id == page_id, table.c.workspace_id != ctx.workspace_id, table.c.status != "disconnected",
    ).execution_options(**{CROSS_WORKSPACE_OPTION: True})) or 0
    if selected_elsewhere or shared:
        raise BusinessAccessError("This Facebook Page is already connected to another workspace.")
    try:
        if db.get(FacebookBusinessAsset, (ctx.workspace_id, PAGE, page_id)) is None:
            db.add(FacebookBusinessAsset(workspace_id=ctx.workspace_id, asset_type=PAGE, asset_id=page_id,
                                         selected_by=ctx.member_id))
            db.flush()
    except IntegrityError as exc:
        raise BusinessAccessError("This Facebook Page is already connected to another workspace.") from exc
    scopes = [s for s in row.scopes if s not in row.granular_scopes or page_id in row.granular_scopes[s]]
    from .connections import save_page

    save_page(db, settings, cipher, workspace_id=ctx.workspace_id, member_id=ctx.member_id, now=utcnow(), data=page, scopes=scopes)


def _asset(db: Session, workspace_id: str, account: str) -> FacebookBusinessAsset | None:
    return db.get(FacebookBusinessAsset, (workspace_id, AD_ACCOUNT, account))


def _replace_default_account(db: Session, row: FacebookBusinessConnection, account: str | None, *, member_id: str | None) -> None:
    """The default ad account is also a selected one: a new default replaces the previous one (as before P1-24)."""
    if row.ad_account_id and row.ad_account_id != account:
        stale = _asset(db, row.workspace_id, row.ad_account_id)
        if stale is not None:
            db.delete(stale)
    if account and _asset(db, row.workspace_id, account) is None:
        # D-3: the unique (asset_type, asset_id) constraint refuses an account another workspace selected (flush_assets).
        db.add(FacebookBusinessAsset(workspace_id=row.workspace_id, asset_type=AD_ACCOUNT, asset_id=account,
                                     environment="unlabelled", selected_by=member_id))


def selected_ad_accounts(db: Session, row: FacebookBusinessConnection) -> list[FacebookBusinessAsset]:
    """The workspace's selected ad accounts that the business connection still grants, the default first."""
    granted = {str(a["id"]) for a in row.ad_accounts or []}
    rows = db.scalars(select(FacebookBusinessAsset).where(FacebookBusinessAsset.workspace_id == row.workspace_id,
                                                          FacebookBusinessAsset.asset_type == AD_ACCOUNT)).all()
    return sorted((a for a in rows if a.asset_id in granted), key=lambda a: (a.asset_id != row.ad_account_id, a.asset_id))


def ad_account_ids(db: Session, row: FacebookBusinessConnection) -> list[str]:
    ids = [a.asset_id for a in selected_ad_accounts(db, row)]
    if row.ad_account_id and row.ad_account_id not in ids:
        ids.insert(0, row.ad_account_id)
    return ids


def resolve_ad_account(db: Session, row: FacebookBusinessConnection, requested: str | None) -> str:
    """The account a read or write uses: the one asked for when it is selected for this workspace, else the default."""
    account = (requested or "").removeprefix("act_") or row.ad_account_id
    if not account:
        raise BusinessAccessError("This Facebook connection is Page-only. Authorize and select an ad account to use Ads.")
    if account not in ad_account_ids(db, row):
        raise BusinessAccessError("This ad account is not selected for the workspace. An Admin selects it in Facebook settings.")
    return account


def add_ad_account(db: Session, settings: Settings, client, ctx, ad_account_id: str, environment: str) -> None:
    """Select one more ad account (or relabel one). It must be granted by this business connection and still listed by
    Meta (GET only); D-3: never an account another workspace selected (the unique constraint; the refusal names no workspace)."""
    if environment not in ENVIRONMENTS:
        raise BusinessAccessError("Label the ad account as production or sandbox.")
    row = connection(db, ctx.workspace_id, lock=True)
    if row is None or not row.page_id:
        raise BusinessAccessError("Connect a Facebook business and select its Page first.")
    if not row.ad_account_id:
        raise BusinessAccessError("Select the default ad account first.")
    existing = _asset(db, ctx.workspace_id, ad_account_id)
    if existing is None:
        if ad_account_id not in {str(a["id"]) for a in row.ad_accounts or []}:
            raise BusinessAccessError("Select assets authorized by this Facebook business connection.")
        token = credential(row, settings, ADS_SCOPE)
        if ad_account_id not in {a["id"] for a in _assets(client.business_ad_accounts(token), accounts=True)}:
            raise BusinessAccessError("Meta no longer grants access to one of the selected assets.")
        existing = FacebookBusinessAsset(workspace_id=ctx.workspace_id, asset_type=AD_ACCOUNT, asset_id=ad_account_id)
        db.add(existing)
    existing.environment, existing.selected_by = environment, ctx.member_id
    flush_assets(db)


def remove_ad_account(db: Session, ctx, ad_account_id: str) -> None:
    row = connection(db, ctx.workspace_id, lock=True)
    if row is None:
        raise BusinessAccessError("Connect a Facebook business first.")
    if ad_account_id == row.ad_account_id:
        raise BusinessAccessError("This is the workspace's default ad account. Choose another default before removing it.")
    existing = _asset(db, ctx.workspace_id, ad_account_id)
    if existing is not None:
        db.delete(existing)
        db.flush()


def mark_expired(db: Session, row: FacebookBusinessConnection) -> None:
    drop_page_token(db, row)
    bump_generation(row)
    row.status = "expired"
    row.token_ciphertext = row.token_key_version = None


def expire_if_current(db: Session, settings: Settings, workspace_id: str, rejected_token: str, *, generation: int | None = None) -> None:
    """Expire the business credential only if the rejected token is still the stored one (and, when given, the stored
    credential generation is still the one the caller started with): a stale error never expires a newer credential."""
    row = connection(db, workspace_id, lock=True)
    if row is None:
        return
    if generation is not None and (row.credential_generation or 0) != generation:
        return
    try:
        current_token = credential(row, settings)
    except BusinessAccessError:
        return
    if current_token == rejected_token:
        mark_expired(db, row)


def assess(row: FacebookBusinessConnection, settings: Settings, info: dict) -> tuple[str, list[str]]:
    """Judge a ``debug_token`` answer for the stored business credential: (outcome, missing scopes), outcome one of
    valid / invalid / insufficient_permissions / grant_changed. Only what Meta reported is used."""
    valid = info.get("is_valid") is True and str(info.get("app_id")) == settings.facebook_app_id
    scopes = {s for s in (info.get("scopes") or []) if isinstance(s, str)}
    if not valid:
        return "invalid", []
    required = set(REQUIRED_SCOPES) | ({ADS_SCOPE} if row.ad_account_id else set())
    missing = sorted(required - scopes)
    if missing:
        return "insufficient_permissions", missing
    # A changed grant must go through full Meta discovery and Page-token replacement.
    if scopes != set(row.scopes) or _granular_scopes(info) != row.granular_scopes:
        return "grant_changed", []
    return "valid", []


def apply_expiry(row: FacebookBusinessConnection, info: dict) -> None:
    row.expires_at = _expiry(info.get("expires_at"))
    row.data_access_expires_at = _expiry(info.get("data_access_expires_at"))


def revalidate(db: Session, settings: Settings, client, workspace_id: str) -> None:
    row = connection(db, workspace_id, lock=True)
    if row is None:
        raise BusinessAccessError("Connect a Facebook business first.")
    token = credential(row, settings)
    info = client.token_info(token)
    outcome, _missing = assess(row, settings, info)
    if outcome in ("invalid", "insufficient_permissions"):
        mark_expired(db, row)
        return
    apply_expiry(row, info)
    if outcome == "grant_changed" or status(row) == "expired":
        mark_expired(db, row)


def disconnect_business(db: Session, workspace_id: str) -> None:
    row = connection(db, workspace_id, lock=True)
    if row is not None:
        drop_page_token(db, row)
        bump_generation(row)
        row.status = "disconnected"
        row.credential_attempt_at = utcnow()
        row.instagram_actors, row.instagram_actor_id = [], None
        row.pixels, row.pixel_verified_at = [], None
        row.token_ciphertext = row.token_key_version = None
        row.pages, row.ad_accounts, row.forms, row.scopes, row.granular_scopes = [], [], [], [], {}
        row.forms_sync = {}
        # Preserve selected IDs so subsequent webhooks cannot fall back to the server token.


def ads_settings(db: Session, settings: Settings, workspace_id: str, *, lock: bool = False, publish: bool = False,
                 ad_account_id: str | None = None) -> Settings | None:
    """Return None only when the workspace has never configured OAuth business Ads.

    P1-24: ``ad_account_id`` names one of the workspace's selected ad accounts (default when None). A read without a
    named account covers every selected account the credential may read (sync); a write always uses exactly one."""
    row = connection(db, workspace_id, lock=lock)
    if row is None:
        return None
    if not row.page_id:
        raise BusinessAccessError("Select a Facebook Page and ad account before using Ads.")
    if not row.ad_account_id:
        raise BusinessAccessError("This Facebook connection is Page-only. Authorize and select an ad account to use Ads.")
    account = resolve_ad_account(db, row, ad_account_id)
    allowed_tasks = {"ADVERTISE", "MANAGE"} if publish else {"ANALYZE", "ADVERTISE", "MANAGE"}
    required = "ads_management" if publish else "ads_read"

    def check(acct: str) -> None:
        tasks = next((set(a.get("tasks", [])) for a in row.ad_accounts if a["id"] == acct), set())
        if publish and not tasks:  # B8: no task list → the ADVERTISE task cannot be confirmed; reads stay allowed
            raise BusinessAccessError("NADIA cannot confirm the ADVERTISE task on the selected ad account, so it will not change ads.")
        if tasks and not tasks.intersection(allowed_tasks):
            raise BusinessAccessError("The selected ad account does not grant the required task.")
        if required in row.granular_scopes and acct not in row.granular_scopes[required]:
            raise BusinessAccessError("Meta did not grant this permission for the selected ad account.")

    check(account)
    accounts = [account]
    if not publish and ad_account_id is None:
        for other in ad_account_ids(db, row):
            try:
                if other != account:
                    check(other)
                    accounts.append(other)
            except BusinessAccessError:
                continue  # an additional account the credential may not read is left out of the sync, never guessed
    token = credential(row, settings, required)
    # ADS-OAUTH-2: only a Pixel selected for this workspace's default ad account (never the legacy META_ADS_PIXEL_ID);
    # another account has no Pixel here, so website-conversion ads on it stay unavailable.
    pixel = row.pixel_id if account == row.ad_account_id and row.pixel_id and row.pixel_id in {p.get("id") for p in row.pixels or []} else None
    return settings.model_copy(update={
        "meta_ads_access_token": SecretStr(token), "meta_ads_workspace_id": workspace_id,
        "meta_ads_account_ids": [f"act_{a}" for a in accounts], "meta_ads_publish_account_id": f"act_{account}",
        "meta_ads_page_id": row.page_id, "meta_ads_pixel_id": pixel,
    })


# ------------------------------------------------------------------------------------ ADS-OAUTH-2: Pixel / Dataset
def _valid_pixels(rows: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for row in rows:
        pixel_id = str(row.get("id") or "")
        if pixel_id.isascii() and pixel_id.isdigit() and len(pixel_id) <= 32:
            out[pixel_id] = {"id": pixel_id, "name": str(row.get("name") or pixel_id)[:200]}
    return sorted(out.values(), key=lambda p: (p["name"].lower(), p["id"]))


def discover_pixels(db: Session, settings: Settings, client, workspace_id: str) -> list[dict]:
    """Read (GET only) the Pixels the selected ad account can use and store them. A selected Pixel Meta no longer lists
    is cleared: website-conversion ads then become unavailable instead of using a Pixel the account cannot use."""
    row = connection(db, workspace_id, lock=True)
    if row is None or not row.ad_account_id:
        raise BusinessAccessError("Select an ad account before choosing a Pixel.")
    token = credential(row, settings, "ads_read")
    pixels = _valid_pixels(client.ad_account_pixels(token, row.ad_account_id))
    row.pixels = pixels
    if row.pixel_id and row.pixel_id not in {p["id"] for p in pixels}:
        row.pixel_id, row.pixel_verified_at = None, None
    elif row.pixel_id:
        row.pixel_verified_at = utcnow()
    return pixels


def select_pixel(db: Session, settings: Settings, client, workspace_id: str, pixel_id: str | None) -> None:
    """Choose (or clear, with None) the Pixel website-conversion ads use; re-read from Meta so only an assigned one is kept."""
    if pixel_id is None:
        row = connection(db, workspace_id, lock=True)
        if row is None:
            raise BusinessAccessError("Connect a Facebook business first.")
        row.pixel_id, row.pixel_verified_at = None, None
        return
    pixels = discover_pixels(db, settings, client, workspace_id)
    if pixel_id not in {p["id"] for p in pixels}:
        raise BusinessAccessError("That Pixel is not available to the selected ad account.")
    row = connection(db, workspace_id, lock=True)
    assert row is not None
    row.pixel_id, row.pixel_verified_at = pixel_id, utcnow()


def verified_pixel(db: Session, settings: Settings, client, workspace_id: str) -> str:
    """The selected Pixel, re-checked live just before a publish that uses it; refuses if Meta no longer lists it."""
    row = connection(db, workspace_id)
    chosen = row.pixel_id if row is not None else None
    if not chosen:
        raise BusinessAccessError("Choose a Pixel (Facebook settings) before publishing a website-conversion ad.")
    if chosen not in {p["id"] for p in discover_pixels(db, settings, client, workspace_id)}:
        raise BusinessAccessError("The selected Pixel is no longer available to this ad account. Choose another one.")
    return chosen


def ad_identity(db: Session, workspace_id: str) -> dict | None:
    """ADS-OAUTH-4: the workspace's selected ad identity, from the business connection only (no network call, no env value).

    The Page and its linked Instagram account were read from Meta at selection; publishing re-checks them live. None when
    the workspace has no business connection, it is disconnected, or no Page is selected."""
    row = connection(db, workspace_id)
    if row is None or row.status == "disconnected" or not row.page_id:
        return None
    page = next((p for p in row.pages or [] if p.get("id") == row.page_id), {})
    actor = next((a for a in row.instagram_actors or [] if a.get("id") == row.instagram_actor_id), None) if row.instagram_actor_id else None
    return {"page_id": row.page_id, "page_name": page.get("name"),
            "ad_account_id": f"act_{row.ad_account_id}" if row.ad_account_id else None,
            "instagram_actor_id": actor["id"] if actor else None, "instagram_username": (actor or {}).get("username")}


# ------------------------------------------------------------------------------------ Instagram ad identity
def instagram_actor_candidates(db: Session, settings: Settings, client, workspace_id: str) -> list[dict]:
    """Instagram accounts the selected Page links (``instagram_business_account``), read live with the Page token.

    Only the Page-linked account is offered: it is the identity Meta documents for ads that name the Page. Whether the
    selected ad account may advertise as it is decided by Meta when the paused creative is created."""
    from .connections import page_token
    from app.services.facebook.queries import connected_business_page

    row = connection(db, workspace_id, lock=True)
    if row is None or not row.page_id or not row.ad_account_id:
        raise BusinessAccessError("Select a Facebook Page and ad account before choosing an Instagram identity.")
    credential(row, settings, "ads_management")
    page = connected_business_page(db, row.page_id)
    try:
        linked = client.page_instagram_account(page_token(TokenCipher.from_settings(settings), page), row.page_id)
    except TokenDecryptError as exc:
        raise BusinessAccessError("Reconnect the selected Page.") from exc
    row.instagram_actors = [linked] if linked else []
    if row.instagram_actor_id and row.instagram_actor_id not in {a["id"] for a in row.instagram_actors}:
        row.instagram_actor_id = None
    return row.instagram_actors


def select_instagram_actor(db: Session, settings: Settings, client, workspace_id: str, actor_id: str | None) -> None:
    """Choose (or clear, with None) the Instagram account Kiosk ads run as."""
    if actor_id is None:
        row = connection(db, workspace_id, lock=True)
        if row is None:
            raise BusinessAccessError("Connect a Facebook business first.")
        row.instagram_actor_id = None
        return
    candidates = instagram_actor_candidates(db, settings, client, workspace_id)
    if actor_id not in {a["id"] for a in candidates}:
        raise BusinessAccessError("That Instagram account is not linked to the selected Facebook Page.")
    row = connection(db, workspace_id, lock=True)
    assert row is not None
    row.instagram_actor_id = actor_id


def verified_instagram_actor(db: Session, settings: Settings, client, workspace_id: str) -> str | None:
    """At publish time: the chosen Instagram identity, re-checked against the Page's current link (None if none chosen)."""
    row = connection(db, workspace_id, lock=True)
    if row is None or not row.instagram_actor_id:
        return None
    chosen = row.instagram_actor_id
    if chosen not in {a["id"] for a in instagram_actor_candidates(db, settings, client, workspace_id)}:
        raise BusinessAccessError("The selected Page no longer links the chosen Instagram account. Choose the identity again.")
    return chosen
