"""Live dashboard figures (Unit 11, METRICS-1 Wave 1): ``GET /dashboard/metrics``, ``/dashboard/growth``, ``/dashboard/best-posts``.

Rules (docs/METRICS.md §3.1):

* **Period.** ``days`` complete calendar days in the workspace's timezone, ending *yesterday* (today is still being
  counted by Meta). Every period sum uses exactly these dates.
* **Unique counts are never added.** Reach is shown per source and only where Meta reported it for the whole period:
  Instagram's 28-day ``total_value`` (only when ``days == 28``); a Facebook Page's reach only per day (Growth).
* **Views are not impressions.** Instagram ``views`` and the Facebook Page's media views are shown per source and never
  added to ad impressions.
* **No zero-fill.** A missing value is ``unavailable`` with a reason; a sum with missing days or sources is ``partial``
  and names them. ``0`` means Meta reported 0.
* **Ads** are lifetime totals at the last sync (no stored daily ad values yet: P1-14), grouped by the ad account's
  currency and never added across currencies. CTR and CPC use all clicks; cost per ad lead uses only the spend of ads
  with a lead form (M-23). An ad whose insights read failed (``metrics.insights_status == "failed"``) is excluded and
  named, never counted as 0.
* **Leads** are counted once per stored record (distinct ids), dated by when the person became a lead.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (AdsLead, AdsMetaAd, FacebookPage, FacebookPageDaily, FacebookPost, InstagramAccountInsight,
                        InstagramConnection, InstagramMedia, InstagramMediaInsight, Lead)
from app.models.enums import IgConnectionStatus
from app.schemas import dashboard as s
from app.services.ads.hierarchy import leads_of
from app.services.ads.platform_split import PLATFORM_OF_PLACEMENT
from app.services.common import bound_workspace
from app.agents.funnel_roi import normalise_phone
from app.services.qualification import QUALIFIED_STATUSES

PERIOD_DAYS = (7, 28, 30, 90)
IG_TOTAL_DAYS = 28  # services/instagram/sync.py ACCOUNT_RANGE_DAYS: the only window Instagram account totals are stored for
FACEBOOK_STALE_HOURS = 48  # Page insights are read once a day
BEST_POSTS_LIMIT = 5
IG_MEDIA_INSIGHT = {"reach": "reach", "shares": "shares", "saves": "saved", "views": "views"}


# ------------------------------------------------------------------------------------------------ helpers
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _zone(name: str | None) -> ZoneInfo:
    """The workspace timezone. Stored as a label such as ``Asia/Kolkata (IST, UTC+05:30)``: the IANA name is its first
    word. Unknown or empty → UTC (and the period says so)."""
    for candidate in ((name or "").strip(), (name or "").strip().split(" ", 1)[0]):
        if not candidate:
            continue
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return ZoneInfo("UTC")


@dataclass(frozen=True)
class Period:
    days: int
    date_from: date
    date_to: date
    tz: ZoneInfo

    @property
    def start(self) -> datetime:
        return datetime.combine(self.date_from, time.min, self.tz)

    @property
    def end(self) -> datetime:  # exclusive
        return datetime.combine(self.date_to + timedelta(days=1), time.min, self.tz)

    def dates(self) -> list[date]:
        return [self.date_from + timedelta(days=i) for i in range(self.days)]

    def out(self) -> s.DashboardPeriodOut:
        return s.DashboardPeriodOut(days=self.days, date_from=self.date_from, date_to=self.date_to, timezone=self.tz.key)


def period(db: Session, days: int, now: datetime | None = None) -> Period:
    tz = _zone(bound_workspace(db).timezone)
    today = (now or _now()).astimezone(tz).date()
    date_to = today - timedelta(days=1)
    return Period(days, date_to - timedelta(days=days - 1), date_to, tz)


# Refresh policy: stale after twice the configured sync interval, at least 24 h; Facebook Page insights (daily) after 48 h.
# Set from the app settings per request (``configure``); the defaults are the Settings defaults (360 / 60 minutes).
_INTERVAL_MINUTES = {"instagram": 360, "meta_ads": 60}


def configure(settings) -> None:
    _INTERVAL_MINUTES["instagram"] = settings.instagram_sync_interval_minutes
    _INTERVAL_MINUTES["meta_ads"] = settings.meta_ads_sync_interval_minutes


def _stale_hours(platform: str) -> float:
    if platform in _INTERVAL_MINUTES:
        return max(24.0, 2 * _INTERVAL_MINUTES[platform] / 60)
    return float(FACEBOOK_STALE_HOURS)


def _is_stale(platform: str, at: datetime | None, now: datetime) -> bool:
    return at is not None and now - at > timedelta(hours=_stale_hours(platform))


def _reported(value: float | None, at: datetime | None, platform: str, now: datetime) -> s.DashboardMetricOut:
    return s.DashboardMetricOut(value=value, status="reported", captured_at=at, stale=_is_stale(platform, at, now))


def _unavailable(reason: str, missing: list[s.MissingSourceOut] | None = None) -> s.DashboardMetricOut:
    return s.DashboardMetricOut(value=None, status="unavailable", reason=reason, missing=missing or [])


NOT_APPLICABLE = s.DashboardMetricOut(value=None, status="not_applicable")


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ratio(num: float | None, den: float | None, *, scale: float = 1.0, reason: str, at: datetime | None, platform: str,
           now: datetime, partial: bool = False, missing: list | None = None) -> s.DashboardMetricOut:
    if num is None or den is None:
        return _unavailable(reason)
    if den == 0:
        return _unavailable(reason)
    out = _reported(round(num / den * scale, 4), at, platform, now)
    if partial:
        out.status, out.missing = "partial", list(missing or [])
    return out


# ------------------------------------------------------------------------------------------------ sources
def _ig_connections(db: Session) -> list[InstagramConnection]:
    has_rows = select(InstagramAccountInsight.connection_id).distinct()
    return list(db.scalars(select(InstagramConnection)
                           .where(or_(InstagramConnection.status != IgConnectionStatus.disconnected, InstagramConnection.id.in_(has_rows)))
                           .order_by(InstagramConnection.username, InstagramConnection.id)))


def _fb_pages(db: Session) -> list[FacebookPage]:
    has_rows = select(FacebookPageDaily.page_id).distinct()
    return list(db.scalars(select(FacebookPage).where(or_(FacebookPage.status != "disconnected", FacebookPage.id.in_(has_rows)))
                           .order_by(FacebookPage.name, FacebookPage.id)))


def _ad_accounts(ads: list[AdsMetaAd]) -> dict[str, tuple[str | None, datetime | None]]:
    out: dict[str, tuple[str | None, datetime | None]] = {}
    for ad in ads:
        key = ad.account_id or "unknown"
        name, seen = out.get(key, (None, None))
        out[key] = (ad.account_name or name, max(filter(None, (seen, ad.last_seen_at)), default=None))
    return out


# ------------------------------------------------------------------------------------------------ Instagram
def _ig_totals(db: Session, conn_id: str) -> dict[str, InstagramAccountInsight]:
    """Newest 28-day ``total_value`` row per metric (whatever its status)."""
    newest = (select(InstagramAccountInsight.metric, func.max(InstagramAccountInsight.captured_at).label("at"))
              .where(InstagramAccountInsight.connection_id == conn_id, InstagramAccountInsight.metric_type == "total_value")
              .group_by(InstagramAccountInsight.metric).subquery())
    rows = db.scalars(select(InstagramAccountInsight)
                      .join(newest, (InstagramAccountInsight.metric == newest.c.metric) & (InstagramAccountInsight.captured_at == newest.c.at))
                      .where(InstagramAccountInsight.connection_id == conn_id, InstagramAccountInsight.metric_type == "total_value"))
    return {r.metric: r for r in rows}


def _ig_total_metric(row: InstagramAccountInsight | None, p: Period, now: datetime) -> s.DashboardMetricOut:
    if p.days != IG_TOTAL_DAYS:
        return _unavailable("period_not_supported")
    if row is None:
        return _unavailable("not_synced")
    if row.status != "ok" or row.value is None:
        return _unavailable("not_collected")
    return _reported(float(row.value), row.captured_at, "instagram", now)


def _instagram_source(db: Session, c: InstagramConnection, p: Period, now: datetime) -> s.OrganicSourceKpisOut:
    totals = _ig_totals(db, c.id)
    reach = _ig_total_metric(totals.get("reach"), p, now)
    interactions = _ig_total_metric(totals.get("total_interactions"), p, now)
    if reach.status == "reported" and interactions.status == "reported":
        rate = _ratio(interactions.value, reach.value, scale=100, reason="no_reach", at=min(filter(None, (reach.captured_at, interactions.captured_at))),
                      platform="instagram", now=now)
    else:
        rate = _unavailable(reach.reason if reach.status != "reported" else interactions.reason or "not_synced")
    followers = (_reported(float(c.followers_count), c.last_synced_at, "instagram", now) if c.followers_count is not None
                 else _unavailable("not_synced"))
    return s.OrganicSourceKpisOut(platform="instagram", account_id=c.id, name=f"@{c.username}", followers=followers,
                                  new_followers=_unavailable("not_collected"), reach=reach,
                                  views=_ig_total_metric(totals.get("views"), p, now), interactions=interactions, engagement_rate=rate)


# ------------------------------------------------------------------------------------------------ Facebook Page
def _fb_days(db: Session, page_id: str, p: Period) -> dict[date, FacebookPageDaily]:
    return {r.date: r for r in db.scalars(select(FacebookPageDaily).where(FacebookPageDaily.page_id == page_id,
                                                                         FacebookPageDaily.date >= p.date_from, FacebookPageDaily.date <= p.date_to))}


def _fb_sum(days: dict[date, FacebookPageDaily], attr: str, p: Period, page: FacebookPage, now: datetime) -> s.DashboardMetricOut:
    """An additive daily count summed over the period; partial when some days have no reported value."""
    values = [(getattr(r, attr), r.captured_at) for d, r in days.items() if getattr(r, attr) is not None]
    if not values:
        return _unavailable("not_synced")
    at = max(a for _, a in values)
    out = _reported(float(sum(v for v, _ in values)), at, "facebook", now)
    if len(values) < p.days:
        out.status = "partial"
        out.missing = [s.MissingSourceOut(platform="facebook", account_id=page.id, name=page.name, reason="not_synced")]
    return out


def _facebook_source(db: Session, page: FacebookPage, p: Period, now: datetime) -> s.OrganicSourceKpisOut:
    days = _fb_days(db, page.id, p)
    with_followers = sorted((d for d, r in days.items() if r.followers is not None), reverse=True)
    if with_followers:
        r = days[with_followers[0]]
        followers = _reported(float(r.followers), r.captured_at, "facebook", now)
    elif page.followers_count is not None:
        followers = _reported(float(page.followers_count), page.last_synced_at, "facebook", now)
    else:
        followers = _unavailable("not_synced")
    return s.OrganicSourceKpisOut(platform="facebook", account_id=page.id, name=page.name, followers=followers,
                                  new_followers=_fb_sum(days, "new_followers", p, page, now),
                                  reach=_unavailable("not_additive"),  # daily unique counts: never added (see Growth)
                                  views=_fb_sum(days, "impressions", p, page, now),
                                  interactions=_fb_sum(days, "engagements", p, page, now),
                                  engagement_rate=_unavailable("not_additive"))


# ------------------------------------------------------------------------------------------------ ads
@dataclass
class _AdTotals:
    ads: int = 0
    spend: float = 0.0
    impressions: float = 0.0
    clicks: float = 0.0
    lead_spend: float = 0.0
    lead_ad_ids: set[str] = field(default_factory=set)
    has_lead_ads: bool = False
    missing: list[s.MissingSourceOut] = field(default_factory=list)
    seen: datetime | None = None
    reported_leads: float = 0.0


def _ad_values(ad: AdsMetaAd, platform: str) -> dict[str, float] | None:
    """Lifetime spend / impressions / clicks of one ad for ``platform`` (all = the ad's totals). None = not reported."""
    m = ad.metrics or {}
    if platform == "all":
        return {k: _num(m.get(k)) or 0.0 for k in ("spend", "impressions", "clicks", "leads")}
    rows = (ad.breakdowns or {}).get("platform")
    if not rows:
        return None
    out = {"spend": 0.0, "impressions": 0.0, "clicks": 0.0, "leads": 0.0}
    for row in rows:
        if PLATFORM_OF_PLACEMENT.get(str(row.get("publisher_platform") or "").lower()) != platform:
            continue
        for k in ("spend", "impressions", "clicks"):
            out[k] += _num(row.get(k)) or 0.0
        actions = {str(a.get("action_type")): _num(a.get("value")) or 0.0 for a in (row.get("actions") or []) if isinstance(a, dict)}
        out["leads"] += leads_of(actions)
    return out


def _ads(db: Session, ads: list[AdsMetaAd], platform: str, now: datetime) -> list[s.AdsCurrencyKpisOut]:
    groups: dict[str | None, _AdTotals] = defaultdict(_AdTotals)
    for ad in ads:
        m = ad.metrics or {}
        currency = (m.get("account_currency") or None)
        g = groups[currency]
        g.seen = max(filter(None, (g.seen, ad.last_seen_at)), default=None)
        if m.get("insights_status") == "failed":
            g.missing.append(s.MissingSourceOut(platform="meta_ads", account_id=ad.ad_id, name=ad.ad_name, reason="insights_failed"))
            continue
        values = _ad_values(ad, platform)
        if values is None:
            g.missing.append(s.MissingSourceOut(platform="meta_ads", account_id=ad.ad_id, name=ad.ad_name, reason="breakdown_missing"))
            continue
        g.ads += 1
        g.spend += values["spend"]
        g.impressions += values["impressions"]
        g.clicks += values["clicks"]
        if ad.lead_form_id:
            g.has_lead_ads = True
            g.lead_spend += values["spend"]
            g.lead_ad_ids.add(ad.ad_id)
            g.reported_leads += values["leads"]

    out = []
    for currency, g in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or "")):
        partial = bool(g.missing)

        def metric(value: float) -> s.DashboardMetricOut:
            m = _reported(round(value, 2), g.seen, "meta_ads", now)
            if partial:
                m.status, m.missing = "partial", list(g.missing)
            return m

        if g.ads == 0:
            reason = g.missing[0].reason if g.missing else "not_synced"
            empty = _unavailable(reason, g.missing)
            out.append(s.AdsCurrencyKpisOut(currency=currency, ads=0, spend=empty, impressions=empty, clicks=empty,
                                            ctr_all_clicks=empty, cpc_all_clicks=empty, lead_ad_spend=empty, ad_leads=empty,
                                            cost_per_ad_lead=empty))
            continue
        lead_q = select(func.count(func.distinct(AdsLead.id))).where(AdsLead.ad_id.in_(g.lead_ad_ids))
        if platform != "all":
            lead_q = lead_q.where(AdsLead.platform == platform)
        leads = float(db.scalar(lead_q) or 0) if g.lead_ad_ids else 0.0
        # Meta's lead download can return nothing (app mode / Leads Access) while its insights still count the leads:
        # then the Meta-reported count is used, so cost per lead is not blank while leads exist on Meta.
        if leads == 0 and g.reported_leads > 0:
            leads = float(g.reported_leads)
        if not g.has_lead_ads:
            lead_spend = ad_leads = cpl = _unavailable("no_lead_ads")
        else:
            lead_spend, ad_leads = metric(g.lead_spend), metric(leads)
            cpl = _ratio(g.lead_spend, leads, reason="no_leads", at=g.seen, platform="meta_ads", now=now, partial=partial, missing=g.missing)
        out.append(s.AdsCurrencyKpisOut(
            currency=currency, ads=g.ads, spend=metric(g.spend), impressions=metric(g.impressions), clicks=metric(g.clicks),
            ctr_all_clicks=_ratio(g.clicks, g.impressions, scale=100, reason="no_impressions", at=g.seen, platform="meta_ads", now=now,
                                  partial=partial, missing=g.missing),
            cpc_all_clicks=_ratio(g.spend, g.clicks, reason="no_clicks", at=g.seen, platform="meta_ads", now=now, partial=partial,
                                  missing=g.missing),
            lead_ad_spend=lead_spend, ad_leads=ad_leads, cost_per_ad_lead=cpl))
    return out


# ------------------------------------------------------------------------------------------------ leads
def _lead_time(created_time: str | None, created_at: datetime) -> datetime:
    """When the person became a lead: Meta's ``created_time`` (ISO 8601) when readable, else when NADIA stored it."""
    if created_time:
        try:
            parsed = datetime.fromisoformat(created_time.replace("Z", "+00:00"))
            if len(created_time) >= 5 and created_time[-5] in "+-" and created_time[-3] != ":":  # +0000 → +00:00
                parsed = datetime.fromisoformat(f"{created_time[:-2]}:{created_time[-2:]}")
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return created_at


def _person(lead_id: str, phone: str | None) -> str:
    """One person per normalised Indian mobile number (the funnel-ROI rule); no usable number = this submission alone."""
    number = normalise_phone(phone)
    return f"phone:{number}" if number else f"lead:{lead_id}"


def _leads(db: Session, p: Period, platform: str, now: datetime) -> s.DashboardLeadsOut:
    conv_ids: set[str] = set()
    conv_strong: set[str] = set()
    if platform in ("all", "instagram"):
        for lead_id, quality in db.execute(select(Lead.id, Lead.qualification_status)
                                           .where(Lead.created_at >= p.start, Lead.created_at < p.end)):
            conv_ids.add(lead_id)
            if quality in QUALIFIED_STATUSES:
                conv_strong.add(lead_id)
    submissions: set[str] = set()
    people: dict[str | None, set[str]] = defaultdict(set)   # platform → persons
    all_people: set[str] = set()
    strong_people: set[str] = set()
    for lead_id, created_time, created_at, lead_platform, quality, phone in db.execute(
            select(AdsLead.id, AdsLead.created_time, AdsLead.created_at, AdsLead.platform, AdsLead.qualification_status, AdsLead.phone)
            # The lead list's definition (X-3, /ads/leads): leads assigned to a stored ad.
            .where(AdsLead.ad_id.in_(select(AdsMetaAd.ad_id)))):
        if not (p.start <= _lead_time(created_time, created_at) < p.end):
            continue
        if platform != "all" and lead_platform != platform:
            continue
        person = _person(lead_id, phone)
        submissions.add(lead_id)
        people[lead_platform].add(person)
        all_people.add(person)
        if quality in QUALIFIED_STATUSES:
            strong_people.add(person)

    def count(n: int) -> s.DashboardMetricOut:
        return s.DashboardMetricOut(value=float(n), status="reported", captured_at=now)

    return s.DashboardLeadsOut(
        total=count(len(conv_ids) + len(all_people)), total_is_upper_bound=bool(conv_ids) and bool(all_people),
        instagram_conversations=count(len(conv_ids)) if platform in ("all", "instagram") else NOT_APPLICABLE,
        ad_lead_submissions=count(len(submissions)), ad_lead_people=count(len(all_people)),
        duplicate_submissions=count(len(submissions) - len(all_people)),
        ad_leads_facebook=count(len(people["facebook"])) if platform in ("all", "facebook") else NOT_APPLICABLE,
        ad_leads_instagram=count(len(people["instagram"])) if platform in ("all", "instagram") else NOT_APPLICABLE,
        ad_leads_platform_unknown=count(len(people[None])) if platform == "all" else NOT_APPLICABLE,
        strongly_qualified=count(len(conv_strong) + len(strong_people)))


# ------------------------------------------------------------------------------------------------ endpoints
def period_between(db: Session, date_from: date, date_to: date) -> Period:
    """P2-3: an explicit calendar period (inclusive, workspace timezone), e.g. a scheduled report's week or month."""
    if date_to < date_from:
        raise ValueError("date_to is before date_from")
    return Period((date_to - date_from).days + 1, date_from, date_to, _zone(bound_workspace(db).timezone))


def metrics(db: Session, *, platform: str = "all", days: int = 28, now: datetime | None = None,
            p: Period | None = None) -> s.DashboardMetricsOut:
    """``p`` (P2-3): an explicit period instead of the last ``days`` complete days."""
    now = now or _now()
    p = p or period(db, days, now)
    sources: list[s.DashboardSourceOut] = []
    organic: list[s.OrganicSourceKpisOut] = []
    if platform in ("all", "instagram"):
        for c in _ig_connections(db):
            sources.append(s.DashboardSourceOut(platform="instagram", account_id=c.id, name=f"@{c.username}", status=str(c.status),
                                                last_synced_at=c.last_synced_at, stale=_is_stale("instagram", c.last_synced_at, now)))
            organic.append(_instagram_source(db, c, p, now))
    if platform in ("all", "facebook"):
        for page in _fb_pages(db):
            sources.append(s.DashboardSourceOut(platform="facebook", account_id=page.id, name=page.name, status=page.status,
                                                last_synced_at=page.last_synced_at, stale=_is_stale("facebook", page.last_synced_at, now)))
            organic.append(_facebook_source(db, page, p, now))
    ads = list(db.scalars(select(AdsMetaAd).order_by(AdsMetaAd.ad_id)))
    for account_id, (name, seen) in _ad_accounts(ads).items():
        sources.append(s.DashboardSourceOut(platform="meta_ads", account_id=account_id, name=name, status="synced", last_synced_at=seen,
                                            stale=_is_stale("meta_ads", seen, now)))
    return s.DashboardMetricsOut(platform=platform, period=p.out(), sources=sources, organic=organic,
                                 ads=_ads(db, ads, platform, now) if ads else [], leads=_leads(db, p, platform, now))


def growth(db: Session, *, days: int = 28, now: datetime | None = None) -> s.DashboardGrowthOut:
    """Daily values per source, never added across sources; a day without a reported value is a gap (null), not 0."""
    now = now or _now()
    p = period(db, days, now)
    dates = p.dates()
    series: list[s.GrowthSeriesOut] = []
    for c in _ig_connections(db):
        by_day: dict[date, tuple[datetime, int | None]] = {}
        for r in db.scalars(select(InstagramAccountInsight).where(
                InstagramAccountInsight.connection_id == c.id, InstagramAccountInsight.metric == "reach",
                InstagramAccountInsight.metric_type == "time_series", InstagramAccountInsight.range_start >= p.start,
                InstagramAccountInsight.range_start < p.end)):
            d = r.range_start.astimezone(p.tz).date()
            if d not in by_day or r.captured_at > by_day[d][0]:
                by_day[d] = (r.captured_at, r.value if r.status == "ok" else None)
        series.append(s.GrowthSeriesOut(platform="instagram", account_id=c.id, name=f"@{c.username}", metric="reach",
                                        points=[s.GrowthPointOut(date=d, value=by_day[d][1] if d in by_day else None) for d in dates]))
    for page in _fb_pages(db):
        days_rows = _fb_days(db, page.id, p)
        for metric, attr in (("followers", "followers"), ("reach", "reach"), ("views", "impressions")):
            series.append(s.GrowthSeriesOut(platform="facebook", account_id=page.id, name=page.name, metric=metric,
                                            points=[s.GrowthPointOut(date=d, value=getattr(days_rows[d], attr) if d in days_rows else None)
                                                    for d in dates]))
    return s.DashboardGrowthOut(period=p.out(), series=series)


def _latest_media_values(db: Session, media_ids: list[str], metric: str) -> dict[str, tuple[int | None, datetime]]:
    if not media_ids:
        return {}
    newest = (select(InstagramMediaInsight.media_id, func.max(InstagramMediaInsight.captured_at).label("at"))
              .where(InstagramMediaInsight.media_id.in_(media_ids), InstagramMediaInsight.metric == metric)
              .group_by(InstagramMediaInsight.media_id).subquery())
    rows = db.execute(select(InstagramMediaInsight.media_id, InstagramMediaInsight.value, InstagramMediaInsight.captured_at)
                      .join(newest, (InstagramMediaInsight.media_id == newest.c.media_id) & (InstagramMediaInsight.captured_at == newest.c.at))
                      .where(InstagramMediaInsight.metric == metric))
    return {media_id: (value, at) for media_id, value, at in rows}


def best_posts(db: Session, *, days: int = 28, metric: str = "reach", now: datetime | None = None) -> s.DashboardBestPostsOut:
    """Top posts per platform published in the period, ranked by one reported metric. Platforms are ranked separately
    (their metrics are defined differently); posts without a value are counted in ``excluded``, never ranked as 0."""
    now = now or _now()
    p = period(db, days, now)
    platforms: list[s.BestPostsPlatformOut] = []

    ig_rows = db.execute(select(InstagramMedia, InstagramConnection.username)
                         .join(InstagramConnection, InstagramConnection.id == InstagramMedia.connection_id)
                         .where(InstagramMedia.removed_at.is_(None), InstagramMedia.posted_at >= p.start, InstagramMedia.posted_at < p.end)).all()
    if ig_rows:
        ranked, excluded = [], 0
        insight = (_latest_media_values(db, [m.id for m, _ in ig_rows], IG_MEDIA_INSIGHT[metric]) if metric in IG_MEDIA_INSIGHT else {})
        for m, username in ig_rows:
            if metric == "likes":
                value, at = m.like_count, m.last_seen_at
            elif metric == "comments":
                value, at = m.comments_count, m.last_seen_at
            else:
                value, at = insight.get(m.id, (None, None))
            if value is None:
                excluded += 1
                continue
            ranked.append(s.BestPostOut(id=m.id, platform="instagram", account_name=f"@{username}", caption=m.caption,
                                        thumbnail_url=m.thumbnail_url or m.media_url, permalink=m.permalink, posted_at=m.posted_at,
                                        metric_value=float(value), captured_at=at))
        ranked.sort(key=lambda x: (-x.metric_value, -(x.posted_at.timestamp() if x.posted_at else 0), x.id))
        platforms.append(s.BestPostsPlatformOut(platform="instagram", items=ranked[:BEST_POSTS_LIMIT], excluded=excluded))

    fb_rows = db.execute(select(FacebookPost, FacebookPage.name).join(FacebookPage, FacebookPage.id == FacebookPost.page_id)
                         .where(FacebookPost.status == "published", FacebookPost.created_time >= p.start, FacebookPost.created_time < p.end)).all()
    if fb_rows:
        if metric not in ("reach", "likes", "comments", "shares"):  # Facebook posts store no saves; post views ≠ Instagram views
            platforms.append(s.BestPostsPlatformOut(platform="facebook", items=[], excluded=0, not_applicable=True))
        else:
            ranked, excluded = [], 0
            for post, page_name in fb_rows:
                value = getattr(post, metric)
                if value is None:
                    excluded += 1
                    continue
                ranked.append(s.BestPostOut(id=post.id, platform="facebook", account_name=page_name, caption=post.message,
                                            thumbnail_url=post.media_url, permalink=post.permalink, posted_at=post.created_time,
                                            metric_value=float(value), captured_at=post.last_synced_at))
            ranked.sort(key=lambda x: (-x.metric_value, -(x.posted_at.timestamp() if x.posted_at else 0), x.id))
            platforms.append(s.BestPostsPlatformOut(platform="facebook", items=ranked[:BEST_POSTS_LIMIT], excluded=excluded))
    return s.DashboardBestPostsOut(period=p.out(), metric=metric, platforms=platforms)
