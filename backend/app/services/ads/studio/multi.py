"""Several ads, one budget.

A draft holds ad 1 (``draft.copy`` + ``draft.image``, exactly as before) and up to three extra ads (``draft.copy["extra_ads"]``,
positions 2–4, each with its own copy and optionally its own picture in ``ads_studio_ad_images``). On publish every ad goes
into the same ad set, so they share one budget (the ad set's, or the campaign's with campaign budget optimisation). The
destination link and URL parameters are shared.

Meta ids of the extra ads are stored next to ad 1's under numbered keys (``creative_id_2``, ``ad_id_2``, ``image_hash_2`` …),
so every existing reader of ``meta_ids["ad_id"]`` keeps working with ad 1.

A draft can also *add* 1–4 ads to an existing ad set (``brief["target"]["mode"] == "existing_ad_set"``): then only creatives
and ads are created, under the ad set's own budget, and the campaign and ad set are never changed. Their ids are kept in
``brief["target"]``, never in ``meta_ids["campaign_id"]`` / ``["ad_set_id"]``: those keys mean "NADIA created this
object" to the write policy (an external campaign must never look like a NADIA one).

Meta Marketing API (read 2026-12-29):
* create an ad: ``POST /act_{ad_account_id}/ads`` with ``name``, ``adset_id``, ``creative`` ``{"creative_id": …}`` and
  ``status`` ("Only ACTIVE and PAUSED are valid during creation"); at most 50 non-deleted ads per ad set —
  https://developers.facebook.com/docs/marketing-api/reference/ad-account/ads/ ,
  https://developers.facebook.com/docs/marketing-api/reference/adgroup/
* create a creative: ``POST /act_{ad_account_id}/adcreatives`` with ``object_story_spec`` —
  https://developers.facebook.com/docs/marketing-api/reference/ad-creative/
"""

from __future__ import annotations

from typing import Any

MAX_ADS = 4  # the owner's choice: 2–4 ads under one budget
MAX_EXTRA = MAX_ADS - 1
EXTRA_POSITIONS = (2, 3, 4)
RECOMMENDED_ACTIVE = 4  # warn above this many ads (active + new) sharing one ad set's budget
EXISTING = "existing_ad_set"


def extra_ads(draft_or_copy: Any) -> list[dict]:
    copy = draft_or_copy if isinstance(draft_or_copy, dict) else (getattr(draft_or_copy, "copy", None) or {})
    return [a for a in (copy.get("extra_ads") or []) if isinstance(a, dict) and a.get("position") in EXTRA_POSITIONS]


def ad_count(draft) -> int:
    return 1 + len(extra_ads(draft))


def ad_keys(ids: dict | None) -> list[str]:
    """``ad_id`` then ``ad_id_2`` … that are present, in order."""
    ids = ids or {}
    return [k for k in ("ad_id", *(f"ad_id_{p}" for p in EXTRA_POSITIONS)) if ids.get(k)]


def all_ad_keys() -> tuple[str, ...]:
    return ("ad_id", *(f"ad_id_{p}" for p in EXTRA_POSITIONS))


def target_of(draft) -> dict | None:
    target = (getattr(draft, "brief", None) or {}).get("target")
    return target if isinstance(target, dict) and target.get("mode") == EXISTING else None


def is_existing(draft) -> bool:
    return target_of(draft) is not None


def status_objects(draft) -> list[str]:
    """The Meta objects a status change covers: campaign, ad set and every ad of a new campaign; only the new ads when the
    draft added ads to an existing ad set (that campaign and ad set are never changed)."""
    ids = draft.meta_ids or {}
    keys = ad_keys(ids)
    if is_existing(draft):
        return keys
    return [k for k in ("campaign_id", "ad_set_id") if ids.get(k)] + keys


def published_complete(draft) -> bool:
    ids = draft.meta_ids or {}
    if is_existing(draft):
        return len(ad_keys(ids)) == ad_count(draft) and bool(ids.get("ad_id"))
    return all(ids.get(k) for k in ("campaign_id", "ad_set_id", "ad_id"))


def numbered(key: str, position: int) -> str:
    return key if position == 1 else f"{key}_{position}"
