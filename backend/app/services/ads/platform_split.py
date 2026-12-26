"""Facebook vs Instagram split of Meta ad results (owner decision 2026-11-30, docs/UNIFIED_PLATFORM_PLAN.md Part A,
"Cost is split per platform").

* Spend, impressions, reach and clicks come from Meta insights broken down by ``publisher_platform`` (stored per ad in
  ``ads_meta_ads.breakdowns.platform``, one row per placement). ``messenger`` and ``audience_network`` placements count
  under ``facebook``. Reach counts unique people, so it is never added up (M-16, M-2): a platform's ``reach`` is the
  value Meta reported when exactly one placement row of one ad contributed, otherwise null.
* Leads are lead-form leads from ``ads_leads.platform``; leads whose platform Meta did not report are in no platform.
* ``ctr`` = clicks ÷ impressions × 100; ``cpl`` = spend ÷ leads (null when there are no leads / impressions).
"""

from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AdsLead

PLATFORM_OF_PLACEMENT = {"facebook": "facebook", "messenger": "facebook", "audience_network": "facebook", "instagram": "instagram",
                         "threads": "instagram"}  # Threads ads are bought through Instagram accounts
SPLIT_PLATFORMS = ("facebook", "instagram")


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def empty_totals() -> dict[str, dict[str, float]]:
    return {p: {"spend": 0.0, "impressions": 0, "reach": 0, "reach_rows": 0, "clicks": 0, "leads": 0} for p in SPLIT_PLATFORMS}


def add_breakdown(totals: dict[str, dict[str, float]], rows: Iterable[dict] | None) -> None:
    for row in rows or []:
        platform = PLATFORM_OF_PLACEMENT.get(str(row.get("publisher_platform") or "").lower())
        if platform is None:
            continue
        t = totals[platform]
        t["spend"] += _num(row.get("spend"))
        t["impressions"] += int(_num(row.get("impressions")))
        if row.get("reach") is not None:
            t["reach"] += int(_num(row.get("reach")))
            t["reach_rows"] += 1
        t["clicks"] += int(_num(row.get("clicks")))


def finish(totals: dict[str, dict[str, float]]) -> dict[str, dict[str, Any]]:
    """Totals → the API shape ``{facebook: {...}, instagram: {...}}`` (snake_case; schemas camelCase it)."""
    out = {}
    for platform, t in totals.items():
        spend = round(t["spend"], 2)
        out[platform] = {
            "spend": spend, "impressions": int(t["impressions"]), "reach": int(t["reach"]) if t["reach_rows"] == 1 else None, "clicks": int(t["clicks"]),
            "ctr": round(t["clicks"] / t["impressions"] * 100, 2) if t["impressions"] else None,
            "leads": int(t["leads"]), "cpl": round(spend / t["leads"], 2) if t["leads"] else None,
        }
    return out


def lead_counts(db: Session, ad_ids: Iterable[str] | None = None) -> dict[str, dict[str, int]]:
    """ad_id → {platform: lead-form leads} (only leads with a known platform)."""
    query = (select(AdsLead.ad_id, AdsLead.platform, func.count()).where(AdsLead.ad_id.is_not(None), AdsLead.platform.is_not(None))
             .group_by(AdsLead.ad_id, AdsLead.platform))
    if ad_ids is not None:
        query = query.where(AdsLead.ad_id.in_(list(ad_ids)))
    out: dict[str, dict[str, int]] = {}
    for ad_id, platform, count in db.execute(query):
        out.setdefault(ad_id, {})[platform] = int(count)
    return out


def split(ads: Iterable[tuple[str, dict | None]], leads: dict[str, dict[str, int]]) -> dict[str, dict[str, Any]]:
    """``ads`` = (ad_id, breakdowns) pairs → the per-platform split over all of them."""
    totals = empty_totals()
    for ad_id, breakdowns in ads:
        add_breakdown(totals, (breakdowns or {}).get("platform"))
        for platform, count in (leads.get(ad_id) or {}).items():
            if platform in totals:
                totals[platform]["leads"] += count
    return finish(totals)
