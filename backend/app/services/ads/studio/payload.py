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

from . import rules

PLACEHOLDER_CAMPAIGN_ID = "<campaign id from Meta>"
PLACEHOLDER_ADSET_ID = "<ad set id from Meta>"
PLACEHOLDER_IMAGE_HASH = "<image hash from Meta upload>"
PLACEHOLDER_CREATIVE_ID = "<creative id from Meta>"
PUBLISHER_PLATFORMS = {"facebook": ["facebook"], "instagram": ["instagram"], "both": ["facebook", "instagram"]}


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
          has_image: bool, platform: str = "both", lead_form: dict | None = None) -> dict:
    from . import compatibility, leadform, special_categories

    product = brief["product"]
    is_lead_form = destination.get("type") == "lead_form"
    # P0-9: one validated table decides objective, optimisation goal, billing event, destination type and promoted object.
    combo = compatibility.evaluate(brief.get("objective") or "leads", "lead_form" if is_lead_form else "website", pixel_configured=bool(pixel_id))
    objective = combo.meta_objective or rules.OBJECTIVE_MAP.get(brief.get("objective") or "leads", "OUTCOME_TRAFFIC")
    meta_targeting = {**targeting["meta_targeting"], "publisher_platforms": list(PUBLISHER_PLATFORMS.get(platform, PUBLISHER_PLATFORMS["both"]))}
    ad_set: dict = {
        "name": f"{product} - AdSet 1",
        "campaign_id": PLACEHOLDER_CAMPAIGN_ID,
        "daily_budget": int(round(float(targeting["daily_budget"]) * 100)),  # minor units (paise)
        "billing_event": combo.billing_event,
        "optimization_goal": combo.optimization_goal or "<not supported>",
        "bid_strategy": "LOWEST_COST_WITHOUT_CAP",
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
            # Required by Meta when the budget lives on the ad set (no Campaign Budget Optimization).
            "is_adset_budget_sharing_enabled": False,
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
            "placements": targeting.get("placements"),
            "schedule_days": targeting.get("schedule_days"),
            "schedule_note": "Run length is for your planning only: like AdMarketer, no end date is sent to Meta. Pause the ad when you are done.",
            "call_whatsapp_number": destination.get("number"),
            "platform": platform,
            "destination": "lead_form" if is_lead_form else "website",
            "compatibility": combo.as_dict(),
            "special_ad_category": ({"status": "declared", "categories": categories} if categories else
                                    {"status": "undeclared", "note": special_categories.D12_NOTE}),
            "special_ad_category_violations": special_categories.violations(categories or [], meta_targeting),
        },
    }
    if is_lead_form:
        body["ad"].pop("url_tags", None)  # no website click to tag
    return body
