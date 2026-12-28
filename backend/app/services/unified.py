"""Unified Facebook + Instagram reads (docs/UNIFIED_PLATFORM_PLAN.md, Part A).

* ``unified_leads``     — NADIA's own (Instagram) leads, Meta lead-form leads and Kiosk Application Form applicants
                          (``ads_website_signups``) in one list, with per-platform counts.
                          Masking follows ``/ads/leads``: ad-lead names need ``ads:leads``; phones are always masked here
                          (the existing lead drawers show the full record to roles allowed to see it).
* ``dashboard_summary`` — KPIs per platform from stored data only: Instagram (connected accounts' synced insights +
                          Instagram leads), Facebook ads (synced Meta ads, their publisher-platform breakdown and lead-form
                          leads) and the Facebook Page (Part B tables, imported lazily). A missing source is reported in
                          ``sources`` and every number that depends only on it is null.

Everything goes through the request's tenant-filtered session, so another workspace's rows are never read.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AdsLead, AdsMetaAd, AdsStudioDraft, AdsWebsiteSignup, Campaign, InstagramAccountInsight, InstagramConnection, Lead
from app.models.enums import IgConnectionStatus
from app.schemas import unified as s
from app.schemas.base import ev
from app.services import lead_attribution as la
from app.services.ads import platform_split
from app.services.auth import AuthContext
from app.services.qualification import QUALIFIED_STATUSES

logger = logging.getLogger("nadia.unified")

IG_SOURCE_LABELS = {"comment": "Instagram comment", "dm": "Instagram DM", "bio_link": "Instagram bio link",
                    "profile_visit": "Instagram profile visit"}
KIOSK_SOURCE_LABEL = "Kiosk form"
AD_SOURCE_LABELS = {"facebook": "Facebook lead form", "instagram": "Instagram lead form", None: "Meta lead form"}
# Where a lead came from (P1-18): one server-side mapping, used for the item's ``origin`` and the ``origin`` filter.
# Ad leads are always "ad_form"; Instagram leads by their stored source. A profile visit is none of the four filters.
IG_SOURCE_ORIGINS = {"comment": "comment", "dm": "dm", "bio_link": "website", "profile_visit": "other"}
LEAD_ORIGINS = ("ad_form", "website", "comment", "dm", "other")


# ===================================================================================== helpers
def _parse_meta_time(value: str | None) -> datetime | None:
    """Meta's "2026-08-27T12:01:02+0000" (or ISO) → aware datetime; None when unparseable."""
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds") if value else None


def _draft_campaigns(db: Session) -> dict[str, Campaign]:
    """Meta campaign id → the NADIA campaign whose Ad Studio draft created it."""
    out: dict[str, Campaign] = {}
    drafts = db.scalars(select(AdsStudioDraft).where(AdsStudioDraft.mode == "live", AdsStudioDraft.campaign_id.is_not(None)))
    campaigns = {c.id: c for c in db.scalars(select(Campaign))}
    for d in drafts:
        meta_campaign = (d.meta_ids or {}).get("campaign_id")
        if meta_campaign and d.campaign_id in campaigns:
            out[str(meta_campaign)] = campaigns[d.campaign_id]
    return out


# ================================================================================= unified leads
def _instagram_items(db: Session) -> list[tuple[dict[str, Any], list[str]]]:
    campaigns = {c.id: c.name for c in db.scalars(select(Campaign))}
    out = []
    for lead in db.scalars(select(Lead)):
        item = {
            "id": f"ig:{lead.id}", "kind": "instagram", "platform": "instagram", "name": lead.name, "phone_masked": lead.phone_masked,
            "location": lead.location or None, "pincode": lead.pincode, "source_label": IG_SOURCE_LABELS.get(ev(lead.source), "Instagram"),
            "campaign_id": lead.campaign_id, "campaign_name": campaigns.get(lead.campaign_id), "ad_name": None,
            "created_at": _iso(lead.created_at), "status": ev(lead.status), "qualification_status": lead.qualification_status,
            "esaf_response": lead.esaf_response, "education_ok": lead.education_ok,
            "origin": IG_SOURCE_ORIGINS.get(str(ev(lead.source)), "other"), "assignable": False, "_sort": lead.created_at,
        }
        item["_attr"] = la.for_instagram_lead(item["source_label"])
        search = [lead.name, lead.handle, lead.location, lead.pincode, campaigns.get(lead.campaign_id)]
        out.append((item, search))
    return out


def _ad_items(db: Session, reveal: bool) -> list[tuple[dict[str, Any], list[str]]]:
    from app.services.ads.queries import _member_names, mask_phone, workflow_out

    ads = {a.ad_id: a for a in db.scalars(select(AdsMetaAd))}
    linked = _draft_campaigns(db)
    leads = [lead for lead in db.scalars(select(AdsLead).where(AdsLead.ad_id.is_not(None))) if lead.ad_id in ads]  # as /ads/leads
    members = _member_names(db, leads)
    out = []
    for lead in leads:
        ad = ads[lead.ad_id or ""]
        campaign = linked.get(ad.campaign_id)
        created = _parse_meta_time(lead.created_time)
        item = {
            "id": f"ad:{lead.meta_lead_id}", "kind": "ad", "platform": lead.platform, "name": lead.name if reveal else None,
            "phone_masked": mask_phone(lead.phone), "location": None, "pincode": lead.submitted_pincode,
            "source_label": AD_SOURCE_LABELS.get(lead.platform, AD_SOURCE_LABELS[None]),
            "campaign_id": campaign.id if campaign else None, "campaign_name": campaign.name if campaign else ad.campaign_name,
            "ad_name": ad.ad_name or ad.campaign_name, "created_at": _iso(created) or lead.created_time,
            "qualification_status": lead.qualification_status, "esaf_response": lead.esaf_response, "education_ok": lead.education_ok,
            "origin": "ad_form", "assignable": True, "_sort": created,
            **{k: v for k, v in workflow_out(lead, members, reveal=reveal).items() if k in UNIFIED_WORKFLOW_KEYS},
        }
        attr = la.for_lead_form(lead.platform)
        item["_attr"] = la.Attribution(**{**attr.__dict__, "campaign": item["campaign_name"], "ad": item["ad_name"]})
        search = [lead.submitted_pincode, ad.ad_name, ad.campaign_name, campaign.name if campaign else None, lead.meta_lead_id]
        if reveal:  # searching PII would otherwise let a masked role probe names / phones
            search += [lead.name, lead.phone]
        out.append((item, search))
    return out


def _kiosk_items(db: Session, reveal: bool) -> list[tuple[dict[str, Any], list[str]]]:
    """Kiosk Application Form applicants (``ads_website_signups``, synced from the form's admin API).

    Same PII rule as ``/ads/signups`` and the ad leads above: the name only with ``ads:leads``, the phone always masked,
    and the shop address is never listed here."""
    from app.services.ads.queries import mask_phone

    out = []
    for row in db.scalars(select(AdsWebsiteSignup)):
        created = _parse_meta_time(row.submitted_at)
        item = {
            "id": f"kiosk:{row.signup_id}", "kind": "kiosk", "platform": None, "name": row.name if reveal else None,
            "phone_masked": mask_phone(row.mobile), "location": None, "pincode": None, "source_label": KIOSK_SOURCE_LABEL,
            "campaign_id": None, "campaign_name": row.matched_campaign_name or None, "ad_name": None,
            "created_at": _iso(created) or row.submitted_at, "status": None, "qualification_status": None,
            # Applied on the Kiosk Application Form (a website): origin "website"; no NADIA follow-up workflow.
            "esaf_response": None, "education_ok": None, "origin": "website", "assignable": False, "_sort": created,
        }
        attr = la.for_signup(utm_source=row.utm_source, utm_medium=row.utm_medium, utm_campaign=row.utm_campaign,
                             attribution_tier=row.attribution_tier, matched_campaign_name=row.matched_campaign_name, extra=row.extra)
        item["_attr"] = attr
        item["platform"] = attr.platform  # the platform actually recorded (fb / ig), else null
        item["campaign_name"] = attr.campaign
        item["ad_name"] = attr.ad
        search = [attr.campaign, attr.ad, attr.chip, attr.channel, row.signup_id, KIOSK_SOURCE_LABEL]
        if reveal:
            search += [row.name, row.mobile]
        out.append((item, search))
    return out


UNIFIED_WORKFLOW_KEYS = ("status", "assignee_member_id", "assignee_name", "workflow_version", "meta_campaign_id", "meta_adset_id",
                         "campaign_attribution")


def unified_leads(db: Session, ctx: AuthContext, *, platform: str = "all", q: str | None = None, status: str | None = None,
                  qualification: str | None = None, origin: str | None = None, page: int = 1, page_size: int = 50,
                  kiosk_configured: bool = False) -> s.UnifiedLeadsOut:
    """Every filter (search, status, qualification, origin) is applied to the whole workspace before the counts, the
    total and the page are taken, so they always describe the filtered set. Order: newest first, then id (stable)."""
    reveal = ctx.can("ads:leads")
    rows = _instagram_items(db) + _ad_items(db, reveal) + _kiosk_items(db, reveal)
    if origin:
        rows = [r for r in rows if r[0]["origin"] == origin]
    if q:
        needle = q.strip().lower()
        rows = [r for r in rows if any(needle in str(f or "").lower() for f in r[1])]
    if status:
        rows = [r for r in rows if r[0]["status"] == status]
    if qualification == "qualified":
        rows = [r for r in rows if r[0]["qualification_status"] in QUALIFIED_STATUSES]
    elif qualification == "unchecked":  # never assessed: no qualification status recorded yet
        rows = [r for r in rows if not r[0]["qualification_status"]]
    elif qualification:
        rows = [r for r in rows if r[0]["qualification_status"] == qualification]
    items = [r[0] for r in rows]
    # Facebook / Instagram = the ad platform (or Instagram organic); Kiosk form = where they applied. A Kiosk applicant
    # who came from a Meta ad is in both (services/lead_attribution.py).
    counts = s.UnifiedLeadCountsOut(all=len(items), facebook=sum(1 for i in items if i["_attr"].tab == "facebook"),
                                    instagram=sum(1 for i in items if i["_attr"].tab == "instagram"),
                                    kiosk=sum(1 for i in items if i["kind"] == "kiosk"))
    breakdown = s.LeadAttributionCountsOut(**la.breakdown([(i["kind"], i["_attr"]) for i in items]))
    if platform in ("facebook", "instagram"):
        items = [i for i in items if i["_attr"].tab == platform]
    elif platform == "kiosk":
        items = [i for i in items if i["kind"] == "kiosk"]
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    items.sort(key=lambda i: (i["_sort"] or epoch, i["id"]), reverse=True)
    start = (page - 1) * page_size
    window = [s.UnifiedLeadOut(**{k: v for k, v in i.items() if not k.startswith("_")}, attribution=_attribution_out(i["_attr"]))
              for i in items[start:start + page_size]]
    return s.UnifiedLeadsOut(items=window, total=len(items), counts=counts, attribution_counts=breakdown, page=page,
                             page_size=page_size, kiosk_configured=kiosk_configured)


def _attribution_out(a: la.Attribution) -> s.LeadAttributionOut:
    return s.LeadAttributionOut(meta_ad=a.meta_ad, counted_under=a.tab, placement=a.placement, certainty=a.certainty, chip=a.chip,
                                evidence=a.evidence, channel=a.channel, campaign=a.campaign, ad=a.ad)


# ============================================================================= dashboard summary
KPI_KEYS = ("reach", "impressions", "engagement_rate", "leads", "qualified_leads", "ad_spend_inr", "cost_per_lead_inr", "followers", "ad_leads",
            "website_signups", "cost_per_signup_inr")
FACEBOOK_PAGE_DAYS = 30
LIVE_PAGE_STATUSES = ("connected", "action_required")


def _add(*values: int | float | None) -> int | float | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _rate(numerator: int | float | None, denominator: int | float | None) -> float | None:
    if numerator is None or not denominator:
        return None
    return round(numerator / denominator * 100, 2)


def _instagram_organic(db: Session) -> dict[str, Any] | None:
    """Latest synced 28-day totals of every connected Instagram account. None = no connected account."""
    connections = list(db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected)))
    if not connections:
        return None
    totals: dict[str, int | None] = {"reach": None, "views": None, "total_interactions": None}
    followers: int | None = None
    for c in connections:
        followers = _add(followers, c.followers_count)  # type: ignore[assignment]
        newest = db.scalar(select(func.max(InstagramAccountInsight.range_end)).where(
            InstagramAccountInsight.connection_id == c.id, InstagramAccountInsight.metric_type == "total_value"))
        if newest is None:
            continue
        for row in db.scalars(select(InstagramAccountInsight).where(
                InstagramAccountInsight.connection_id == c.id, InstagramAccountInsight.metric_type == "total_value",
                InstagramAccountInsight.range_end == newest, InstagramAccountInsight.status == "ok",
                InstagramAccountInsight.metric.in_(tuple(totals)))):
            totals[row.metric] = _add(totals[row.metric], row.value)  # type: ignore[assignment]
    return {"reach": totals["reach"], "impressions": totals["views"], "engagements": totals["total_interactions"], "followers": followers}


def _ads_by_platform(db: Session) -> dict[str, dict[str, Any]] | None:
    """Synced Meta ads: totals and the publisher-platform breakdown, plus lead-form leads per platform. None = no ads synced."""
    ads = list(db.scalars(select(AdsMetaAd)))
    if not ads:
        return None

    def num(value: Any) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    out: dict[str, dict[str, Any]] = {k: {"reach": 0, "impressions": 0, "spend": 0.0} for k in ("all", "facebook", "instagram")}
    for ad in ads:
        m = ad.metrics or {}
        out["all"]["reach"] += int(num(m.get("reach")))
        out["all"]["impressions"] += int(num(m.get("impressions")))
        out["all"]["spend"] += num(m.get("spend"))
    # Per platform from the publisher_platform breakdown (messenger / audience network count as facebook).
    split = platform_split.empty_totals()
    for ad in ads:
        platform_split.add_breakdown(split, (ad.breakdowns or {}).get("platform"))
    for key in ("facebook", "instagram"):
        for field in ("reach", "impressions", "spend"):
            out[key][field] = split[key][field]
    # M-16 / M-2: unique people are never added across ads or placements; a figure stays only when one row reported it.
    out["all"]["reach"] = out["all"]["reach"] if len(ads) == 1 and (ads[0].metrics or {}).get("reach") is not None else None
    for key in ("facebook", "instagram"):
        if split[key]["reach_rows"] != 1:
            out[key]["reach"] = None
    shown = {a.ad_id for a in ads}
    lead_rows = db.execute(select(AdsLead.platform, AdsLead.qualification_status, AdsLead.ad_id).where(AdsLead.ad_id.is_not(None))).all()
    for key in out:
        mine = [r for r in lead_rows if r.ad_id in shown and (key == "all" or r.platform == key)]
        out[key]["leads"] = len(mine)
        out[key]["qualified"] = sum(1 for r in mine if r.qualification_status in QUALIFIED_STATUSES)
        out[key]["spend"] = round(out[key]["spend"], 2)
    # Kiosk website sign-ups from Meta ads, by the platform their link's {{placement}} names (platform_split.signup_platform).
    signups = platform_split.signup_counts(platform_split.load_signups(db))
    out["facebook"]["website_signups"], out["instagram"]["website_signups"] = signups["facebook"], signups["instagram"]
    out["all"]["website_signups"] = sum(signups.values())
    out["all"]["signups_platform_unknown"] = signups[platform_split.UNKNOWN]
    return out


def _facebook_page(db: Session) -> dict[str, Any] | None:
    """Facebook Page numbers from Part B's tables (``facebook_pages`` / ``facebook_page_daily``), last 30 days. None when the
    module or its tables do not exist yet, or no Page is connected. Column names are looked up defensively."""
    try:
        from app.models import facebook as fb  # Part B (may not exist yet)
    except Exception:  # noqa: BLE001 — module missing or broken: the source is simply unavailable
        return None
    page_model = getattr(fb, "FacebookPage", None)
    daily_model = getattr(fb, "FacebookPageDaily", None)
    if page_model is None:
        return None
    try:
        with db.begin_nested():  # a missing table must not poison the request's transaction
            # Live Pages (Part B): connected, or connected but needing a permission fix.
            pages = [p for p in db.scalars(select(page_model)) if str(ev(getattr(p, "status", "connected"))) in LIVE_PAGE_STATUSES]
            if not pages:
                return None
            followers = _add(*[getattr(p, "followers_count", None) for p in pages])
            sums: dict[str, int | None] = {"reach": None, "impressions": None, "engagements": None}
            if daily_model is not None:
                table = daily_model.__table__
                page_fk = next((c.name for c in table.columns if any(fk.column.table.name == page_model.__tablename__ for fk in c.foreign_keys)), None)
                day_col = next((n for n in ("date", "day", "metric_date") if n in table.c), None)
                if page_fk and day_col:
                    since = date.today() - timedelta(days=FACEBOOK_PAGE_DAYS - 1)
                    page_ids = [p.id for p in pages]
                    for metric in sums:
                        if metric in table.c:
                            sums[metric] = db.scalar(select(func.sum(getattr(daily_model, metric))).where(
                                getattr(daily_model, page_fk).in_(page_ids), getattr(daily_model, day_col) >= since))
                            if sums[metric] is not None:
                                sums[metric] = int(sums[metric])
    except Exception as exc:  # noqa: BLE001 — table not migrated yet, or a column we do not know
        logger.info("facebook page summary unavailable: %s", exc.__class__.__name__)
        return None
    return {"followers": followers, **sums}


def _engagement_parts(*sources: dict[str, Any] | None) -> tuple[int | None, int | None]:
    """(engagements, reach) summed over the organic sources that report engagements."""
    with_eng = [src for src in sources if src is not None and src.get("engagements") is not None]
    return _add(*[src["engagements"] for src in with_eng]), _add(*[src.get("reach") for src in with_eng])  # type: ignore[return-value]


def _kpis(**values: Any) -> s.DashboardKpisOut:
    return s.DashboardKpisOut(**{k: values.get(k) for k in KPI_KEYS})


def dashboard_summary(db: Session, *, platform: str = "all") -> s.DashboardSummaryOut:
    ig = _instagram_organic(db)
    ads = _ads_by_platform(db)
    page = _facebook_page(db)
    ig_leads = list(db.execute(select(Lead.qualification_status)).scalars())
    ig_lead_count = len(ig_leads)
    ig_qualified = sum(1 for st in ig_leads if st in QUALIFIED_STATUSES)

    def ad(key: str, field: str) -> Any:
        return ads[key][field] if ads is not None else None

    def cpl(key: str) -> float | None:
        spend, leads = ad(key, "spend"), ad(key, "leads")
        return round(spend / leads, 2) if spend is not None and leads else None

    def cps(key: str) -> float | None:
        spend, signups = ad(key, "spend"), ad(key, "website_signups")
        return round(spend / signups, 2) if spend is not None and signups else None

    facebook = _kpis(
        reach=_add(page and page["reach"], ad("facebook", "reach")), impressions=_add(page and page["impressions"], ad("facebook", "impressions")),
        engagement_rate=_rate(page and page["engagements"], page and page["reach"]),
        leads=ad("facebook", "leads"), qualified_leads=ad("facebook", "qualified"), ad_spend_inr=ad("facebook", "spend"),
        cost_per_lead_inr=cpl("facebook"), followers=page and page["followers"], ad_leads=ad("facebook", "leads"),
        website_signups=ad("facebook", "website_signups"), cost_per_signup_inr=cps("facebook"))
    instagram = _kpis(
        reach=_add(ig and ig["reach"], ad("instagram", "reach")), impressions=_add(ig and ig["impressions"], ad("instagram", "impressions")),
        engagement_rate=_rate(ig and ig["engagements"], ig and ig["reach"]),
        leads=_add(ig_lead_count, ad("instagram", "leads")), qualified_leads=_add(ig_qualified, ad("instagram", "qualified")),
        ad_spend_inr=ad("instagram", "spend"), cost_per_lead_inr=cpl("instagram"), followers=ig and ig["followers"],
        ad_leads=ad("instagram", "leads"),
        website_signups=ad("instagram", "website_signups"), cost_per_signup_inr=cps("instagram"))
    combined = _kpis(
        reach=_add(ig and ig["reach"], page and page["reach"], ad("all", "reach")),
        impressions=_add(ig and ig["impressions"], page and page["impressions"], ad("all", "impressions")),
        engagement_rate=_rate(*_engagement_parts(ig, page)),
        leads=_add(ig_lead_count, ad("all", "leads")), qualified_leads=_add(ig_qualified, ad("all", "qualified")),
        ad_spend_inr=ad("all", "spend"), cost_per_lead_inr=cpl("all"),
        followers=_add(ig and ig["followers"], page and page["followers"]), ad_leads=ad("all", "leads"),
        website_signups=ad("all", "website_signups"), cost_per_signup_inr=cps("all"))
    kpis = {"all": combined, "facebook": facebook, "instagram": instagram}[platform]
    notes = ["Reach and impressions add organic (Instagram account / Facebook Page) and paid (Meta ads) numbers, so a person "
             "reached both ways counts twice.",
             "Instagram account numbers are the last synced 28 days, the Facebook Page the last 30 days, ads their lifetime totals.",
             "Cost per lead uses lead-form leads only (ad spend ÷ Meta lead-form leads).",
             "Website sign-ups are Kiosk form sign-ups from Meta ads; each counts on the platform its ad link's placement names "
             "(sign-ups without a placement are in All only).",
             "Ad leads are the lead-form leads stored in NADIA for synced ads (the ones on the Leads page), not a count reported "
             "by Meta."]
    if ads is not None and ads["all"]["leads"] > ads["facebook"]["leads"] + ads["instagram"]["leads"]:
        notes.append("Some ad leads have no platform yet (Meta did not say, or they predate the next sync): they count under All only.")
    return s.DashboardSummaryOut(
        platform=platform, kpis=kpis, by_platform=s.DashboardByPlatformOut(facebook=facebook, instagram=instagram),
        sources=s.DashboardSourcesOut(instagram=ig is not None, facebook_ads=ads is not None, facebook_page=page is not None), notes=notes,
        signups_platform_unknown=ad("all", "signups_platform_unknown"))
