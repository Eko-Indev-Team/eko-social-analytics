"""Add 1–4 new ads to an ad set that already exists on Meta (for example "ESAF - Agent Leads"), under that ad set's own
budget. Nothing about the campaign or the ad set is ever changed: only creatives and ads are created, PAUSED.

* :func:`list_targets`: the synced campaigns and their ad sets (``ads_entities``, no Meta call), with active-ad counts.
* :func:`read_target`: reads the chosen ad set and its campaign **live** from Meta with a read-only client, to confirm
  it exists and to learn its budget, destination, optimisation and promoted object, so the new creative fits.
* :func:`create_draft`: a dry-run draft whose ``brief["target"]`` holds what was read. Publishing (``controls.publish``)
  re-reads the ad set and refuses if it changed; writing is policed by ``write_policy`` action ``create_ad``.

Meta Marketing API (read 2026-12-29):
* ad set fields (``daily_budget``, ``lifetime_budget``, ``budget_remaining``, ``end_time``, ``optimization_goal``,
  ``billing_event``, ``bid_strategy``, ``destination_type``, ``promoted_object``, ``campaign_id``, ``effective_status``) —
  https://developers.facebook.com/docs/marketing-api/reference/ad-campaign/
* campaign fields (``daily_budget``, ``lifetime_budget``, ``objective``, ``special_ad_categories``, ``status``,
  ``effective_status``; a budget is set "at the campaign level or at the adset level, not both") —
  https://developers.facebook.com/docs/marketing-api/reference/ad-campaign-group/
* the ad set's ads: ``GET /{ad_set_id}/ads`` (deleted and archived ads are left out by default) —
  https://developers.facebook.com/docs/marketing-api/reference/ad-campaign/ads/
* new ad: ``POST /act_{ad_account_id}/ads`` (``adset_id``, ``creative``, ``status`` PAUSED); at most 50 ads per ad set —
  https://developers.facebook.com/docs/marketing-api/reference/ad-account/ads/
"""

from __future__ import annotations

import math
import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.models import AdsDataSyncState, AdsEntity, AdsStudioDraft

from . import multi

GONE = ("DELETED", "ARCHIVED")
AD_SET_FIELDS = ("id,name,campaign_id,status,effective_status,daily_budget,lifetime_budget,budget_remaining,end_time,"
                 "optimization_goal,billing_event,bid_strategy,destination_type,promoted_object,targeting")
CAMPAIGN_FIELDS = "id,name,objective,status,effective_status,daily_budget,lifetime_budget,special_ad_categories"
# Website ad sets only: a lead-form (ON_AD) ad set needs an Instant Form on every ad, which this flow does not build.
WEBSITE_DESTINATIONS = (None, "", "WEBSITE", "UNDEFINED")
WEBSITE_GOALS = ("OFFSITE_CONVERSIONS", "LINK_CLICKS", "LANDING_PAGE_VIEWS", "IMPRESSIONS", "REACH", "VALUE")
ENTITY_ACTIVE = "ACTIVE"
# Budgets arrive in the account currency's minor unit. NADIA's ads are in INR (paise, 100 to the rupee: the same offset
# ``payload.minor_units`` uses when publishing); another currency is shown but not converted.
MINOR_PER_UNIT = 100


class ExistingAdSetRefused(ConflictError):
    code = "existing_ad_set_refused"


# ------------------------------------------------------------------------------------------------ helpers
def _money(value: Any) -> float | None:
    try:
        return round(int(str(value)) / MINOR_PER_UNIT, 2) if value not in (None, "", "0", 0) else None
    except (TypeError, ValueError):
        return None


def _days_left(end_time: Any, now: datetime) -> int | None:
    if not end_time:
        return None
    try:
        end = datetime.fromisoformat(str(end_time).replace("Z", "+00:00"))
    except ValueError:
        return None
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return max(1, math.ceil((end - now).total_seconds() / 86400))


def budget_of(ad_set: dict, campaign: dict, *, now: datetime | None = None) -> dict:
    """Which budget the new ads share, from Meta's fields: the ad set's own, or the campaign's (campaign budget
    optimisation). A lifetime budget is spread over the days left (``budget_remaining`` / days to ``end_time``), so the
    daily spending checks apply to it unchanged. ``dailyAmount`` None = unknown (then nothing can start)."""
    now = now or datetime.now(timezone.utc)
    for level, row in (("ad_set", ad_set), ("campaign", campaign)):
        daily = _money(row.get("daily_budget"))
        if daily:
            return {"level": level, "kind": "daily", "amount": daily, "daily_amount": daily}
        lifetime = _money(row.get("lifetime_budget"))
        if lifetime:
            remaining = _money(ad_set.get("budget_remaining")) if level == "ad_set" else None
            days = _days_left(ad_set.get("end_time"), now)
            daily_eq = math.ceil(((remaining if remaining is not None else lifetime) / days) * 100) / 100 if days else None
            return {"level": level, "kind": "lifetime", "amount": lifetime, "daily_amount": daily_eq, "days_left": days}
    return {"level": None, "kind": None, "amount": None, "daily_amount": None}


def platform_of(targeting: dict) -> str:
    platforms = set((targeting or {}).get("publisher_platforms") or [])
    if platforms and platforms <= {"instagram"}:
        return "instagram"
    if platforms and "instagram" not in platforms:
        return "facebook"
    return "both"


def fit(ad_set: dict, campaign: dict) -> tuple[bool, str | None]:
    """Can NADIA's website creative go into this ad set as it is? (Never changes the ad set to make it fit.)"""
    if str(ad_set.get("effective_status") or "").upper() in GONE or str(campaign.get("effective_status") or "").upper() in GONE:
        return False, "This ad set or its campaign is deleted or archived on Meta."
    destination = ad_set.get("destination_type")
    if destination not in WEBSITE_DESTINATIONS:
        return False, (f"This ad set sends people to {destination} (for example an Instant Form). NADIA adds website ads only, "
                       "so it would not fit.")
    goal = str(ad_set.get("optimization_goal") or "").upper()
    promoted = ad_set.get("promoted_object") or {}
    if goal == "OFFSITE_CONVERSIONS" and not promoted.get("pixel_id"):
        return False, "This ad set optimises for website conversions but Meta reports no Pixel on it."
    if goal and goal not in WEBSITE_GOALS:
        return False, f"This ad set optimises for {goal}, which does not fit a website ad."
    return True, None


def categories_of(campaign: dict) -> list[str]:
    cats = [str(c).upper() for c in (campaign.get("special_ad_categories") or []) if c]
    return cats or ["NONE"]


def category_mismatch(draft: AdsStudioDraft) -> str | None:
    """The person's declaration must match the special ad categories the campaign already has on Meta (NONE = empty)."""
    from .special_categories import declaration_of

    target = multi.target_of(draft)
    decl = declaration_of(draft.brief)
    if decl is None or target is None:  # a new campaign is created with the declared categories: nothing to match
        return None
    live = sorted(target.get("special_ad_categories") or ["NONE"])
    if sorted(decl["categories"]) != live:
        return (f"The declared special ad category ({', '.join(decl['categories'])}) does not match the campaign's on Meta "
                f"({', '.join(live)}). Declare the campaign's category; NADIA never changes it.")
    return None


def control_info(db: Session, workspace_id: str, campaign_id: str | None) -> dict:
    from app.services.ads import write_policy

    control = write_policy.external_control(db, workspace_id)
    kind = write_policy.classify(db, campaign_id=campaign_id) if campaign_id else "external"
    return {"campaign_owner": kind, "external_ads_control": control, "create_allowed": kind == "nadia" or control == "full"}


def counts(active: int, new: int) -> dict:
    after = active + new
    return {"active_ads": active, "new_ads": new, "ads_after": after, "recommended_max": multi.RECOMMENDED_ACTIVE,
            "over_recommended": after > multi.RECOMMENDED_ACTIVE}


# ------------------------------------------------------------------------------------------------ list (no Meta call)
def list_targets(db: Session, workspace_id: str) -> dict:
    """Synced campaigns with their ad sets (from the last hierarchy sync, so no Meta call), newest first."""
    from app.services.ads import write_policy

    campaigns = db.scalars(select(AdsEntity).where(AdsEntity.level == "campaign").order_by(AdsEntity.name)).all()
    ad_sets = db.scalars(select(AdsEntity).where(AdsEntity.level == "adset").order_by(AdsEntity.name)).all()
    active = dict(db.execute(select(AdsEntity.adset_id, func.count()).where(AdsEntity.level == "ad",
                                                                              AdsEntity.effective_status == ENTITY_ACTIVE)
                             .group_by(AdsEntity.adset_id)).all())
    currencies = {s.account_id: s.currency for s in db.scalars(select(AdsDataSyncState))}
    by_campaign: dict[str, list[dict]] = {}
    for row in ad_sets:
        if str(row.effective_status or "").upper() in GONE:
            continue
        details = row.details or {}
        by_campaign.setdefault(row.campaign_id or "", []).append({
            "id": row.meta_id, "name": row.name or row.meta_id, "status": row.status, "effective_status": row.effective_status,
            "optimization_goal": details.get("optimization_goal"), "daily_budget": _money(details.get("daily_budget")),
            "lifetime_budget": _money(details.get("lifetime_budget")), "active_ads": int(active.get(row.meta_id, 0)),
        })
    control = write_policy.external_control(db, workspace_id)
    out = []
    for row in campaigns:
        if str(row.effective_status or "").upper() in GONE or not by_campaign.get(row.meta_id):
            continue
        details = row.details or {}
        kind = write_policy.classify(db, campaign_id=row.meta_id)
        out.append({"id": row.meta_id, "name": row.name or row.meta_id, "status": row.status, "effective_status": row.effective_status,
                    "objective": row.objective, "account_id": row.account_id, "currency": currencies.get(row.account_id),
                    "daily_budget": _money(details.get("daily_budget")), "lifetime_budget": _money(details.get("lifetime_budget")),
                    "owner": kind, "create_allowed": kind == "nadia" or control == "full", "ad_sets": by_campaign[row.meta_id]})
    return {"campaigns": out, "external_ads_control": control, "max_ads": multi.MAX_ADS, "recommended_max": multi.RECOMMENDED_ACTIVE}


# ------------------------------------------------------------------------------------------------ live read
def _synced_ad_set(db: Session, ad_set_id: str) -> AdsEntity:
    row = db.scalar(select(AdsEntity).where(AdsEntity.level == "adset", AdsEntity.meta_id == str(ad_set_id)))
    if row is None:
        raise NotFoundError("Synced ad set", ad_set_id)
    return row


def read_client_for(db: Session, settings: Settings, workspace_id: str, account_id: str, transport=None):
    """A read-only client on the workspace's own credential, only for the ad account the ad set was synced from."""
    from app.services.ads import controls

    account = (account_id or "").removeprefix("act_")
    snapshot = controls.credential_snapshot(db, settings, None, workspace_id=workspace_id, ad_account_id=account or None)
    if snapshot.get("kind") not in ("facebook_business", "server"):
        raise ConflictError("No Meta advertising credential is connected for this workspace.")
    if not account or not snapshot.get("ad_account_id") or account != str(snapshot["ad_account_id"]).removeprefix("act_"):
        raise ExistingAdSetRefused("This ad set does not belong to the workspace's selected ad account, so NADIA will not add ads to it.",
                                   details={"reason": "ad_account_mismatch"})
    return controls.read_client(db, settings, snapshot, transport=transport), snapshot


def live_state(client, ad_set_id: str) -> tuple[dict, dict, int]:
    ad_set = client.read_object(str(ad_set_id), AD_SET_FIELDS)
    campaign_id = str(ad_set.get("campaign_id") or "")
    campaign = client.read_object(campaign_id, CAMPAIGN_FIELDS) if campaign_id else {}
    ads = client.list_edge(f"{ad_set_id}/ads", "id,effective_status", limit=100)
    active = sum(1 for a in ads if str(a.get("effective_status") or "").upper() == ENTITY_ACTIVE)
    return ad_set, campaign, active


def target_from(ad_set: dict, campaign: dict, active: int, *, account_id: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    budget = budget_of(ad_set, campaign, now=now)
    supported, reason = fit(ad_set, campaign)
    promoted = ad_set.get("promoted_object") or {}
    return {
        "mode": multi.EXISTING, "account_id": account_id.removeprefix("act_"),
        "campaign_id": str(ad_set.get("campaign_id") or ""), "campaign_name": campaign.get("name"),
        "campaign_objective": campaign.get("objective"), "campaign_status": campaign.get("effective_status") or campaign.get("status"),
        "ad_set_id": str(ad_set.get("id") or ""), "ad_set_name": ad_set.get("name"),
        "ad_set_status": ad_set.get("effective_status") or ad_set.get("status"),
        "optimization_goal": ad_set.get("optimization_goal"), "billing_event": ad_set.get("billing_event"),
        "bid_strategy": ad_set.get("bid_strategy"), "destination_type": ad_set.get("destination_type"),
        "promoted_object": {k: promoted.get(k) for k in ("pixel_id", "custom_event_type", "page_id") if promoted.get(k)},
        "special_ad_categories": categories_of(campaign), "budget": budget, "shared_daily_budget": budget["daily_amount"],
        "active_ads": active, "platform": platform_of(ad_set.get("targeting") or {}),
        "meta_targeting": ad_set.get("targeting") or {}, "supported": supported, "reason": reason,
        "read_at": now.isoformat(timespec="seconds"),
    }


def read_target(db: Session, settings: Settings, workspace_id: str, ad_set_id: str, *, transport=None) -> dict:
    """The chosen ad set, read live (read-only). A demo workspace is refused before any Meta call."""
    from app.services.ads.studio.meta import MetaPublishError
    from app.services.demo_policy import ensure_live

    ensure_live(db, workspace_id)
    row = _synced_ad_set(db, ad_set_id)
    client, _ = read_client_for(db, settings, workspace_id, row.account_id, transport=transport)
    with client:
        try:
            ad_set, campaign, active = live_state(client, ad_set_id)
        except MetaPublishError as exc:
            from .service import StudioMetaError

            raise StudioMetaError(exc.safe_message, details={"tokenExpired": exc.token_expired}) from None
    return target_from(ad_set, campaign, active, account_id=row.account_id)


def verify_unchanged(client, target: dict) -> None:
    """At send time (publish and start): the ad set still exists, is still in the same campaign, still fits, and its
    budget, destination and promoted object are what the person reviewed. Otherwise nothing is sent."""
    ad_set, campaign, active = live_state(client, target["ad_set_id"])
    fresh = target_from(ad_set, campaign, active, account_id=target.get("account_id") or "")
    if not fresh["supported"]:
        raise ExistingAdSetRefused(f"{fresh['reason']} Nothing was sent.", details={"reason": "no_longer_fits"})
    changed = [k for k in ("campaign_id", "destination_type", "promoted_object", "optimization_goal", "special_ad_categories")
               if fresh.get(k) != target.get(k)]
    if (fresh["budget"].get("level"), fresh["budget"].get("kind"), fresh["budget"].get("amount")) != (
            (target.get("budget") or {}).get("level"), (target.get("budget") or {}).get("kind"), (target.get("budget") or {}).get("amount")):
        changed.append("budget")
    if changed:
        raise ExistingAdSetRefused("The ad set changed on Meta since it was reviewed (" + ", ".join(changed) + "). Read it again in NADIA "
                                   "and review before continuing. Nothing was sent.", details={"reason": "ad_set_changed", "changed": changed})


# ------------------------------------------------------------------------------------------------ draft
def create_draft(db: Session, settings: Settings, *, member_id: str, workspace_id: str, campaign_id: str, ad_set_id: str,
                 ads: list[dict], url: str | None, product: str | None, angle: str | None, transport=None) -> AdsStudioDraft:
    from . import adcopy, payload as payload_builder, rules
    from .service import _rebuild_payload, normalize_copy, normalize_extra_ads

    if not 1 <= len(ads or []) <= multi.MAX_ADS:
        raise UnprocessableError(f"Add between 1 and {multi.MAX_ADS} ads.", details={"field": "ads", "max": multi.MAX_ADS})
    target = read_target(db, settings, workspace_id, ad_set_id, transport=transport)
    if target["campaign_id"] != str(campaign_id):
        raise UnprocessableError("That ad set is not in the chosen campaign.", details={"field": "adSetId"})
    if not target["supported"]:
        raise ExistingAdSetRefused(target["reason"] or "This ad set does not fit a website ad.", details={"reason": "does_not_fit"})
    if not target["shared_daily_budget"]:
        raise ExistingAdSetRefused("NADIA could not read a budget for this ad set or its campaign, so it will not add ads to it.",
                                   details={"reason": "budget_unknown"})
    brief = adcopy.normalize_brief({"product": product or target.get("ad_set_name"), "angle": angle, "objective": "leads"})
    try:
        link = payload_builder.normalize_url(url or rules.DEFAULT_DESTINATION_URL)
    except ValueError as exc:
        raise UnprocessableError(str(exc)) from None
    brief["destination"] = {"type": "website", "url": link, "number": None}
    target = {**target, **counts(int(target["active_ads"]), len(ads))}
    brief["target"] = target
    copy = normalize_copy({**ads[0], "angle": brief["angle"]})
    if len(ads) > 1:
        copy["extra_ads"] = normalize_extra_ads(ads[1:], angle=brief["angle"])
    lt = target.get("meta_targeting") or {}
    targeting = {
        "districts": [], "removed": [], "anchors": [], "villages": [], "pincodes": [], "unresolved_districts": [],
        "age_min": int(lt.get("age_min") or 18), "age_max": int(lt.get("age_max") or 65),
        "gender": {(1,): "male", (2,): "female"}.get(tuple(lt.get("genders") or []), "all"),
        "daily_budget": float(target["shared_daily_budget"]), "schedule_days": 0, "placements": "as set on the ad set",
        "meta_targeting": lt, "budget_level": target["budget"]["level"], "budget_type": target["budget"]["kind"],
        "notes": ["Audience, placements, schedule and budget come from the existing ad set on Meta; NADIA does not change them."],
    }
    draft = AdsStudioDraft(id=f"ads_{secrets.token_hex(8)}", brief=brief, copy=copy, targeting=targeting, mode="dry_run", status="built",
                           guardrails={"max_daily_spend": targeting["daily_budget"], "target_cpa": None}, platform=target["platform"],
                           campaign_id=None, result={}, meta_ids={}, created_by_member_id=member_id, error=None,
                           ad_account_id=target["account_id"])
    _rebuild_payload(draft, settings, db)
    db.add(draft)
    db.flush()
    return draft


def info(db: Session, draft: AdsStudioDraft) -> dict | None:
    """What the draft view shows about the ad set the ads go into (read when the draft was made)."""
    target = multi.target_of(draft)
    if target is None:
        return None
    new = multi.ad_count(draft)
    return {
        **{k: target.get(k) for k in ("campaign_id", "campaign_name", "ad_set_id", "ad_set_name", "optimization_goal", "destination_type",
                                      "promoted_object", "special_ad_categories", "shared_daily_budget", "read_at")},
        "budget_level": (target.get("budget") or {}).get("level"), "budget_kind": (target.get("budget") or {}).get("kind"),
        "budget_amount": (target.get("budget") or {}).get("amount"),
        **counts(int(target.get("active_ads") or 0), new),
        **control_info(db, draft.workspace_id, target.get("campaign_id")),
    }
