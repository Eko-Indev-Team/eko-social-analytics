"""The exact Meta Marketing API request bodies Ad Studio sends (port of AdMarketer ``campaign_builder._dry_run_payload``
merged with its live branch, so a dry run shows what *would* be sent rather than an approximation).

Values only known after Meta answers (campaign id, ad set id, uploaded image hash, creative id, lead form id) are
placeholders in angle brackets. Everything is created ``PAUSED``; activation is a separate, explicit step.

Platform (unified plan): ``facebook`` → ``publisher_platforms=["facebook"]``; ``instagram`` → ``["instagram"]`` (and, when
published with a connected Instagram account, that account on the creative — ``publish.instagram_only``); ``both`` →
``["facebook", "instagram"]``. Destination ``lead_form`` → an Instant Form on the Page (``lead_form`` body), the
leads objective and an on-ad destination.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from . import formats, rules

PLACEHOLDER_CAMPAIGN_ID = "<campaign id from Meta>"
PLACEHOLDER_ADSET_ID = "<ad set id from Meta>"
PLACEHOLDER_IMAGE_HASH = "<image hash from Meta upload>"
PLACEHOLDER_CREATIVE_ID = "<creative id from Meta>"
PUBLISHER_PLATFORMS = {"facebook": ["facebook"], "instagram": ["instagram"], "both": ["facebook", "instagram"]}
# P2-11: Meta takes budgets and bids in the account currency's minor units (its "offset"). Only currencies listed here
# are converted; any other is refused rather than guessed. NADIA budgets are entered in rupees, and publishing an INR
# budget to a non-INR account is refused separately by the eligibility check (``ads/eligibility.py``).
CURRENCY_OFFSETS = {"INR": 100}
BUDGET_CURRENCY = "INR"


def minor_units(amount: float, currency: str = BUDGET_CURRENCY) -> int:
    offset = CURRENCY_OFFSETS.get((currency or "").upper())
    if offset is None:
        raise ValueError(f"NADIA cannot convert budgets to {currency or 'an unknown currency'}: only INR is supported.")
    return int(round(float(amount) * offset))


BUDGET_KEYS = ("daily_budget", "lifetime_budget")


def campaign_budget_fields(targeting: dict, ad_set: dict) -> dict:
    """P1-8 campaign budget optimisation (CBO). Meta: "You can either set budget at the campaign level or at the adset
    level, not both"; with a campaign budget the bid strategy is set on the campaign and "all ad sets share" it, while a
    bid cap or cost cap stays on each ad set as ``bid_amount``. Moves the budget and bid strategy off ``ad_set`` (in place)
    and returns the campaign fields; ``{}`` when the budget stays on the ad set."""
    if (targeting.get("budget_level") or "ad_set") != "campaign":
        return {}
    fields = {key: ad_set.pop(key) for key in BUDGET_KEYS if key in ad_set}
    fields["bid_strategy"] = ad_set.pop("bid_strategy")
    return fields


def delivery_fields(targeting: dict, platforms: list[str]) -> tuple[dict, dict]:
    """(ad set fields, targeting fields) for the P1-7/8/9 delivery settings stored on the draft's targeting."""
    ad_set: dict = {}
    if targeting.get("budget_type") == "lifetime":
        ad_set["lifetime_budget"] = minor_units(targeting["lifetime_budget"])
    else:
        ad_set["daily_budget"] = minor_units(targeting["daily_budget"])
    ad_set["bid_strategy"] = targeting.get("bid_strategy") or "LOWEST_COST_WITHOUT_CAP"
    if targeting.get("bid_amount") is not None and ad_set["bid_strategy"] != "LOWEST_COST_WITHOUT_CAP":
        ad_set["bid_amount"] = minor_units(targeting["bid_amount"])
    for key in ("start_time", "end_time"):
        if targeting.get(key):
            ad_set[key] = targeting[key]
    positions: dict = {}
    if targeting.get("placements") == "manual":  # Advantage+ placements send no positions (AC-P1-9a)
        for platform in ("facebook", "instagram"):
            chosen = targeting.get(f"{platform}_positions")
            if platform in platforms and chosen:
                positions[f"{platform}_positions"] = list(chosen)
    return ad_set, positions


def normalize_url(url: str | None) -> str:
    """AdMarketer accepted 'kiosk.eko.in/signup'; Meta needs an absolute http(s) link."""
    raw = (url or "").strip() or rules.DEFAULT_DESTINATION_URL
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw
    message = "The destination must be a website address like https://kiosk.eko.in/signup"
    parsed = urlparse(raw)
    try:
        parsed.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError:
        raise ValueError(message) from None
    host = parsed.hostname or ""
    if parsed.scheme not in ("http", "https") or not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", host) or any(c.isspace() for c in raw):
        raise ValueError(message)
    return raw


def build(*, brief: dict, copy: dict, targeting: dict, destination: dict, page_id: str | None, pixel_id: str | None,
          has_image: bool, platform: str = "both", lead_form: dict | None = None, extra_ads: list[dict] | None = None,
          extra_images: frozenset[int] | set[int] = frozenset()) -> dict:
    from . import compatibility, leadform, special_categories

    product = brief["product"]
    is_lead_form = destination.get("type") == "lead_form"
    # P0-9: one validated table decides objective, optimisation goal, billing event, destination type and promoted object.
    combo = compatibility.evaluate(brief.get("objective") or "leads", "lead_form" if is_lead_form else "website", pixel_configured=bool(pixel_id))
    objective = combo.meta_objective or rules.OBJECTIVE_MAP.get(brief.get("objective") or "leads", "OUTCOME_TRAFFIC")
    platforms = list(PUBLISHER_PLATFORMS.get(platform, PUBLISHER_PLATFORMS["both"]))
    budget_fields, positions = delivery_fields(targeting, platforms)
    campaign_budget = campaign_budget_fields(targeting, budget_fields)
    meta_targeting = {**targeting["meta_targeting"], "publisher_platforms": platforms, **positions}
    ad_set: dict = {
        "name": f"{product} - AdSet 1",
        "campaign_id": PLACEHOLDER_CAMPAIGN_ID,
        **budget_fields,  # minor units (paise); daily or lifetime, bid strategy, schedule
        "billing_event": combo.billing_event,
        "optimization_goal": combo.optimization_goal or "<not supported>",
        "targeting": meta_targeting,
        "status": "PAUSED",
    }
    if combo.destination_type:
        ad_set["destination_type"] = combo.destination_type
    if combo.promoted_object == "page":
        # Instant Form (ON_AD) and Awareness / Reach: the Page is the promoted object.
        ad_set["promoted_object"] = {"page_id": page_id or "<META_ADS_PAGE_ID not set>"}
    elif combo.promoted_object == "pixel_lead":
        # AdMarketer: website ads optimised for link clicks found clickers, not signups; with a pixel, optimise for the
        # "Lead" event the signup site actually fires (it never sends CompleteRegistration). Leads objective (ODAX).
        ad_set["promoted_object"] = {"pixel_id": pixel_id, "custom_event_type": "LEAD"}
    declaration = special_categories.declaration_of(brief)
    categories = declaration["categories"] if declaration else None
    meta_targeting, widened = special_categories.widen_radii(categories, meta_targeting)
    ad_set["targeting"] = meta_targeting

    link = destination["url"]
    call_to_action: dict = {"type": copy["cta"]}
    if is_lead_form:
        call_to_action["value"] = {"lead_gen_form_id": leadform.PLACEHOLDER_FORM_ID}
    body = {
        "campaign": {
            "name": f"{product} - {brief['objective']}",
            "objective": objective,
            "status": "PAUSED",
            **special_categories.campaign_fields(categories),
            # With the budget on the ad set Meta's examples send is_adset_budget_sharing_enabled=0; with a campaign
            # budget (CBO) the budget and bid strategy go here instead (Meta: budget on one level, not both).
            **(campaign_budget or {"is_adset_budget_sharing_enabled": False}),
        },
        "ad_set": ad_set,
        "ad_image": {"upload": "the draft's picture" if has_image else None},
        **({"lead_form": leadform.meta_body(lead_form or leadform.default_spec(), product=product, page_id=page_id, website_url=link)}
           if is_lead_form else {}),
        "ad_creative": {
            "name": f"{product} creative",
            "object_story_spec": {
                "page_id": page_id or "<META_ADS_PAGE_ID not set>",
                "link_data": {
                    "message": copy["primary_text"],
                    "link": leadform.LEAD_AD_LINK if is_lead_form else link,
                    "name": copy["headline"],
                    "description": copy["description"],
                    "image_hash": PLACEHOLDER_IMAGE_HASH if has_image else None,
                    "call_to_action": call_to_action,
                },
            },
        },
        "ad": {
            "name": f"{product} - Ad 1",
            "adset_id": PLACEHOLDER_ADSET_ID,
            "creative": {"creative_id": PLACEHOLDER_CREATIVE_ID},
            "status": "PAUSED",
            # Meta fills {{campaign.id}}/{{ad.id}} per click so every signup can be traced to the ad (AdMarketer fix:
            # 141 of 146 signups had no utm_campaign before these tags were added).
            "url_tags": rules.URL_TAGS,
        },
        "review": {
            "unresolved_districts": targeting.get("unresolved_districts", []),
            # State targeting: whole states become geo_locations.regions at publish (keys looked up on Meta then);
            # a state with picked districts is narrowed to them (see targeting.py).
            "states": {"chosen": targeting.get("states") or [], "whole_states": targeting.get("region_states") or [],
                       "narrowed_to_districts": targeting.get("narrowed_states") or {},
                       "note": ("Whole states are sent as Meta regions; their keys are looked up on Meta when you publish, and the "
                                "publish is refused if a state cannot be found." if targeting.get("region_states") else None)},
            "placements": targeting.get("placements"),
            "schedule_days": targeting.get("schedule_days"),
            "schedule_note": ("The ad set runs between the chosen start and end times (sent in the ad account's timezone)."
                              if targeting.get("end_time") else
                              "Run length is for your planning only: no end date is sent to Meta. Pause the ad when you are done."),
            "start_time": targeting.get("start_time"),
            "end_time": targeting.get("end_time"),
            "budget_type": targeting.get("budget_type") or "daily",
            "lifetime_budget": targeting.get("lifetime_budget"),
            "daily_equivalent": targeting.get("daily_budget"),
            # AC-P1-8c: the most this ad set can spend; None = open-ended (daily budget with no end time).
            "max_total_spend": (targeting.get("lifetime_budget") if targeting.get("budget_type") == "lifetime" else None),
            "bid_strategy": campaign_budget.get("bid_strategy") or ad_set.get("bid_strategy"),
            "budget_level": "campaign" if campaign_budget else "ad_set",
            "call_whatsapp_number": destination.get("number"),
            "platform": platform,
            "destination": "lead_form" if is_lead_form else "website",
            "compatibility": combo.as_dict(),
            "special_ad_category": ({"status": "declared", "categories": categories} if categories else
                                    {"status": "undeclared", "note": special_categories.D12_NOTE}),
            "special_ad_category_violations": special_categories.violations(categories or [], meta_targeting),
            "radius_widened": ({"count": widened, "radius_km": special_categories.MIN_RADIUS_KM,
                                "note": f"{widened} district circle(s) widened to {special_categories.MIN_RADIUS_KM:g} km (15 miles): "
                                        "Meta's minimum for special ad category ads."} if widened else None),
        },
    }
    if is_lead_form:
        body["ad"].pop("url_tags", None)  # no website click to tag
    if extra_ads:
        # Several ads, one budget: ads 2–4 go into the same ad set (same budget, link and URL parameters).
        body["ads"] = extra_ad_bodies(body, extra_ads, extra_images, product=product, has_image=has_image)
        body["review"]["ads_in_ad_set"] = 1 + len(body["ads"])
    # Single video / carousel ads (each ad its own format); single-picture ads are left exactly as built above.
    formats.shape_body(body, copy, extra_ads, link=link, is_lead_form=is_lead_form)
    return body


PLACEHOLDER_AD1_IMAGE = "<ad 1 image hash>"


def extra_ad_bodies(body: dict, extra_ads: list[dict], extra_images: frozenset[int] | set[int], *, product: str,
                    has_image: bool) -> list[dict]:
    """One creative + ad per extra ad, cloned from ad 1's so link, Page, CTA value (lead form) and url_tags stay shared;
    only the copy (and the picture, when the extra ad has its own) differ."""
    import copy as _copy

    out = []
    for extra in extra_ads:
        position = int(extra["position"])
        creative = _copy.deepcopy(body["ad_creative"])
        creative["name"] = f"{product} creative {position}"
        link_data = creative["object_story_spec"]["link_data"]
        link_data.update({"message": extra["primary_text"], "name": extra["headline"], "description": extra["description"]})
        link_data["call_to_action"] = {**link_data["call_to_action"], "type": extra["cta"]}
        own = position in extra_images
        link_data["image_hash"] = PLACEHOLDER_IMAGE_HASH if own else (PLACEHOLDER_AD1_IMAGE if has_image else None)
        ad = _copy.deepcopy(body["ad"])
        ad["name"] = f"{product} - Ad {position}"
        out.append({"position": position, "image": "own" if own else "ad 1", "ad_creative": creative, "ad": ad})
    return out


def build_existing(*, brief: dict, copy: dict, destination: dict, page_id: str | None, has_image: bool, target: dict,
                   extra_ads: list[dict] | None = None, extra_images: frozenset[int] | set[int] = frozenset()) -> dict:
    """Add ads to an existing ad set: creatives and ads only (PAUSED), ``adset_id`` = the existing ad set. No campaign or
    ad set body exists, so nothing can change them or their budget."""
    product = brief.get("product") or "Ad"
    body: dict = {
        "existing_ad_set": {k: target.get(k) for k in ("campaign_id", "campaign_name", "ad_set_id", "ad_set_name", "optimization_goal",
                                                       "destination_type", "promoted_object", "budget")},
        "ad_image": {"upload": "the draft's picture" if has_image else None},
        "ad_creative": {
            "name": f"{product} creative",
            "object_story_spec": {
                "page_id": page_id or "<META_ADS_PAGE_ID not set>",
                "link_data": {"message": copy["primary_text"], "link": destination["url"], "name": copy["headline"],
                              "description": copy["description"], "image_hash": PLACEHOLDER_IMAGE_HASH if has_image else None,
                              "call_to_action": {"type": copy["cta"]}},
            },
        },
        "ad": {"name": f"{product} - Ad 1", "adset_id": str(target["ad_set_id"]), "creative": {"creative_id": PLACEHOLDER_CREATIVE_ID},
               "status": "PAUSED", "url_tags": rules.URL_TAGS},
        "review": {"mode": "existing_ad_set", "budget_changed": False, "campaign_changed": False, "ad_set_changed": False,
                   "shared_daily_budget": target.get("shared_daily_budget"), "budget_level": (target.get("budget") or {}).get("level"),
                   "destination": "website", "platform": target.get("platform") or "both", "unresolved_districts": []},
    }
    if extra_ads:
        body["ads"] = extra_ad_bodies(body, extra_ads, extra_images, product=product, has_image=has_image)
    body["review"]["ads_in_ad_set"] = 1 + len(body.get("ads") or [])
    formats.shape_body(body, copy, extra_ads, link=destination["url"], is_lead_form=False)
    return body
