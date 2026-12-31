"""Live publish + activation (port of AdMarketer ``campaign_builder.build_campaign`` live branch and ``activate``).

Everything is created PAUSED. If a step fails, the ids already created are kept and returned so the person can find
(and delete) the paused leftovers in Ads Manager — nothing spends money while paused.
"""

from __future__ import annotations

import copy as _copy
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import formats, targeting as tg
from .meta import MetaPublishError, MetaStudioClient


@dataclass
class PublishOutcome:
    meta_ids: dict = field(default_factory=dict)  # lead_form_id, campaign_id, ad_set_id, image_hash, creative_id, ad_id
    sent: dict = field(default_factory=dict)  # the exact bodies sent (placeholders replaced)
    error: str | None = None
    token_expired: bool = False
    ambiguous: bool = False  # the last write was sent but never confirmed (see MetaPublishError.ambiguous)
    failed_step: str | None = None  # meta_ids key of the step that failed or whose answer never arrived


def _resolve_unresolved(client: MetaStudioClient, ad_set: dict, unresolved: list[str]) -> None:
    geo = ad_set["targeting"].setdefault("geo_locations", {})
    if not unresolved:
        return
    cities, missing = [], []
    for name in unresolved:
        match = client.search_district(name, tg.DISTRICT_STATE_HINTS.get(name.title()))
        if match and match.get("key"):
            cities.append({"key": match["key"], "radius": tg.SEARCH_RADIUS_KM, "distance_unit": "kilometer"})
        else:
            missing.append(name)
    if missing:
        raise MetaPublishError(f"Could not resolve these districts to Meta locations: {', '.join(missing)}. Check the spelling or remove them.")
    geo["cities"] = cities
    geo.pop("countries", None)


def _resolve_states(client: MetaStudioClient, ad_set: dict, states: list[str]) -> None:
    """Whole states → ``geo_locations.regions`` (``[{"key": ...}]``, Meta basic targeting:
    https://developers.facebook.com/docs/marketing-api/audiences/reference/basic-targeting#location). Fail closed: a state
    Meta's search does not return blocks the publish before anything is created; it is never dropped silently."""
    if not states:
        return
    geo = ad_set["targeting"].setdefault("geo_locations", {})
    regions, missing = [], []
    for state in states:
        match = client.search_region(state)
        if match and match.get("key"):
            regions.append({"key": str(match["key"])})
        else:
            missing.append(state)
    if missing:
        raise MetaPublishError(f"Could not find these states on Meta: {', '.join(missing)}. Nothing was published. Remove them, or pick "
                               "districts inside them instead.")
    geo["regions"] = regions
    geo.pop("countries", None)


def localize_schedule(client: MetaStudioClient, ad_set: dict) -> str | None:
    """P1-7: send ``start_time`` / ``end_time`` in the ad account's timezone (same instant, account-local offset). When
    the timezone cannot be read the stored offset is kept: the instant Meta receives is the same either way."""
    if not (ad_set.get("start_time") or ad_set.get("end_time")):
        return None
    try:
        tz_name = client.account_timezone()
        zone = ZoneInfo(tz_name) if tz_name else None
    except (MetaPublishError, ZoneInfoNotFoundError, ValueError):
        zone, tz_name = None, None
    if zone is None:
        return None
    for key in ("start_time", "end_time"):
        if ad_set.get(key):
            ad_set[key] = datetime.fromisoformat(ad_set[key]).astimezone(zone).isoformat()
    return tz_name


def instagram_only(body: dict, instagram_user_id: str, page_id: str | None) -> None:
    """Turn the payload into an Instagram ad: the creative names the Instagram account (``instagram_user_id``) and the ad
    set runs only on Instagram placements. Meta's Instagram ads guide asks for a Facebook Page as well; without
    META_ADS_PAGE_ID the Page is left out, which Meta may reject (not verified against real Meta)."""
    for spec in _specs(body):
        spec["instagram_user_id"] = instagram_user_id
        if page_id:
            spec["page_id"] = page_id
        else:
            spec.pop("page_id", None)
    targeting = body["ad_set"]["targeting"]
    targeting["publisher_platforms"] = ["instagram"]
    for key in ("facebook_positions", "messenger_positions", "audience_network_positions"):
        targeting.pop(key, None)


def _specs(body: dict) -> list[dict]:
    """Every creative's ``object_story_spec``: ad 1's, then the extra ads' (several ads, one budget)."""
    return [body["ad_creative"]["object_story_spec"], *(a["ad_creative"]["object_story_spec"] for a in body.get("ads") or [])]


def platform_of(body: dict) -> str:
    platforms = body["ad_set"]["targeting"].get("publisher_platforms") or ["facebook", "instagram"]
    if platforms == ["facebook"]:
        return "facebook"
    if platforms == ["instagram"]:
        return "instagram"
    return "both"


def tag_names(body: dict, ref: str | None) -> None:
    """Embed the operation reference in every created object's name, so reconciliation can find an object whose create
    answer never arrived (lookup under its parent by name). Visible in Ads Manager as ``… [N…]``."""
    if not ref:
        return
    for part in (body, *(body.get("ads") or [])):
        for key in ("campaign", "ad_set", "ad_creative", "ad"):
            if isinstance(part.get(key), dict) and part[key].get("name"):
                part[key]["name"] = f"{part[key]['name']} [{ref}]"[:400]


def publish(client: MetaStudioClient, payload: dict, *, image: bytes | None, image_content_type: str | None, unresolved: list[str],
            instagram_user_id: str | None = None, ref: str | None = None,
            extra_images: dict[int, tuple[bytes, str]] | None = None, states: list[str] | None = None,
            media_refs: dict[str, str] | None = None) -> PublishOutcome:
    """Create everything PAUSED. The payload's ``publisher_platforms`` decide the platform: Instagram-only with a connected
    Instagram account takes the existing Instagram-only path; Both with an account names it on the creative too."""
    out = PublishOutcome()
    body = _copy.deepcopy(payload)
    tag_names(body, ref)
    if instagram_user_id:
        if platform_of(body) == "instagram":
            instagram_only(body, instagram_user_id, client.cfg.page_id)
        else:
            for spec in _specs(body):
                spec["instagram_user_id"] = instagram_user_id
    lead_form = body.pop("lead_form", None)
    try:
        # Resolve districts first: a typo must not leave a stray paused campaign behind.
        _resolve_unresolved(client, body["ad_set"], unresolved)
        _resolve_states(client, body["ad_set"], list(states or []))
        if not body["ad_set"]["targeting"].get("geo_locations"):
            raise MetaPublishError("No targetable locations: choose at least one state, district or village.")
        localize_schedule(client, body["ad_set"])

        if lead_form is not None:
            # The Instant Form lives on the Page; created first so a missing Page permission leaves no paused campaign.
            page_id = client.cfg.page_id
            form_body = {k: v for k, v in lead_form.items() if k != "page_id"}
            out.failed_step = "lead_form_id"
            out.meta_ids["lead_form_id"] = client.create_lead_form(page_id, form_body)
            lead_form = {**form_body, "page_id": page_id}
            body["ad_set"]["promoted_object"] = {"page_id": page_id}
            for spec in _specs(body):
                formats.set_lead_form(spec, out.meta_ids["lead_form_id"])

        out.failed_step = "campaign_id"
        out.meta_ids["campaign_id"] = client.create("campaigns", body["campaign"])
        body["ad_set"]["campaign_id"] = out.meta_ids["campaign_id"]
        out.failed_step = "ad_set_id"
        out.meta_ids["ad_set_id"] = client.create("adsets", body["ad_set"])

        _ad1_media(client, body, out, image, image_content_type, media_refs or {})
        if client.cfg.page_id:
            body["ad_creative"]["object_story_spec"]["page_id"] = client.cfg.page_id
        out.failed_step = "creative_id"
        out.meta_ids["creative_id"] = client.create("adcreatives", body["ad_creative"])

        body["ad"]["adset_id"] = out.meta_ids["ad_set_id"]
        body["ad"]["creative"] = {"creative_id": out.meta_ids["creative_id"]}
        out.failed_step = "ad_id"
        out.meta_ids["ad_id"] = client.create("ads", body["ad"])
        _create_extra_ads(client, body, out, extra_images or {}, ad_set_id=out.meta_ids["ad_set_id"], media_refs=media_refs or {})
        out.failed_step = None
    except MetaPublishError as exc:
        out.error = exc.safe_message
        out.token_expired = exc.token_expired
        out.ambiguous = exc.ambiguous
    body.pop("ad_image", None)
    if lead_form is not None:
        body["lead_form"] = lead_form
    out.sent = body
    return out


def _fill(spec_holder: dict, refs: dict[str, str]) -> None:
    """Replace the video / carousel media placeholders of one creative with the refs uploaded before anything was created."""
    try:
        spec_holder["object_story_spec"] = formats.fill_media(spec_holder["object_story_spec"], refs)
    except KeyError as exc:
        raise MetaPublishError(f"A video or picture was not uploaded to Meta ({exc.args[0]}); nothing more was sent.") from None


def _ad1_media(client: MetaStudioClient, body: dict, out: PublishOutcome, image: bytes | None, image_content_type: str | None,
               refs: dict[str, str]) -> None:
    """Ad 1's media: a single picture (uploaded here, or the hash "Preview on Meta" already uploaded) or the video / carousel
    refs uploaded before publishing started."""
    spec = body["ad_creative"]["object_story_spec"]
    if formats.placeholders_in(spec):
        _fill(body["ad_creative"], refs)
        return
    link_data = spec["link_data"]
    if image:
        out.failed_step = "image_hash"
        out.meta_ids["image_hash"] = refs.get("1:image") or client.upload_image(image, image_content_type or "image/jpeg")
        link_data["image_hash"] = out.meta_ids["image_hash"]
    else:
        link_data.pop("image_hash", None)


def _create_extra_ads(client: MetaStudioClient, body: dict, out: PublishOutcome, extra_images: dict[int, tuple[bytes, str]], *,
                      ad_set_id: str, media_refs: dict[str, str] | None = None) -> None:
    """Ads 2–4 of a multi-ad draft, each PAUSED in the same ad set (so under the same budget). An extra ad without its
    own picture reuses ad 1's uploaded image hash. Steps are named ``image_hash_N`` / ``creative_id_N`` / ``ad_id_N``."""
    page_id = client.cfg.page_id
    for extra in body.get("ads") or []:
        position = int(extra["position"])
        refs = media_refs or {}
        if formats.placeholders_in(extra["ad_creative"]["object_story_spec"]):
            _fill(extra["ad_creative"], refs)
            link_data = {}
        else:
            link_data = extra["ad_creative"]["object_story_spec"]["link_data"]
        if not link_data:
            pass
        elif position in extra_images:
            data, content_type = extra_images[position]
            out.failed_step = f"image_hash_{position}"
            out.meta_ids[f"image_hash_{position}"] = refs.get(f"{position}:image") or client.upload_image(data, content_type or "image/jpeg")
            link_data["image_hash"] = out.meta_ids[f"image_hash_{position}"]
            extra["image"] = "own"
        elif out.meta_ids.get("image_hash"):
            link_data["image_hash"] = out.meta_ids["image_hash"]
            extra["image"] = "ad 1"
        else:
            link_data.pop("image_hash", None)
        if page_id:
            extra["ad_creative"]["object_story_spec"]["page_id"] = page_id
        out.failed_step = f"creative_id_{position}"
        out.meta_ids[f"creative_id_{position}"] = client.create("adcreatives", extra["ad_creative"])
        extra["ad"]["adset_id"] = ad_set_id
        extra["ad"]["creative"] = {"creative_id": out.meta_ids[f"creative_id_{position}"]}
        out.failed_step = f"ad_id_{position}"
        out.meta_ids[f"ad_id_{position}"] = client.create("ads", extra["ad"])


EXISTING_AD_SET_FIELDS = ("id,name,campaign_id,status,effective_status,daily_budget,lifetime_budget,budget_remaining,end_time,"
                          "optimization_goal,billing_event,bid_strategy,destination_type,promoted_object,targeting")


def publish_existing(client: MetaStudioClient, payload: dict, *, image: bytes | None, image_content_type: str | None,
                     ref: str | None = None, instagram_user_id: str | None = None,
                     extra_images: dict[int, tuple[bytes, str]] | None = None, media_refs: dict[str, str] | None = None) -> PublishOutcome:
    """Add ads to an existing ad set: (image) → creative → ad for each, all PAUSED, ``adset_id`` the existing ad set. No
    campaign or ad set is created or changed (no request to either is ever built here)."""
    out = PublishOutcome()
    body = _copy.deepcopy(payload)
    tag_names(body, ref)
    if instagram_user_id:
        for spec in _specs(body):
            spec["instagram_user_id"] = instagram_user_id
    ad_set_id = str(body["ad"]["adset_id"])
    try:
        _ad1_media(client, body, out, image, image_content_type, media_refs or {})
        if client.cfg.page_id:
            body["ad_creative"]["object_story_spec"]["page_id"] = client.cfg.page_id
        out.failed_step = "creative_id"
        out.meta_ids["creative_id"] = client.create("adcreatives", body["ad_creative"])
        body["ad"]["creative"] = {"creative_id": out.meta_ids["creative_id"]}
        out.failed_step = "ad_id"
        out.meta_ids["ad_id"] = client.create("ads", body["ad"])
        _create_extra_ads(client, body, out, extra_images or {}, ad_set_id=ad_set_id, media_refs=media_refs or {})
        out.failed_step = None
    except MetaPublishError as exc:
        out.error = exc.safe_message
        out.token_expired = exc.token_expired
        out.ambiguous = exc.ambiguous
    body.pop("ad_image", None)
    out.sent = body
    return out


def activate(client: MetaStudioClient, meta_ids: dict) -> list[str]:
    """Flip campaign → ad set → ad to ACTIVE. Only ever called from an explicit, confirmed request."""
    done = []
    for key in ("campaign_id", "ad_set_id", "ad_id"):
        client.set_status(meta_ids[key], "ACTIVE")
        done.append(key)
    return done
