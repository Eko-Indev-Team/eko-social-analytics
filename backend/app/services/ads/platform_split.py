"""Facebook vs Instagram split of Meta ad results (owner decision 2026-11-30, docs/UNIFIED_PLATFORM_PLAN.md Part A,
"Cost is split per platform").

* Spend, impressions, reach and clicks come from Meta insights broken down by ``publisher_platform`` (stored per ad in
  ``ads_meta_ads.breakdowns.platform``, one row per placement). ``messenger`` and ``audience_network`` placements count
  under ``facebook``. Reach counts unique people, so it is never added up (M-16, M-2): a platform's ``reach`` is the
  value Meta reported when exactly one placement row of one ad contributed, otherwise null.
* Leads are lead-form leads from ``ads_leads.platform``; leads whose platform Meta did not report are in no platform.
* ``ctr`` = clicks ÷ impressions × 100; ``cpl`` = spend ÷ leads (null when there are no leads / impressions).
* Website sign-ups (Kiosk Application Form, ``ads_website_signups``) from Meta ads, when the caller passes them: each
  sign-up's platform comes from its stored evidence at read time (``signup_platform``): ``utm_term`` filled in by Meta's
  ``{{site_source_name}}`` first, then ``{{placement}}``, then a ``utm_source`` of ``ig`` / ``instagram``. ``website_signups`` per platform and
  ``cost_per_signup`` = that platform's spend ÷ its sign-ups (null when none); Meta-ad sign-ups whose platform is not
  known (older links without ``utm_term`` / ``placement``) are counted in ``signups_platform_unknown``, in no platform.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AdsLead, AdsWebsiteSignup
from app.services import lead_attribution as la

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


def finish(totals: dict[str, dict[str, float]], signups: dict[str, int] | None = None) -> dict[str, Any]:
    """Totals → the API shape ``{facebook: {...}, instagram: {...}}`` (snake_case; schemas camelCase it). With ``signups``
    (``signup_counts``), each platform also gets ``website_signups`` / ``cost_per_signup`` and the result
    ``signups_platform_unknown``."""
    out: dict[str, Any] = {}
    for platform, t in totals.items():
        spend = round(t["spend"], 2)
        out[platform] = {
            "spend": spend, "impressions": int(t["impressions"]), "reach": int(t["reach"]) if t["reach_rows"] == 1 else None, "clicks": int(t["clicks"]),
            "ctr": round(t["clicks"] / t["impressions"] * 100, 2) if t["impressions"] else None,
            "leads": int(t["leads"]), "cpl": round(spend / t["leads"], 2) if t["leads"] else None,
        }
        if signups is not None:
            count = int(signups.get(platform, 0))
            out[platform]["website_signups"] = count
            out[platform]["cost_per_signup"] = round(spend / count, 2) if count else None
    if signups is not None:
        out["signups_platform_unknown"] = int(signups.get(UNKNOWN, 0))
    return out


# ------------------------------------------------------------------------------------------------- website sign-ups
UNKNOWN = "unknown"
# utm_source words that say Instagram. "fb" is not one of them and says nothing: our Kiosk link types utm_source=fb on every ad.
INSTAGRAM_SOURCES = ("ig", "instagram")


def signup_platform(placement: Any = None, site_source_name: Any = None, utm_source: Any = None, utm_term: Any = None) -> str | None:
    """A website sign-up's stored evidence → ``"facebook"`` / ``"instagram"``, or None ("Not known"). Case-insensitive.

    1. ``utm_term`` holding a Meta ``{{site_source_name}}`` code: our Kiosk ad link sends ``utm_term={{site_source_name}}``,
       because the Kiosk site keeps only the utm_* keys through the form. ``fb`` / ``msg`` / ``an`` → facebook;
       ``ig`` / ``th`` → instagram. Any other utm_term (a typed keyword) is ignored.
    2. ``placement`` (Meta's ``{{placement}}``: ``Facebook_Mobile_Feed``, ``Instagram_Stories``, ``Messenger_Home``,
       ``an_…`` …): Facebook, Messenger and Audience Network → facebook; Instagram and Threads → instagram.
    3. ``site_source_name`` (the same Meta codes, when the form sends the key itself).
    4. ``utm_source`` of ``ig`` or ``instagram`` → instagram (its first word, so ``ig+instagram_feed`` too). A ``utm_source``
       of ``fb`` says nothing: the Kiosk link sets it by hand on every Meta ad, Instagram placements included."""
    term = str(utm_term or "").strip().lower()
    if term in la.SITE_SOURCE:
        return la.TAB_OF[la.SITE_SOURCE[term]]
    shown_in = la.placement_of(placement)
    if shown_in is not None:
        return la.TAB_OF[shown_in]
    site = str(site_source_name or "").strip().lower()
    if site in la.SITE_SOURCE:
        return la.TAB_OF[la.SITE_SOURCE[site]]
    source = str(utm_source or "").strip().lower()
    first = source.replace("+", " ").replace("_", " ").split(" ")[0] if source else ""
    if first in INSTAGRAM_SOURCES:
        return "instagram"
    return None


@dataclass(frozen=True)
class SignupRef:
    """One Meta-ad website sign-up, reduced to what the split needs (no PII)."""

    ad_id: str | None
    campaign_id: str | None
    platform: str | None


def _meta_id(value: Any) -> str | None:
    raw = str(value or "").strip()
    return raw if raw.isdigit() else None  # an unfilled "{{ad.id}}" or a typed name is not an id


def signup_ref(*, utm_source: Any, utm_campaign: Any, matched_campaign_id: Any, attribution_tier: Any,
               extra: dict | None, utm_medium: Any = None) -> SignupRef | None:
    """A stored sign-up → its ``SignupRef``, or None when it did not come from a Meta ad (no Meta evidence at all, or an
    organic post link: ``utm_medium=organic`` / ``placement=facebook_organic|instagram_organic``, never ad spend)."""
    extra = extra or {}
    if la.is_organic(utm_medium, extra.get("placement")):
        return None
    platform = signup_platform(extra.get("placement"), extra.get("site_source_name"), utm_source, extra.get("utm_term"))
    if platform is None and attribution_tier not in ("campaign_matched", "fbclid_only"):
        return None
    return SignupRef(ad_id=_meta_id(extra.get("ad_id")) or _meta_id(extra.get("utm_content")),
                     campaign_id=_meta_id(matched_campaign_id) or _meta_id(utm_campaign), platform=platform)


def load_signups(db: Session) -> list[SignupRef]:
    """Every Meta-ad website sign-up of the workspace (reads only the attribution columns, never name / phone / address)."""
    rows = db.execute(select(AdsWebsiteSignup.utm_source, AdsWebsiteSignup.utm_medium, AdsWebsiteSignup.utm_campaign,
                             AdsWebsiteSignup.matched_campaign_id, AdsWebsiteSignup.attribution_tier, AdsWebsiteSignup.extra))
    refs = (signup_ref(utm_source=r.utm_source, utm_campaign=r.utm_campaign, matched_campaign_id=r.matched_campaign_id,
                       attribution_tier=r.attribution_tier, extra=r.extra, utm_medium=r.utm_medium) for r in rows)
    return [r for r in refs if r is not None]


def signup_counts(refs: Iterable[SignupRef], *, ad_ids: Iterable[str] | None = None,
                  campaign_ids: Iterable[str] | None = None) -> dict[str, int]:
    """``{facebook, instagram, unknown}`` sign-up counts. With neither filter: every Meta-ad sign-up (account totals).
    Otherwise a sign-up counts when its ad is one of ``ad_ids`` or its campaign one of ``campaign_ids``."""
    out = {"facebook": 0, "instagram": 0, UNKNOWN: 0}
    ads = set(ad_ids) if ad_ids is not None else None
    campaigns = set(campaign_ids) if campaign_ids is not None else None
    for ref in refs:
        if ads is not None or campaigns is not None:
            if not ((ads is not None and ref.ad_id in ads) or (campaigns is not None and ref.campaign_id in campaigns)):
                continue
        out[ref.platform or UNKNOWN] += 1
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


def split(ads: Iterable[tuple[str, dict | None]], leads: dict[str, dict[str, int]],
          signups: dict[str, int] | None = None) -> dict[str, Any]:
    """``ads`` = (ad_id, breakdowns) pairs → the per-platform split over all of them. ``signups`` = ``signup_counts`` for the
    same ads (adds website sign-ups and cost per sign-up per platform)."""
    totals = empty_totals()
    for ad_id, breakdowns in ads:
        add_breakdown(totals, (breakdowns or {}).get("platform"))
        for platform, count in (leads.get(ad_id) or {}).items():
            if platform in totals:
                totals[platform]["leads"] += count
    return finish(totals, signups)
