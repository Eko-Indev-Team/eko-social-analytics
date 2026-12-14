"""Ad Studio persistence + orchestration (port of AdMarketer webapp ``/run``, ``/activate``, ``/refresh_insights``).

Flow:
1. ``create_draft``   — validate copy against the locked rules, resolve targeting, build the exact Meta payload and store it
                        (``mode=dry_run``, ``status=built``). Nothing is sent anywhere.
2. picture            — upload (validated JPEG/PNG/WebP) or generate (Pollinations, only when enabled); payload is rebuilt.
3. ``publish_live``   — ``ads:manage`` + Meta configured: creates Campaign → Ad Set → (image) → Creative → Ad, all PAUSED.
                        Either with the server token (META_ADS_*), or with a connected Instagram account's Unified-login
                        token (``ads_management``): then the ad account is the one picked when connecting, the creative names
                        the Instagram account and the ad runs on Instagram placements only.
4. ``activate``       — ``ads:manage``, explicit confirmation of the daily budget: flips the three objects to ACTIVE.
5. ``insights``       — real Meta insights for a live draft (+ rule-based advice); a dry run has no metrics (AdMarketer
                        showed random mock numbers there; NADIA does not).

Unified Facebook + Instagram (2026-11-30): every draft has a ``platform`` (facebook / instagram / both → Meta
``publisher_platforms``), may belong to a NADIA campaign (``campaign_id``; the campaign's ``studio_draft_id`` points
back), and sends people to a website or to a Meta lead form (Instant Form, ``leadform``). The form spec is stored in
``brief["destination"]["lead_form"]``.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.core.config import Settings
from app.core.errors import ApiError, ConflictError, NotFoundError, UnprocessableError
from app.models import AdsReferenceDataset, AdsStudioDraft, Campaign, InstagramConnection, InstagramToken, TeamMember
from app.models.enums import IgConnectionStatus
from app.services.ads import sync as ads_sync
from app.services.audit import record_user_change
from app.services.facebook import business, connections as facebook
from app.services.facebook.queries import connected_business_page
from app.services.instagram.crypto import TokenCipher, TokenDecryptError

from . import adcopy, images, leadform, optimizer, payload as payload_builder, publish as publisher, rules, targeting as tg
from .meta import MetaConfig, MetaPublishError, MetaStudioClient, parse_insights

UNTESTED_LIVE_NOTE = ("Live publishing, activation and insights follow AdMarketer's Meta calls but have not been tested against real Meta "
                      "(only against a simulated Meta in automated tests). Check the result in Ads Manager.")
DRY_RUN_NOTE = "Dry run: nothing was sent to Facebook. This is the exact payload that would be sent."
COMPOSE_NOTE = ("The picture is used as-is: AdMarketer's text-on-picture compositor (Playwright) was not ported. "
                "Add text to the picture in a design tool before uploading if you need it.")


class StudioNotConfiguredError(ApiError):
    status_code = 409
    code = "not_configured"


class StudioMetaError(ApiError):
    status_code = 502
    code = "meta_error"


class ImageServiceError(ApiError):
    status_code = 502
    code = "image_service_error"


# ------------------------------------------------------------------------------------------------- config
def publish_missing(settings: Settings) -> list[str]:
    return [name for name, value in (("META_ADS_ACCESS_TOKEN", settings.meta_ads_access_token),
                                     ("META_ADS_PUBLISH_ACCOUNT_ID", settings.meta_ads_publish_account_id),
                                     ("META_ADS_PAGE_ID", settings.meta_ads_page_id)) if not value]


def meta_config(settings: Settings) -> MetaConfig:
    missing = publish_missing(settings)
    if missing:
        raise StudioNotConfiguredError("Live publishing is not configured. Add " + ", ".join(missing) + " to backend/.env.",
                                       details={"missing": missing})
    return MetaConfig(token=settings.meta_ads_access_token.get_secret_value(), api_version=settings.meta_ads_api_version,  # type: ignore[union-attr]
                      account_id=settings.meta_ads_publish_account_id or "", page_id=settings.meta_ads_page_id or "",
                      timeout=settings.meta_ads_http_timeout_seconds)


ADS_SCOPE = "ads_management"


def instagram_ad_accounts(db: Session, settings: Settings) -> list[InstagramConnection]:
    """Connected Instagram accounts whose (Unified login) token can create ads. The flow recorded on each connection
    decides; connections from before it was recorded follow the server's configured flow."""
    if not settings.instagram_enabled:
        return []
    rows = db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected)
                      .order_by(InstagramConnection.connected_at))
    return [c for c in rows if ADS_SCOPE in (c.granted_scopes or [])
            and (c.auth_mode or settings.instagram_login_flow) == "unified"]


def _instagram_token(db: Session, settings: Settings, connection: InstagramConnection) -> str:
    from app.services.instagram.crypto import TokenCipher, TokenDecryptError

    row = db.get(InstagramToken, connection.id)
    if row is None or (row.expires_at and row.expires_at <= datetime.now(timezone.utc)):
        raise StudioNotConfiguredError(f"@{connection.username} has no valid token. Reconnect the Instagram account.")
    try:
        return TokenCipher.from_settings(settings).decrypt(row.ciphertext, row.key_version)
    except TokenDecryptError:
        raise StudioNotConfiguredError(f"@{connection.username}'s token cannot be decrypted. Reconnect the Instagram account.") from None


def instagram_meta_config(db: Session, settings: Settings, connection_id: str, *, ad_account_id: str | None = None,
                          transport=None) -> tuple[MetaConfig, InstagramConnection]:
    """MetaConfig using a connected Instagram account's token. The ad account is ``ad_account_id`` (stored after the first
    publish), else META_ADS_PUBLISH_ACCOUNT_ID if the token may use it, else the only ad account the token has."""
    connection = next((c for c in instagram_ad_accounts(db, settings) if c.id == connection_id), None)
    if connection is None:
        raise StudioNotConfiguredError("This Instagram account cannot create ads: connect it with Meta Unified login and the "
                                       "ads_management permission (and select an ad account when connecting).")
    # X-5: hold the connection FOR SHARE for the rest of the request, before its token is read. A disconnect, reconnect
    # or revocation (which update the row) waits until these Meta calls finish, so no write is sent with a credential
    # that is no longer the stored one (the business credential path holds FOR UPDATE the same way).
    db.refresh(connection, with_for_update={"read": True})
    if connection.status != IgConnectionStatus.connected:
        raise StudioNotConfiguredError(f"@{connection.username} is no longer connected. Reconnect the Instagram account to use it for ads.")
    token = _instagram_token(db, settings, connection)
    account = (ad_account_id or "").removeprefix("act_")
    if not account:
        probe = MetaConfig(token=token, api_version=settings.meta_ads_api_version, account_id="0", page_id="",
                           timeout=settings.meta_ads_http_timeout_seconds)
        try:
            with MetaStudioClient(probe, transport=transport) as client:
                accounts = [str(a["account_id"]) for a in client.ad_accounts()]
        except MetaPublishError as exc:
            raise StudioMetaError(exc.safe_message, details={"tokenExpired": exc.token_expired}) from None
        wanted = (settings.meta_ads_publish_account_id or "").removeprefix("act_")
        if wanted and wanted in accounts:
            account = wanted
        elif len(accounts) == 1:
            account = accounts[0]
        elif not accounts:
            raise StudioNotConfiguredError(f"@{connection.username} was connected without an ad account. Reconnect it and select "
                                           "the ad account in Meta's login window.")
        else:
            raise StudioNotConfiguredError(f"@{connection.username} can use {len(accounts)} ad accounts. Set META_ADS_PUBLISH_ACCOUNT_ID "
                                           "in backend/.env to the one Ad Studio should use.")
    return MetaConfig(token=token, api_version=settings.meta_ads_api_version, account_id=account, page_id=settings.meta_ads_page_id or "",
                      timeout=settings.meta_ads_http_timeout_seconds), connection


# ------------------------------------------------------------------------------------------- reference data
def load_datasets(db: Session) -> dict[str, list]:
    rows = db.scalars(select(AdsReferenceDataset).options(undefer(AdsReferenceDataset.data))
                      .where(AdsReferenceDataset.name.in_(tg.REFERENCE_DATASETS))).all()
    return {r.name: r.data for r in rows if isinstance(r.data, list)}


# ------------------------------------------------------------------------------------------------- drafts
def get_draft(db: Session, draft_id: str) -> AdsStudioDraft:
    draft = db.get(AdsStudioDraft, draft_id)
    if draft is None:
        raise NotFoundError("Ad Studio draft", draft_id)
    return draft


PLATFORM_FILTERS = {"facebook": ("facebook", "both"), "instagram": ("instagram", "both"), "both": ("both",)}


def list_drafts(db: Session, limit: int = 50, *, platform: str | None = None, campaign_id: str | None = None) -> list[AdsStudioDraft]:
    """``platform`` facebook / instagram also match 'both' drafts (same rule as campaigns)."""
    query = select(AdsStudioDraft).order_by(AdsStudioDraft.created_at.desc(), AdsStudioDraft.id).limit(limit)
    if platform in PLATFORM_FILTERS:
        query = query.where(AdsStudioDraft.platform.in_(PLATFORM_FILTERS[platform]))
    if campaign_id:
        query = query.where(AdsStudioDraft.campaign_id == campaign_id)
    return list(db.scalars(query))


def member_names(db: Session, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    return {m.id: m.name for m in db.scalars(select(TeamMember).where(TeamMember.id.in_(ids)))}


def _verified_source(copy: dict) -> str:
    """The client says where the copy came from; a "locked" claim is only kept if the text really is that caption."""
    source = copy.get("source") or "custom"
    if source in ("locked_caption", "locked_caption_fallback"):
        idx = copy.get("caption_index")
        try:
            locked = rules.caption_to_copy(int(idx)) if idx else None
        except ValueError:
            locked = None
        same = locked is not None and all(copy.get(f) == locked[f] for f in ("headline_line1", "subheading", "primary_text", "description", "cta_text"))
        return source if same else "custom"
    return source if source in ("ai", "custom") else "custom"


def normalize_copy(raw: dict) -> dict:
    copy = {k: raw.get(k) for k in ("headline_line1", "headline_line2", "subheading", "primary_text", "description", "cta_text", "headline",
                                     "angle", "caption_index", "ai_model", "source")}
    copy["headline_line2"] = copy.get("headline_line2") or ""
    copy["bullets"] = [b for b in (raw.get("bullets") or []) if b][:4]
    copy["headline"] = (copy.get("headline") or f"{copy['headline_line1'] or ''} {copy['headline_line2']}").strip()
    report = rules.check_copy(copy)
    if not report.ok:
        raise UnprocessableError("The ad copy breaks the locked creative rules.", details={"violations": report.violations})
    copy["cta"] = rules.CTA_TO_META_TYPE[copy["cta_text"]]
    copy["source"] = _verified_source(copy)
    if copy["source"] != "ai":
        copy["ai_model"] = None
    copy["note"] = {"ai": "Written by AI — not pre-approved copy.", "custom": "Edited or custom copy — not one of the pre-approved captions.",
                    "locked_caption_fallback": "Approved locked caption (AI generation was not available)."}.get(copy["source"])
    copy["guardrails"] = report.as_dict()
    return copy


def destination_of(draft: AdsStudioDraft) -> dict:
    return (draft.brief or {}).get("destination") or {"type": "website", "url": rules.DEFAULT_DESTINATION_URL, "number": None}


def lead_form_of(draft: AdsStudioDraft) -> dict | None:
    dest = destination_of(draft)
    return dest.get("lead_form") if dest.get("type") == "lead_form" else None


def _rebuild_payload(draft: AdsStudioDraft, settings: Settings) -> None:
    dest = destination_of(draft)
    spec = lead_form_of(draft)
    if spec is not None and not spec.get("privacy_policy_url") and settings.meta_ads_lead_form_privacy_url:
        spec = {**spec, "privacy_policy_url": settings.meta_ads_lead_form_privacy_url}
    draft.payload = payload_builder.build(brief=draft.brief, copy=draft.copy, targeting=draft.targeting, destination=dest,
                                          page_id=settings.meta_ads_page_id, pixel_id=settings.meta_ads_pixel_id,
                                          has_image=draft.image_content_type is not None, platform=draft.platform or "both", lead_form=spec)


def create_draft(db: Session, settings: Settings, *, member_id: str, brief: dict, copy: dict, targeting_in: dict, destination: dict,
                 target_cpa: float | None, platform: str | None = None, campaign_id: str | None = None,
                 lead_form: dict | None = None) -> AdsStudioDraft:
    campaign: Campaign | None = None
    if campaign_id:
        campaign = db.get(Campaign, campaign_id)
        if campaign is None:
            raise UnprocessableError("That campaign does not exist in this workspace.", details={"field": "campaignId"})
    platform = platform or (campaign.platform if campaign is not None else None) or "both"
    brief = dict(brief)
    destination_type = destination.get("type") or brief.pop("destination", None) or "website"
    brief.pop("destination", None)
    brief = adcopy.normalize_brief(brief)
    copy = normalize_copy({**copy, "angle": brief["angle"]})
    try:
        url = payload_builder.normalize_url(destination.get("url"))
    except ValueError as exc:
        raise UnprocessableError(str(exc)) from None
    dest: dict = {"type": destination_type, "url": url, "number": (destination.get("number") or None)}
    if destination_type == "lead_form":
        try:
            dest["lead_form"] = leadform.normalize(lead_form, fallback_privacy_url=None)
        except ValueError as exc:
            raise UnprocessableError(str(exc), details={"field": "leadForm"}) from None
    brief["destination"] = dest
    if targeting_in["age_min"] > targeting_in["age_max"]:
        raise UnprocessableError("Minimum age must not be above maximum age.")
    targeting = tg.resolve(load_datasets(db), **targeting_in)
    draft = AdsStudioDraft(id=f"ads_{secrets.token_hex(8)}", brief=brief, copy=copy, targeting=targeting, mode="dry_run", status="built",
                           guardrails={"max_daily_spend": targeting["daily_budget"], "target_cpa": target_cpa}, platform=platform,
                           campaign_id=campaign.id if campaign is not None else None,
                           result={}, meta_ids={}, created_by_member_id=member_id, error=None)
    _rebuild_payload(draft, settings)
    db.add(draft)
    db.flush()
    if campaign is not None:
        campaign.studio_draft_id = draft.id  # the campaign's newest draft
        db.flush()
    return draft


def delete_draft(db: Session, draft_id: str) -> None:
    draft = get_draft(db, draft_id)
    if draft.mode == "live":
        raise ConflictError("A draft that was published to Meta is kept as a record and cannot be deleted here.")
    db.delete(draft)
    db.flush()


def _ensure_editable(draft: AdsStudioDraft) -> None:
    if draft.mode == "live":
        raise ConflictError("This ad was already published to Meta; its picture can no longer be changed here.")


def set_image(db: Session, settings: Settings, draft_id: str, data: bytes, declared_type: str | None, *, source: str) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    try:
        content_type = images.validate(data, declared_type)
    except images.ImageError as exc:
        raise UnprocessableError(exc.safe_message) from None
    draft.image = data
    draft.image_content_type = content_type
    draft.result = {**(draft.result or {}), "image_source": source, "image_bytes": len(data)}
    _rebuild_payload(draft, settings)
    db.flush()
    return draft


def clear_image(db: Session, settings: Settings, draft_id: str) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    draft.image = None
    draft.image_content_type = None
    draft.result = {k: v for k, v in (draft.result or {}).items() if k not in ("image_source", "image_bytes")}
    _rebuild_payload(draft, settings)
    db.flush()
    return draft


def generate_image(db: Session, settings: Settings, draft_id: str, *, transport=None) -> AdsStudioDraft:
    if settings.ad_studio_image_provider != "pollinations":
        raise StudioNotConfiguredError("Picture generation is off. Set AD_STUDIO_IMAGE_PROVIDER=pollinations in backend/.env, or upload a picture.")
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    try:
        data, content_type = images.generate_pollinations(draft.brief, transport=transport)
    except images.ImageError as exc:
        raise ImageServiceError(exc.safe_message) from None
    return set_image(db, settings, draft_id, data, content_type, source="pollinations")


def image_of(db: Session, draft_id: str) -> tuple[bytes, str]:
    draft = db.scalar(select(AdsStudioDraft).options(undefer(AdsStudioDraft.image)).where(AdsStudioDraft.id == draft_id))
    if draft is None or draft.image is None or draft.image_content_type is None:
        raise NotFoundError("Ad Studio picture", draft_id)
    return draft.image, draft.image_content_type


# ------------------------------------------------------------------------------------------------- live
def _client(settings: Settings, transport) -> MetaStudioClient:
    return MetaStudioClient(meta_config(settings), transport=transport)


def _business_client(db: Session, settings: Settings, business_row, transport, *, lead_form: bool = False) -> MetaStudioClient:
    cfg = meta_config(settings)
    cfg.app_secret = settings.facebook_app_secret.get_secret_value() if settings.facebook_app_secret else None
    if lead_form:
        page = connected_business_page(db, business_row.page_id)
        if not {"pages_manage_ads", "leads_retrieval"} <= set(page.granted_scopes):
            raise business.BusinessAccessError("The selected Page lacks Instant Form permissions.")
        try:
            cfg.page_token = facebook.page_token(TokenCipher.from_settings(settings), page)
        except TokenDecryptError as exc:
            raise business.BusinessAccessError("Reconnect the selected Page before publishing an Instant Form.") from exc
    return MetaStudioClient(cfg, transport=transport)


def _client_for(db: Session, settings: Settings, draft: AdsStudioDraft, transport, *, write: bool = False) -> MetaStudioClient:
    """The token a live draft was published with: the server token, or the Instagram account's."""
    via = (draft.result or {}).get("publish_via") or {}
    if via.get("instagram_account_id"):
        cfg, _ = instagram_meta_config(db, settings, via["instagram_account_id"], ad_account_id=via.get("ad_account_id"), transport=transport)
        return MetaStudioClient(cfg, transport=transport)
    scoped = ads_sync.credentials(db, settings, draft.workspace_id, lock=True, publish=write)
    expected = via.get("facebook_business")
    if expected:
        row = business.connection(db, draft.workspace_id)
        if row is None or expected != {"business_id": row.business_id, "page_id": row.page_id, "ad_account_id": row.ad_account_id}:
            raise business.BusinessAccessError("The draft belongs to a different Facebook asset selection.")
    elif business.connection(db, draft.workspace_id) is not None:
        raise business.BusinessAccessError("This legacy draft was published with a different credential.")
    return _business_client(db, scoped, row, transport) if expected else _client(scoped, transport)


def _publish_preconditions(draft: AdsStudioDraft, settings: Settings, *, page_id: str, via_instagram: bool) -> None:
    """Refuse clearly (409 not_configured / 422) instead of silently publishing something else."""
    platform = draft.platform or "both"
    if via_instagram and platform == "facebook":
        raise UnprocessableError("This is a Facebook-only ad: publish it with the server's Meta settings, not an Instagram account.",
                                 details={"platform": platform})
    if platform in ("facebook", "both") and not page_id:
        raise StudioNotConfiguredError("Facebook placements need the Facebook Page. Add META_ADS_PAGE_ID to backend/.env.",
                                       details={"missing": ["META_ADS_PAGE_ID"]})
    if destination_of(draft).get("type") == "lead_form":
        spec = lead_form_of(draft) or {}
        missing = []
        if not page_id:
            missing.append("META_ADS_PAGE_ID")
        if not (spec.get("privacy_policy_url") or settings.meta_ads_lead_form_privacy_url):
            missing.append("META_ADS_LEAD_FORM_PRIVACY_URL")
        if missing:
            what = {"META_ADS_PAGE_ID": "the Facebook Page (META_ADS_PAGE_ID in backend/.env)",
                    "META_ADS_LEAD_FORM_PRIVACY_URL": "a privacy policy link (on the lead form, or META_ADS_LEAD_FORM_PRIVACY_URL in backend/.env)"}
            raise StudioNotConfiguredError("A lead-form ad needs " + " and ".join(what[m] for m in missing) + ".", details={"missing": missing})


def _business_instagram_actor(db: Session, settings: Settings, draft: AdsStudioDraft, transport) -> str | None:
    """The Instagram identity a Kiosk (business) ad runs as: chosen in the workspace, re-checked live against the
    selected Page. Instagram-only ads need one; Facebook + Instagram ads without one name only the Page."""
    from app.services.facebook.provider import FacebookClient, FacebookError

    platform = draft.platform or "both"
    row = business.connection(db, draft.workspace_id)
    if platform == "facebook":
        return None
    if row is None or not row.instagram_actor_id:
        if platform == "instagram":
            raise business.BusinessAccessError("Choose the Instagram account Kiosk ads run as (Facebook settings) before "
                                               "publishing an Instagram-only ad.")
        return None
    client = FacebookClient(settings, transport=transport)
    try:
        return business.verified_instagram_actor(db, settings, client, draft.workspace_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    finally:
        client.close()


def publish_live(db: Session, settings: Settings, draft_id: str, *, instagram_account_id: str | None = None, transport=None) -> AdsStudioDraft:
    draft = db.scalar(select(AdsStudioDraft).options(undefer(AdsStudioDraft.image)).where(AdsStudioDraft.id == draft_id).with_for_update())
    connection: InstagramConnection | None = None
    facebook_business = None
    if instagram_account_id:
        cfg, connection = instagram_meta_config(db, settings, instagram_account_id, transport=transport)
        cfg_client = MetaStudioClient(cfg, transport=transport)
    else:
        if draft is not None:
            settings = ads_sync.credentials(db, settings, draft.workspace_id, lock=True, publish=True)
            facebook_business = business.connection(db, draft.workspace_id)
        if facebook_business is not None:
            cfg_client = _business_client(db, settings, facebook_business, transport,
                                          lead_form=destination_of(draft).get("type") == "lead_form")
        else:
            cfg_client = _client(settings, transport)
    if draft is None:
        cfg_client.close()
        raise NotFoundError("Ad Studio draft", draft_id)
    if draft.mode == "live":
        cfg_client.close()
        raise ConflictError("This draft was already published to Meta (paused). Use Activate, or build a new draft.")
    if draft.image is None:
        cfg_client.close()
        raise UnprocessableError("Add a picture (upload or generate) before publishing to Meta.")
    instagram_user_id = connection.ig_user_id if connection else None
    try:
        _publish_preconditions(draft, settings, page_id=cfg_client.cfg.page_id, via_instagram=connection is not None)
        if facebook_business is not None:
            instagram_user_id = _business_instagram_actor(db, settings, draft, transport)
    except ApiError:
        cfg_client.close()
        raise
    _rebuild_payload(draft, settings)
    generation = connection.credential_generation if connection is not None else None
    with cfg_client as client:
        outcome = publisher.publish(client, draft.payload, image=draft.image, image_content_type=draft.image_content_type,
                                    unresolved=draft.targeting.get("unresolved_districts") or [],
                                    instagram_user_id=instagram_user_id)
        ad_account = client.account
    draft.mode = "live"
    draft.meta_ids = outcome.meta_ids
    draft.payload = outcome.sent
    result = {**(draft.result or {}), "published_at": _now(), "token_expired": outcome.token_expired}
    if connection is not None:
        # Re-read the credential before recording (the refresh may autoflush: the draft's result is assigned whole below,
        # never mutated in place, so nothing is lost).
        db.refresh(connection, ["credential_generation", "status"])
        if connection.credential_generation != generation or connection.status == IgConnectionStatus.disconnected:
            # The objects exist on Meta (paused); they are recorded, flagged, and never claimed to be undone (X-5).
            result["completed_after_revocation"] = True
        result["publish_via"] = {"instagram_account_id": connection.id, "username": connection.username, "ad_account_id": ad_account}
    draft.result = result
    if facebook_business is not None:
        form_id = outcome.meta_ids.get("lead_form_id")
        if form_id and form_id not in {form["id"] for form in facebook_business.forms}:
            facebook_business.forms = [*facebook_business.forms, {"id": form_id, "name": "Instant Form", "tasks": []}]
        draft.result["publish_via"] = {"facebook_business": {
            "business_id": facebook_business.business_id, "page_id": facebook_business.page_id,
            "ad_account_id": facebook_business.ad_account_id,
        }, "instagram_actor_id": instagram_user_id}
    if outcome.ambiguous:
        _mark_unresolved(draft, "publish", outcome.error or "")
    elif outcome.error:
        draft.status = "failed"
        left = ", ".join(k.replace("_id", "").replace("_", " ") for k in outcome.meta_ids if k != "image_hash")
        draft.error = outcome.error + (f" Already created (paused, no spend) and left in Ads Manager: {left}." if left else "")
    else:
        draft.status = "built"
        draft.error = None
    record_user_change(
        db, category="campaigns", kind="Ad Published", icon="campaign",
        title=("Ad Studio: publish outcome unconfirmed" if outcome.ambiguous else
               "Ad Studio: published to Meta (paused)" if not outcome.error else "Ad Studio: publish failed"),
        summary=(f"Ad Studio draft {draft.id}: Meta did not confirm the last step; check Ads Manager." if outcome.ambiguous else
                 f"Ad Studio draft {draft.id} {'created paused on Meta' if not outcome.error else 'failed to publish'}."),
        target_label=draft.copy.get("headline") or draft.id, target_to="/ads/studio", module="Ads",
        payload={"draftId": draft.id, "metaIds": draft.meta_ids, "status": draft.status, "platform": draft.platform,
                 "destination": destination_of(draft).get("type"), "via": f"@{connection.username}" if connection else "server token"},
        narrative_suffix="Created PAUSED on Meta: nothing spends until someone activates it.")
    db.flush()
    return draft


UNRESOLVED_MESSAGE = ("Meta did not confirm this change ({operation}): it may or may not have been applied. NADIA will not resend it. "
                      "Check the campaign in Meta Ads Manager.")


def _mark_unresolved(draft: AdsStudioDraft, operation: str, detail: str) -> None:
    """An ambiguous Meta write: neither success nor failure. Reconciled by a person (ads safety unit tracks it)."""
    draft.status = "unresolved"
    draft.error = UNRESOLVED_MESSAGE.format(operation=operation)
    draft.result = {**(draft.result or {}), "unresolved": {"operation": operation, "at": _now(), "detail": detail[:200]}}


def _record_unresolved(db: Session, draft: AdsStudioDraft, operation: str) -> None:
    record_user_change(db, category="campaigns", kind="Ad Updated", icon="campaign", title="Ad Studio: Meta change unconfirmed",
                       summary=f"Meta did not confirm the {operation} of Ad Studio draft {draft.id}; check Ads Manager.",
                       target_label=draft.copy.get("headline") or draft.id, target_to="/ads/studio", module="Ads",
                       payload={"draftId": draft.id, "metaIds": draft.meta_ids, "unresolved": operation},
                       narrative_suffix="NADIA will not resend it automatically; check the campaign in Meta Ads Manager.")


def activate(db: Session, settings: Settings, draft_id: str, *, confirm_daily_budget: float, transport=None) -> AdsStudioDraft:
    draft = db.scalar(select(AdsStudioDraft).where(AdsStudioDraft.id == draft_id).with_for_update())
    if draft is None:
        raise NotFoundError("Ad Studio draft", draft_id)
    if draft.mode != "live":
        raise ConflictError("This is a dry run: nothing exists on Meta to activate. Publish it first (paused), then activate.")
    if draft.status == "active":
        raise ConflictError("This ad is already active.")
    if draft.status != "built" or not all(draft.meta_ids.get(k) for k in ("campaign_id", "ad_set_id", "ad_id")):
        raise ConflictError("This draft did not finish publishing, so it cannot be activated.")
    budget = float(draft.targeting.get("daily_budget") or 0)
    if abs(float(confirm_daily_budget) - budget) > 0.005:
        raise UnprocessableError(f"Confirm the daily budget of ₹{budget:g} to activate.", details={"dailyBudget": budget})
    with _client_for(db, settings, draft, transport, write=True) as client:
        try:
            publisher.activate(client, draft.meta_ids)
        except MetaPublishError as exc:
            if exc.ambiguous:  # the ad may be running: recorded as unresolved, never resent, never reported as failed
                _mark_unresolved(draft, "activate", exc.safe_message)
                _record_unresolved(db, draft, "activate")
                db.flush()
                return draft
            draft.error = exc.safe_message
            db.flush()
            raise StudioMetaError(exc.safe_message, details={"tokenExpired": exc.token_expired}) from None
    draft.status = "active"
    draft.error = None
    draft.result = {**(draft.result or {}), "activated_at": _now()}
    record_user_change(
        db, category="campaigns", kind="Ad Activated", icon="campaign", title="Ad Studio: ad activated on Meta",
        summary=f"Ad Studio draft {draft.id} activated with a daily budget of ₹{budget:g}.",
        target_label=draft.copy.get("headline") or draft.id, target_to="/ads/studio", module="Ads",
        payload={"draftId": draft.id, "metaIds": draft.meta_ids, "dailyBudget": budget},
        narrative_suffix="Campaign, ad set and ad were set to ACTIVE on Meta and can now spend.")
    db.flush()
    return draft


def update_business_draft(db: Session, settings: Settings, draft_id: str, *, name: str | None,
                          daily_budget: float | None, pause: bool, transport=None) -> AdsStudioDraft:
    draft = db.scalar(select(AdsStudioDraft).where(AdsStudioDraft.id == draft_id).with_for_update())
    if draft is None:
        raise NotFoundError("Ad Studio draft", draft_id)
    if draft.mode != "live" or draft.status not in ("built", "active") or not (draft.result or {}).get("publish_via", {}).get("facebook_business"):
        raise ConflictError("Only completed Facebook business drafts can be edited here.")
    if not (name or daily_budget is not None or pause):
        raise UnprocessableError("Choose a campaign name, budget or pause action.")
    if daily_budget is not None and float(draft.guardrails.get("max_daily_spend") or 0) < daily_budget:
        raise UnprocessableError("The budget exceeds this draft's daily spend guardrail.")
    if sum((bool(name), daily_budget is not None, pause)) != 1:
        raise UnprocessableError("Submit one campaign change at a time.")
    try:
        with _client_for(db, settings, draft, transport, write=True) as client:
            if pause:
                client.set_status(draft.meta_ids["campaign_id"], "PAUSED")
                draft.status = "built"
            elif name:
                client.update_object(draft.meta_ids["campaign_id"], {"name": name})
                draft.result = {**draft.result, "campaign_name": name}
            else:
                if client.account_currency() != "INR":
                    raise UnprocessableError("NADIA supports budget changes only for INR ad accounts.")
                client.update_object(draft.meta_ids["ad_set_id"], {"daily_budget": round(daily_budget * 100)})
                draft.targeting = {**draft.targeting, "daily_budget": daily_budget}
    except MetaPublishError as exc:
        if exc.ambiguous:
            _mark_unresolved(draft, "pause" if pause else "rename" if name else "budget", exc.safe_message)
            _record_unresolved(db, draft, "pause" if pause else "rename" if name else "budget")
            db.flush()
            return draft
        raise StudioMetaError(exc.safe_message, details={"tokenExpired": exc.token_expired}) from None
    record_user_change(db, category="campaigns", kind="Ad Updated", icon="campaign", title="Ad Studio: Meta campaign updated",
                       summary=f"Updated Meta draft {draft.id}.", target_label=draft.id, target_to="/ads/studio",
                       module="Ads", payload={"draftId": draft.id, "paused": pause, "dailyBudget": daily_budget, "name": name})
    db.flush()
    return draft


def insights(db: Session, settings: Settings, draft_id: str, *, transport=None) -> dict:
    draft = get_draft(db, draft_id)
    guardrails = {"max_daily_spend": draft.guardrails.get("max_daily_spend"), "target_cpa": draft.guardrails.get("target_cpa")}
    base = {"draft_id": draft.id, "mode": draft.mode, "guardrails": guardrails, "metrics": None, "advice": [], "fetched_at": None, "source": "none"}
    if draft.mode != "live" or not draft.meta_ids.get("campaign_id"):
        return {**base, "available": False,
                "note": "No results: this ad was not published to Meta (dry run), so there are no real numbers. "
                        "NADIA does not show example numbers."}
    try:
        with _client_for(db, settings, draft, transport) as client:
            row = client.campaign_insights(draft.meta_ids["campaign_id"])
    except MetaPublishError as exc:
        raise StudioMetaError(exc.safe_message, details={"tokenExpired": exc.token_expired}) from None
    metrics = parse_insights(row)
    advice = optimizer.explain(optimizer.evaluate(metrics, guardrails))
    note = "Pulled directly from your ad on Facebook." if row else "Meta has no results for this ad yet (it may be paused or just started)."
    return {**base, "available": True, "source": "live", "metrics": metrics, "advice": advice, "fetched_at": _now(), "note": note + " " + UNTESTED_LIVE_NOTE}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
