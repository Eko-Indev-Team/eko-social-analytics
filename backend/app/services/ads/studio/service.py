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

import math
import secrets
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.core.config import Settings
from app.core.tenancy import active_workspace
from app.core.errors import ApiError, ConflictError, NotFoundError, UnprocessableError
from app.models import AdsReferenceDataset, AdsStudioAdImage, AdsStudioDraft, Campaign, InstagramConnection, InstagramToken, TeamMember
from app.models.enums import IgConnectionStatus
from app.services.ads import sync as ads_sync
from app.services.facebook import business, connections as facebook
from app.services.facebook.queries import connected_business_page
from app.services.instagram.crypto import TokenCipher, TokenDecryptError

from . import adcopy, audience, formats, images, leadform, media as media_store, multi, optimizer, payload as payload_builder, publish as publish_mod, rules, targeting as tg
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
        raise StudioNotConfiguredError("Live publishing is not configured for this workspace: connect a Facebook business, select a Page "
                                       "and an ad account that grants ADVERTISE or MANAGE (missing: " + ", ".join(missing) + ").",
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
    publish), else the ad account selected for the workspace in Facebook settings, else META_ADS_PUBLISH_ACCOUNT_ID only for
    the workspace that owns the server credential (B7), each if the token may use it, else the only ad account it has."""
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
        identity = business.ad_identity(db, connection.workspace_id)
        chosen = (identity["ad_account_id"] if identity else "").removeprefix("act_")
        # B7: the env publish account never applies to a workspace that uses its own Facebook business connection.
        legacy = (settings.meta_ads_publish_account_id or "").removeprefix("act_") \
            if identity is None and ads_sync.owns_ads(db, settings, connection.workspace_id) else ""
        wanted = next((a for a in (chosen, legacy) if a and a in accounts), "")
        if wanted:
            account = wanted
        elif len(accounts) == 1:
            account = accounts[0]
        elif not accounts:
            raise StudioNotConfiguredError(f"@{connection.username} was connected without an ad account. Reconnect it and select "
                                           "the ad account in Meta's login window.")
        else:
            raise StudioNotConfiguredError(f"@{connection.username} can use {len(accounts)} ad accounts. An admin selects the one "
                                           "Ad Studio should use in Facebook settings (connect the Facebook business and choose "
                                           "the ad account).", details={"adAccountChoiceRequired": True})
    # B7: the workspace's own selected Page; the server META_ADS_PAGE_ID only for the workspace that owns the server credential.
    identity = business.ad_identity(db, connection.workspace_id)
    page = identity["page_id"] if identity else (settings.meta_ads_page_id or "" if ads_sync.owns_ads(db, settings, connection.workspace_id)
                                                 else "")
    return MetaConfig(token=token, api_version=settings.meta_ads_api_version, account_id=account, page_id=page,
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


def list_drafts(db: Session, limit: int = 50, *, platform: str | None = None, campaign_id: str | None = None,
                meta_ad_id: str | None = None) -> list[AdsStudioDraft]:
    """``platform`` facebook / instagram also match 'both' drafts (same rule as campaigns). ``meta_ad_id`` finds the
    draft that published a given Meta ad (the Ads table's controls, P1-6); tenant filtering is the session's."""
    query = select(AdsStudioDraft).order_by(AdsStudioDraft.created_at.desc(), AdsStudioDraft.id).limit(limit)
    if platform in PLATFORM_FILTERS:
        query = query.where(AdsStudioDraft.platform.in_(PLATFORM_FILTERS[platform]))
    if campaign_id:
        query = query.where(AdsStudioDraft.campaign_id == campaign_id)
    if meta_ad_id:
        from sqlalchemy import or_

        query = query.where(or_(*(AdsStudioDraft.meta_ids[k].astext == meta_ad_id for k in multi.all_ad_keys())))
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
    try:
        fmt = formats.normalize(raw)
    except formats.FormatError as exc:
        raise UnprocessableError(str(exc), details={"field": "format"}) from None
    if fmt["format"] != "image":  # single-picture copy keeps exactly its earlier shape
        copy.update(fmt)
    report = rules.check_copy(copy)
    card_violations = formats.violations(copy)
    if not report.ok or card_violations:
        raise UnprocessableError("The ad copy breaks the locked creative rules.", details={"violations": report.violations + card_violations})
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


def _rebuild_payload(draft: AdsStudioDraft, settings: Settings, db: Session | None = None) -> None:
    """Rebuild the reviewable payload. With ``db`` (drafting and preview), it also names the workspace's chosen Instagram
    identity; the publish path passes no ``db`` and adds the identity it verified live itself."""
    dest = destination_of(draft)
    spec = lead_form_of(draft)
    if spec is not None and not spec.get("privacy_policy_url") and settings.meta_ads_lead_form_privacy_url:
        spec = {**spec, "privacy_policy_url": settings.meta_ads_lead_form_privacy_url}
    extras = multi.extra_ads(draft)
    extra_images = {a["position"] for a in extras if a.get("has_image") and formats.format_of(a) == "image"}
    target = multi.target_of(draft)
    # Ad 1's single picture counts only while ad 1 is a single-picture ad (a video / carousel ad keeps it unused).
    has_image = draft.image_content_type is not None and formats.format_of(draft.copy) == "image"
    if target is not None:
        draft.payload = payload_builder.build_existing(brief=draft.brief, copy=draft.copy, destination=dest, page_id=settings.meta_ads_page_id,
                                                       has_image=has_image, target=target,
                                                       extra_ads=extras, extra_images=extra_images)
    else:
        draft.payload = payload_builder.build(brief=draft.brief, copy=draft.copy, targeting=draft.targeting, destination=dest,
                                              page_id=settings.meta_ads_page_id, pixel_id=settings.meta_ads_pixel_id,
                                              has_image=has_image, platform=draft.platform or "both", lead_form=spec,
                                              extra_ads=extras or None, extra_images=extra_images)
    # ADS-OAUTH-4: the preview names the workspace's chosen Instagram identity exactly as publish will (publish re-checks
    # it live against the selected Page and refuses if it is no longer linked).
    workspace_id = (draft.workspace_id or active_workspace(db)) if db is not None else None
    identity = business.ad_identity(db, workspace_id) if db is not None and workspace_id else None
    actor = identity["instagram_actor_id"] if identity and identity["page_id"] == settings.meta_ads_page_id else None
    if actor and (draft.platform or "both") != "facebook" and "ad_creative" in (draft.payload or {}):
        if (draft.platform or "both") == "instagram" and target is None:
            publish_mod.instagram_only(draft.payload, actor, settings.meta_ads_page_id)
        else:
            for spec_ in publish_mod._specs(draft.payload):
                spec_["instagram_user_id"] = actor


DELIVERY_KEYS = ("facebook_positions", "instagram_positions", "start_time", "end_time", "budget_type", "lifetime_budget", "bid_strategy",
                 "bid_amount", "budget_level", "detailed_targeting")


def delivery_settings(targeting_in: dict) -> dict:
    """Pop the P1-7/8/9 delivery settings off the validated input (schema ``TargetingIn``) into JSON-safe values. For a
    lifetime budget, ``daily_equivalent`` is the lifetime amount spread over the run window's days (rounded up to the paisa),
    so every daily spending guard (P0-3, M-27, the workspace limit) applies to it unchanged (AC-P1-8b)."""
    out = {k: targeting_in.pop(k, None) for k in DELIVERY_KEYS}
    start, end = out["start_time"], out["end_time"]
    out["start_time"] = start.isoformat() if start is not None else None
    out["end_time"] = end.isoformat() if end is not None else None
    out["budget_type"] = out["budget_type"] or "daily"
    out["bid_strategy"] = out["bid_strategy"] or "LOWEST_COST_WITHOUT_CAP"
    out["budget_level"] = out["budget_level"] or "ad_set"
    out["daily_equivalent"] = None
    if out["budget_type"] == "lifetime":
        seconds = (end - (start or datetime.now(timezone.utc))).total_seconds()
        days = max(1, math.ceil(seconds / 86_400))
        out["run_days"] = days
        out["daily_equivalent"] = math.ceil(float(out["lifetime_budget"]) * 100 / days) / 100
    return out


def chosen_ad_account(db: Session, workspace_id: str, requested: str | None) -> str | None:
    """P1-24: the ad account a new draft uses. None = the workspace default (decided at publish, as before)."""
    if not requested:
        return None
    row = business.connection(db, workspace_id)
    if row is None:
        raise UnprocessableError("Choosing an ad account needs the Facebook business connection.", details={"field": "adAccountId"})
    return business.resolve_ad_account(db, row, requested)


FORMAT_KEYS = ("format", "cards", "multi_share_optimized", "end_card")


def normalize_extra_ads(raw: list[dict] | None, *, angle: str, previous: list[dict] | None = None) -> list[dict]:
    """Ads 2–4 of a multi-ad draft: each checked against the same locked creative rules as ad 1. Positions are 2, 3, 4 in
    order; a picture already uploaded for a position is kept (``has_image``)."""
    raw = list(raw or [])
    if len(raw) > multi.MAX_EXTRA:
        raise UnprocessableError(f"A draft holds at most {multi.MAX_ADS} ads (ad 1 and {multi.MAX_EXTRA} more).",
                                 details={"field": "extraAds", "max": multi.MAX_EXTRA})
    had = {a.get("position"): bool(a.get("has_image")) for a in previous or []}
    before = {a.get("position"): a for a in previous or []}
    out = []
    for index, item in enumerate(raw):
        position = multi.EXTRA_POSITIONS[index]
        if item.get("format") is None and position in before:
            # Copy edits that do not name a format keep the ad's format and cards (they are changed with set_format).
            item = {**item, **{k: before[position][k] for k in FORMAT_KEYS if k in before[position]}}
        try:
            copy = normalize_copy({**item, "angle": angle})
        except UnprocessableError as exc:
            raise UnprocessableError(f"Ad {position}: {exc.message}", details={**(exc.details or {}), "position": position}) from None
        out.append({**copy, "position": position, "has_image": had.get(position, False)})
    return out


def create_draft(db: Session, settings: Settings, *, member_id: str, brief: dict, copy: dict, targeting_in: dict, destination: dict,
                 target_cpa: float | None, platform: str | None = None, campaign_id: str | None = None,
                 lead_form: dict | None = None, ad_account_id: str | None = None, extra_ads: list[dict] | None = None) -> AdsStudioDraft:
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
    if extra_ads:
        copy["extra_ads"] = normalize_extra_ads(extra_ads, angle=brief["angle"])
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
    targeting_in = dict(targeting_in)
    extras = delivery_settings(targeting_in)
    if extras["budget_type"] == "lifetime":
        targeting_in["daily_budget"] = extras["daily_equivalent"]
    try:
        targeting = tg.resolve(load_datasets(db), **targeting_in)
    except ValueError as exc:  # an unknown state name: refused, never dropped
        raise UnprocessableError(str(exc), details={"field": "states"}) from None
    targeting.update({k: v for k, v in extras.items() if k != "daily_equivalent"})
    audience.apply(targeting)
    draft = AdsStudioDraft(id=f"ads_{secrets.token_hex(8)}", brief=brief, copy=copy, targeting=targeting, mode="dry_run", status="built",
                           guardrails={"max_daily_spend": targeting["daily_budget"], "target_cpa": target_cpa}, platform=platform,
                           campaign_id=campaign.id if campaign is not None else None,
                           result={}, meta_ids={}, created_by_member_id=member_id, error=None, ad_account_id=ad_account_id)
    _rebuild_payload(draft, settings, db)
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
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def clear_image(db: Session, settings: Settings, draft_id: str) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    draft.image = None
    draft.image_content_type = None
    draft.result = {k: v for k, v in (draft.result or {}).items() if k not in ("image_source", "image_bytes")}
    _rebuild_payload(draft, settings, db)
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


# ------------------------------------------------------------------------------------- several ads, one budget
def set_extra_ads(db: Session, settings: Settings, draft_id: str, ads: list[dict]) -> AdsStudioDraft:
    """Replace ads 2–4 of a dry-run draft (copy only; pictures stay by position, a removed position's picture is deleted)."""
    draft = get_draft(db, draft_id)
    if draft.mode == "live":
        raise ConflictError("This draft was already published to Meta; its ads can no longer be changed here.")
    extras = normalize_extra_ads(ads, angle=(draft.brief or {}).get("angle") or "general_opportunity", previous=multi.extra_ads(draft))
    kept = {a["position"] for a in extras}
    for row in db.scalars(select(AdsStudioAdImage).where(AdsStudioAdImage.draft_id == draft.id)):
        if row.position not in kept:
            db.delete(row)
    if multi.is_existing(draft):
        _check_existing_count(draft, 1 + len(extras))
    draft.copy = {**(draft.copy or {}), "extra_ads": extras}
    refresh_media(db, draft)
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def _check_existing_count(draft: AdsStudioDraft, new_ads: int) -> None:
    from . import existing

    target = multi.target_of(draft) or {}
    target = {**target, **existing.counts(int(target.get("active_ads") or 0), new_ads)}
    draft.brief = {**(draft.brief or {}), "target": target}


def _extra_position(draft: AdsStudioDraft, position: int) -> dict:
    extra = next((a for a in multi.extra_ads(draft) if a["position"] == position), None)
    if extra is None:
        raise NotFoundError("Ad of this draft", str(position))
    return extra


def _mark_extra_image(draft: AdsStudioDraft, position: int, has_image: bool) -> None:
    extras = [{**a, "has_image": has_image} if a["position"] == position else a for a in multi.extra_ads(draft)]
    draft.copy = {**(draft.copy or {}), "extra_ads": extras}


def set_ad_image(db: Session, settings: Settings, draft_id: str, position: int, data: bytes, declared_type: str | None) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    _extra_position(draft, position)
    try:
        content_type = images.validate(data, declared_type)
    except images.ImageError as exc:
        raise UnprocessableError(exc.safe_message) from None
    row = db.scalar(select(AdsStudioAdImage).where(AdsStudioAdImage.draft_id == draft.id, AdsStudioAdImage.position == position))
    if row is None:
        row = AdsStudioAdImage(draft_id=draft.id, position=position, image=data, image_content_type=content_type)
        db.add(row)
    else:
        row.image, row.image_content_type = data, content_type
    _mark_extra_image(draft, position, True)
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def clear_ad_image(db: Session, settings: Settings, draft_id: str, position: int) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    _extra_position(draft, position)
    row = db.scalar(select(AdsStudioAdImage).where(AdsStudioAdImage.draft_id == draft.id, AdsStudioAdImage.position == position))
    if row is not None:
        db.delete(row)
    _mark_extra_image(draft, position, False)
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def ad_image_of(db: Session, draft_id: str, position: int) -> tuple[bytes, str]:
    row = db.scalar(select(AdsStudioAdImage).options(undefer(AdsStudioAdImage.image))
                    .where(AdsStudioAdImage.draft_id == draft_id, AdsStudioAdImage.position == position))
    if row is None:
        raise NotFoundError("Ad Studio picture", f"{draft_id}/{position}")
    return row.image, row.image_content_type


def extra_images_of(db: Session, draft: AdsStudioDraft) -> dict[int, tuple[bytes, str]]:
    wanted = {a["position"] for a in multi.extra_ads(draft) if a.get("has_image")}
    if not wanted:
        return {}
    rows = db.scalars(select(AdsStudioAdImage).options(undefer(AdsStudioAdImage.image))
                      .where(AdsStudioAdImage.draft_id == draft.id, AdsStudioAdImage.position.in_(wanted)))
    return {r.position: (r.image, r.image_content_type) for r in rows}


def image_of(db: Session, draft_id: str) -> tuple[bytes, str]:
    draft = db.scalar(select(AdsStudioDraft).options(undefer(AdsStudioDraft.image)).where(AdsStudioDraft.id == draft_id))
    if draft is None or draft.image is None or draft.image_content_type is None:
        raise NotFoundError("Ad Studio picture", draft_id)
    return draft.image, draft.image_content_type


# ------------------------------------------------------------------------------------- video and carousel ads (media)
def ad_copies(draft: AdsStudioDraft) -> list[tuple[int, dict]]:
    """(position, copy) of every ad of the draft: ad 1, then ads 2–4."""
    return [(1, draft.copy or {}), *((int(a["position"]), a) for a in multi.extra_ads(draft))]


def _copy_at(draft: AdsStudioDraft, position: int) -> dict:
    for p, copy in ad_copies(draft):
        if p == position:
            return copy
    raise NotFoundError("Ad of this draft", str(position))


def refresh_media(db: Session, draft: AdsStudioDraft) -> None:
    """Keep media and copy in step: drop files no ad / card / format uses any more, and flag the carousel cards that have
    a video (the payload names a card's ``video_id`` only then)."""
    wanted = {(p, slot) for p, copy in ad_copies(draft) for slot in formats.slots_allowed(copy)}
    media_store.prune(db, draft, wanted)
    ready = media_store.ready_slots(db, draft.id)

    def flagged(position: int, copy: dict) -> dict:
        if formats.format_of(copy) != "carousel":
            return copy
        cards = [{**c, "has_video": (position, formats.card_slot(c["key"], True)) in ready} for c in copy.get("cards") or []]
        return {**copy, "cards": cards}

    new_copy = flagged(1, dict(draft.copy or {}))
    if multi.extra_ads(draft):
        new_copy["extra_ads"] = [flagged(int(a["position"]), a) for a in multi.extra_ads(draft)]
    draft.copy = new_copy


def set_format(db: Session, settings: Settings, draft_id: str, position: int, raw: dict) -> AdsStudioDraft:
    """Choose one ad's format (single image / single video / carousel with its cards). Files of removed cards go."""
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    current = _copy_at(draft, position)
    try:
        fmt = formats.normalize(raw, platform=draft.platform or "both")
    except formats.FormatError as exc:
        raise UnprocessableError(str(exc), details={"field": "format", "position": position}) from None
    found = formats.violations(fmt)
    if found:
        raise UnprocessableError("The ad copy breaks the locked creative rules.", details={"violations": found, "position": position})
    updated = {k: v for k, v in current.items() if k not in ("format", "cards", "multi_share_optimized", "end_card")}
    if fmt["format"] != "image":
        updated.update(fmt)
    if position == 1:
        draft.copy = {**updated, **({"extra_ads": multi.extra_ads(draft)} if multi.extra_ads(draft) else {})}
    else:
        draft.copy = {**(draft.copy or {}), "extra_ads": [updated if a["position"] == position else a for a in multi.extra_ads(draft)]}
    refresh_media(db, draft)
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def put_media_image(db: Session, settings: Settings, draft_id: str, position: int, slot: str, data: bytes,
                    declared_type: str | None) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    media_store.put_image(db, draft, _copy_at(draft, position), position, slot, data, declared_type)
    refresh_media(db, draft)
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def start_media_video(db: Session, draft_id: str, position: int, slot: str, *, size: int, content_type: str):
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    return media_store.start_video(db, draft, _copy_at(draft, position), position, slot, size=size, content_type=content_type)


def put_media_chunk(db: Session, draft_id: str, media_id: str, seq: int, data: bytes):
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    return media_store.put_chunk(db, media_store.get(db, draft.id, media_id), seq, data)


def complete_media_video(db: Session, settings: Settings, draft_id: str, media_id: str) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    media_store.complete_video(db, media_store.get(db, draft.id, media_id))
    refresh_media(db, draft)
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def delete_media(db: Session, settings: Settings, draft_id: str, media_id: str) -> AdsStudioDraft:
    draft = get_draft(db, draft_id)
    _ensure_editable(draft)
    media_store.remove(db, draft.id, media_id)
    refresh_media(db, draft)
    _rebuild_payload(draft, settings, db)
    db.flush()
    return draft


def media_missing(db: Session, draft: AdsStudioDraft) -> list[str]:
    """What each ad still needs before publish (picture, video + thumbnail, every card's picture). Empty = ready."""
    return formats.missing(ad_copies(draft), media_store.ready_slots(db, draft.id), ad1_image=draft.image_content_type is not None,
                           extra_images={a["position"] for a in multi.extra_ads(draft) if a.get("has_image")},
                           platform=draft.platform or "both")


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
    expected = via.get("facebook_business")
    scoped = ads_sync.credentials(db, settings, draft.workspace_id, lock=True, publish=write,
                                  ad_account_id=(expected or {}).get("ad_account_id") or draft.ad_account_id)
    if expected:
        row = business.connection(db, draft.workspace_id)
        # P1-24: same business and Page; the ad account it was published with must still be selected for the workspace.
        if (row is None or (expected.get("business_id"), expected.get("page_id")) != (row.business_id, row.page_id)
                or expected.get("ad_account_id") not in business.ad_account_ids(db, row)):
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
        raise StudioNotConfiguredError("Facebook placements need a Facebook Page: an admin selects one in Facebook settings.",
                                       details={"missing": ["META_ADS_PAGE_ID"]})
    if destination_of(draft).get("type") == "lead_form":
        spec = lead_form_of(draft) or {}
        missing = []
        if not page_id:
            missing.append("META_ADS_PAGE_ID")
        if not (spec.get("privacy_policy_url") or settings.meta_ads_lead_form_privacy_url):
            missing.append("META_ADS_LEAD_FORM_PRIVACY_URL")
        if missing:
            what = {"META_ADS_PAGE_ID": "a Facebook Page (selected in Facebook settings)",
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


def _business_pixel_check(db: Session, settings: Settings, draft: AdsStudioDraft, transport) -> None:
    """ADS-OAUTH-2: an ad set optimised for a Pixel is published only if Meta still lists that Pixel for the workspace's
    ad account (GET act_<id>/adspixels). Lead-form and other Pixel-free ads skip this read."""
    from app.services.facebook.provider import FacebookClient, FacebookError

    pixel = (((draft.payload or {}).get("ad_set") or {}).get("promoted_object") or {}).get("pixel_id")
    if not pixel:
        return
    client = FacebookClient(settings, transport=transport)
    try:
        if business.verified_pixel(db, settings, client, draft.workspace_id) != pixel:
            raise business.BusinessAccessError("The selected Pixel changed. Review the ad again before publishing.")
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    finally:
        client.close()


def publish_live(db: Session, settings: Settings, draft_id: str, *, instagram_account_id: str | None = None, transport=None,
                 idempotency_key: str | None = None, member_id: str | None = None, actor=None) -> AdsStudioDraft:
    """Create Campaign → Ad Set → (image) → Creative → Ad on Meta, all PAUSED, through the operation journal
    (``app.services.ads.controls.publish``)."""
    from app.services.ads import controls

    return controls.publish(db, settings, draft_id, instagram_account_id=instagram_account_id, transport=transport,
                            idempotency_key=idempotency_key, actor=actor or controls.Actor(member_id)).draft


UNRESOLVED_MESSAGE = ("Meta did not confirm this change ({operation}): it may or may not have been applied. NADIA will not resend it. "
                      "Use 'Check with Meta', or ask an Owner or Admin to record what Meta Ads Manager shows.")


def activate(db: Session, settings: Settings, draft_id: str, *, confirm_daily_budget: float, transport=None,
             idempotency_key: str | None = None, member_id: str | None = None, actor=None) -> AdsStudioDraft:
    """Start spending: campaign, ad set and ad to ACTIVE on Meta (journalled, eligibility-checked, budget confirmed)."""
    from app.services.ads import controls

    return controls.set_delivery(db, settings, draft_id, status="active", confirm_daily_budget=confirm_daily_budget, transport=transport,
                                 idempotency_key=idempotency_key, actor=actor or controls.Actor(member_id)).draft


def update_business_draft(db: Session, settings: Settings, draft_id: str, *, name: str | None,
                          daily_budget: float | None, pause: bool, transport=None, idempotency_key: str | None = None,
                          member_id: str | None = None, actor=None, confirm_daily_budget: float | None = None) -> AdsStudioDraft:
    """One change to a published ad: pause (provider-backed), rename or daily budget (journalled)."""
    from app.services.ads import controls

    if not (name or daily_budget is not None or pause):
        raise UnprocessableError("Choose a campaign name, budget or pause action.")
    if sum((bool(name), daily_budget is not None, pause)) != 1:
        raise UnprocessableError("Submit one campaign change at a time.")
    actor = actor or controls.Actor(member_id)
    if pause:
        return controls.set_delivery(db, settings, draft_id, status="paused", transport=transport, idempotency_key=idempotency_key,
                                     actor=actor).draft
    return controls.change_field(db, settings, draft_id, name=name, daily_budget=daily_budget, transport=transport,
                                 idempotency_key=idempotency_key, actor=actor, confirm_daily_budget=confirm_daily_budget).draft


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _today_spend(client: MetaStudioClient, campaign_id: str) -> dict:
    """Today's spend for the daily budget check (M-27): Meta ``date_preset=today`` is a day in the ad account's timezone,
    so the account's ``timezone_name`` is read and the returned row must be for that local date. Anything missing or
    inconsistent → ``unavailable`` with the reason; never a number from another window, never 0 by default."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    out: dict = {"status": "unavailable", "window": "today", "timezone": None, "date": None, "spend": None, "reason": None}
    try:
        tz_name = client.account_timezone()
    except MetaPublishError as exc:
        if exc.token_expired:
            raise
        tz_name = None
    if not tz_name:
        return {**out, "reason": "The ad account's timezone could not be read."}
    try:
        local_today = _utcnow().astimezone(ZoneInfo(tz_name)).date().isoformat()
    except (ZoneInfoNotFoundError, ValueError):
        return {**out, "timezone": tz_name, "reason": "The ad account's timezone is not recognised."}
    out = {**out, "timezone": tz_name, "date": local_today}
    try:
        row = client.campaign_insights(campaign_id, date_preset="today")
    except MetaPublishError as exc:
        if exc.token_expired:
            raise
        return {**out, "reason": "Meta did not answer for today's spend."}
    if not row:
        return {**out, "reason": "Meta has no row for today."}
    if row.get("date_start") != local_today or row.get("date_stop", local_today) != local_today:
        return {**out, "reason": "Meta's row is not for today in the ad account's timezone."}
    try:
        spend = float(row.get("spend"))
    except (TypeError, ValueError):
        return {**out, "reason": "Meta's row has no spend value."}
    return {**out, "status": "ok", "spend": spend}


def insights(db: Session, settings: Settings, draft_id: str, *, transport=None) -> dict:
    draft = get_draft(db, draft_id)
    guardrails = {"max_daily_spend": draft.guardrails.get("max_daily_spend"), "target_cpa": draft.guardrails.get("target_cpa")}
    base = {"draft_id": draft.id, "mode": draft.mode, "guardrails": guardrails, "metrics": None, "advice": [], "fetched_at": None,
            "source": "none", "metrics_status": "none", "metrics_window": None, "captured_at": None, "daily_check": None}
    if draft.mode != "live" or not draft.meta_ids.get("campaign_id"):
        return {**base, "available": False,
                "note": "No results: this ad was not published to Meta (dry run), so there are no real numbers. "
                        "NADIA does not show example numbers."}
    campaign_id = draft.meta_ids["campaign_id"]
    try:
        with _client_for(db, settings, draft, transport) as client:
            row = client.campaign_insights(campaign_id, date_preset="maximum")
            daily = _today_spend(client, campaign_id) if row else None
    except MetaPublishError as exc:
        raise StudioMetaError(exc.safe_message, details={"tokenExpired": exc.token_expired}) from None
    captured = _now()
    metrics = parse_insights(row)
    common = {**base, "available": True, "source": "live", "fetched_at": captured, "captured_at": captured, "metrics_window": "maximum"}
    if metrics is None:  # M-19: no row is "unavailable", never zeros, and no advice is given on it
        return {**common, "metrics_status": "unavailable",
                "note": "Meta has no results for this ad yet (it may be paused or just started), so NADIA shows no numbers and "
                        "gives no advice. " + UNTESTED_LIVE_NOTE}
    if guardrails["max_daily_spend"] is None:
        daily = {**daily, "status": "not_set"}
    elif daily["status"] == "ok":
        daily = {**daily, "status": "over" if daily["spend"] > guardrails["max_daily_spend"] else "within"}
    today = daily["spend"] if daily["status"] in ("over", "within") else None
    advice = optimizer.explain(optimizer.evaluate(metrics, guardrails, today_spend=today))
    return {**common, "metrics_status": "ok", "metrics": metrics, "advice": advice, "daily_check": daily,
            "note": "Pulled directly from your ad on Facebook. Totals are since the ad started; the daily budget check uses "
                    "today's spend in the ad account's timezone. " + UNTESTED_LIVE_NOTE}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
