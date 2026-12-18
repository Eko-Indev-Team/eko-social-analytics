"""Live publish + activation (port of AdMarketer ``campaign_builder.build_campaign`` live branch and ``activate``).

Everything is created PAUSED. If a step fails, the ids already created are kept and returned so the person can find
(and delete) the paused leftovers in Ads Manager — nothing spends money while paused.
"""

from __future__ import annotations

import copy as _copy
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import targeting as tg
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
    spec = body["ad_creative"]["object_story_spec"]
    spec["instagram_user_id"] = instagram_user_id
    if page_id:
        spec["page_id"] = page_id
    else:
        spec.pop("page_id", None)
    targeting = body["ad_set"]["targeting"]
    targeting["publisher_platforms"] = ["instagram"]
    for key in ("facebook_positions", "messenger_positions", "audience_network_positions"):
        targeting.pop(key, None)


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
    for key in ("campaign", "ad_set", "ad_creative", "ad"):
        if isinstance(body.get(key), dict) and body[key].get("name"):
            body[key]["name"] = f"{body[key]['name']} [{ref}]"[:400]


def publish(client: MetaStudioClient, payload: dict, *, image: bytes | None, image_content_type: str | None, unresolved: list[str],
            instagram_user_id: str | None = None, ref: str | None = None) -> PublishOutcome:
    """Create everything PAUSED. The payload's ``publisher_platforms`` decide the platform: Instagram-only with a connected
    Instagram account takes the existing Instagram-only path; Both with an account names it on the creative too."""
    out = PublishOutcome()
    body = _copy.deepcopy(payload)
    tag_names(body, ref)
    if instagram_user_id:
        if platform_of(body) == "instagram":
            instagram_only(body, instagram_user_id, client.cfg.page_id)
        else:
            body["ad_creative"]["object_story_spec"]["instagram_user_id"] = instagram_user_id
    lead_form = body.pop("lead_form", None)
    try:
        # Resolve districts first: a typo must not leave a stray paused campaign behind.
        _resolve_unresolved(client, body["ad_set"], unresolved)
        if not body["ad_set"]["targeting"].get("geo_locations"):
            raise MetaPublishError("No targetable locations: choose at least one district or village.")
        localize_schedule(client, body["ad_set"])

        if lead_form is not None:
            # The Instant Form lives on the Page; created first so a missing Page permission leaves no paused campaign.
            page_id = client.cfg.page_id
            form_body = {k: v for k, v in lead_form.items() if k != "page_id"}
            out.failed_step = "lead_form_id"
            out.meta_ids["lead_form_id"] = client.create_lead_form(page_id, form_body)
            lead_form = {**form_body, "page_id": page_id}
            body["ad_set"]["promoted_object"] = {"page_id": page_id}
            link_cta = body["ad_creative"]["object_story_spec"]["link_data"]["call_to_action"]
            link_cta["value"] = {"lead_gen_form_id": out.meta_ids["lead_form_id"]}

        out.failed_step = "campaign_id"
        out.meta_ids["campaign_id"] = client.create("campaigns", body["campaign"])
        body["ad_set"]["campaign_id"] = out.meta_ids["campaign_id"]
        out.failed_step = "ad_set_id"
        out.meta_ids["ad_set_id"] = client.create("adsets", body["ad_set"])

        link_data = body["ad_creative"]["object_story_spec"]["link_data"]
        if image:
            out.failed_step = "image_hash"
            out.meta_ids["image_hash"] = client.upload_image(image, image_content_type or "image/jpeg")
            link_data["image_hash"] = out.meta_ids["image_hash"]
        else:
            link_data.pop("image_hash", None)
        if client.cfg.page_id:
            body["ad_creative"]["object_story_spec"]["page_id"] = client.cfg.page_id
        out.failed_step = "creative_id"
        out.meta_ids["creative_id"] = client.create("adcreatives", body["ad_creative"])

        body["ad"]["adset_id"] = out.meta_ids["ad_set_id"]
        body["ad"]["creative"] = {"creative_id": out.meta_ids["creative_id"]}
        out.failed_step = "ad_id"
        out.meta_ids["ad_id"] = client.create("ads", body["ad"])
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


def activate(client: MetaStudioClient, meta_ids: dict) -> list[str]:
    """Flip campaign → ad set → ad to ACTIVE. Only ever called from an explicit, confirmed request."""
    done = []
    for key in ("campaign_id", "ad_set_id", "ad_id"):
        client.set_status(meta_ids[key], "ACTIVE")
        done.append(key)
    return done
