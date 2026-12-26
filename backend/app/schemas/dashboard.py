"""Live dashboard (Unit 11): ``GET /dashboard/metrics``, ``/dashboard/growth`` and ``/dashboard/best-posts``.

Every number is a :class:`DashboardMetricOut`: a value with its status, never a 0-filled guess (docs/METRICS.md §2.2):

* ``reported``: the stored value Meta reported (or a count of stored records), complete for the stated period.
* ``partial``: a sum over the period where some sources or days are missing; ``missing`` names them.
* ``unavailable``: no value can be given honestly; ``reason`` says why (not connected, not synced, not additive, …).
* ``not_applicable``: the metric does not exist for this source.

``stale`` is true when the newest value is older than the refresh policy (``STALE_AFTER_HOURS``). Unique counts (reach) are
never added across days, accounts, platforms or campaigns, and views are never added to impressions."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from .base import ApiModel

MetricStatus = Literal["reported", "partial", "unavailable", "not_applicable"]
Reason = Literal[
    "not_connected", "not_synced", "period_not_supported", "not_additive", "insights_failed", "no_reach",
    "currency_unknown", "no_clicks", "no_impressions", "no_leads", "no_lead_ads", "not_collected",
    "breakdown_missing",
]
DashPlatform = Literal["instagram", "facebook"]


class MissingSourceOut(ApiModel):
    platform: Literal["instagram", "facebook", "meta_ads"]
    account_id: str
    name: str | None
    reason: Reason


class DashboardMetricOut(ApiModel):
    value: float | None
    status: MetricStatus
    stale: bool = False
    captured_at: datetime | None = None
    reason: Reason | None = None
    missing: list[MissingSourceOut] = []


class DashboardPeriodOut(ApiModel):
    days: int
    # Inclusive calendar dates in the workspace timezone; ``to`` is today.
    date_from: date
    date_to: date
    timezone: str


class DashboardSourceOut(ApiModel):
    platform: Literal["instagram", "facebook", "meta_ads"]
    account_id: str
    name: str | None
    status: str
    last_synced_at: datetime | None
    stale: bool


class OrganicSourceKpisOut(ApiModel):
    """One Instagram account or Facebook Page over the period. Nothing here is added to another source."""

    platform: DashPlatform
    account_id: str
    name: str | None
    followers: DashboardMetricOut
    new_followers: DashboardMetricOut
    reach: DashboardMetricOut
    views: DashboardMetricOut
    interactions: DashboardMetricOut
    engagement_rate: DashboardMetricOut


class AdsCurrencyKpisOut(ApiModel):
    """Meta ads in one account currency, lifetime totals at the last sync (ads have no stored daily values yet: P1-14).
    ``currency`` null = the account currency was not stored (synced before Unit 11): the amounts carry no currency."""

    currency: str | None
    ads: int
    spend: DashboardMetricOut
    impressions: DashboardMetricOut
    clicks: DashboardMetricOut
    ctr_all_clicks: DashboardMetricOut
    cpc_all_clicks: DashboardMetricOut
    lead_ad_spend: DashboardMetricOut
    ad_leads: DashboardMetricOut
    cost_per_ad_lead: DashboardMetricOut


class DashboardLeadsOut(ApiModel):
    """Leads that became leads in the period.

    * ``ad_lead_submissions``: Meta lead-form submissions assigned to a stored ad, the lead list's definition (X-3; one per
      Meta lead id, so a webhook delivery and a sync of the same lead are one record).
    * ``ad_lead_people``: the same submissions counted once per person: one normalised Indian mobile number = one person
      across forms, ads, campaigns and platforms; a submission without a usable number counts as its own person.
    * ``instagram_conversations``: NADIA leads from Instagram (one per Instagram handle).
    * ``total``: ``ad_lead_people`` + ``instagram_conversations``. These two sources cannot be matched to each other (an
      Instagram lead stores only a masked number), so when both are present the total is an upper bound
      (``total_is_upper_bound``).
    * Per-platform people: a person who submitted on both Facebook and Instagram counts once on each platform and once in
      the total."""

    total: DashboardMetricOut
    total_is_upper_bound: bool
    instagram_conversations: DashboardMetricOut
    ad_lead_submissions: DashboardMetricOut
    ad_lead_people: DashboardMetricOut
    duplicate_submissions: DashboardMetricOut
    ad_leads_facebook: DashboardMetricOut
    ad_leads_instagram: DashboardMetricOut
    ad_leads_platform_unknown: DashboardMetricOut
    strongly_qualified: DashboardMetricOut


class DashboardMetricsOut(ApiModel):
    platform: Literal["all", "facebook", "instagram"]
    period: DashboardPeriodOut
    sources: list[DashboardSourceOut]
    organic: list[OrganicSourceKpisOut]
    ads: list[AdsCurrencyKpisOut]
    ads_period: Literal["lifetime"] = "lifetime"
    leads: DashboardLeadsOut


class GrowthPointOut(ApiModel):
    date: date
    value: int | None


class GrowthSeriesOut(ApiModel):
    platform: DashPlatform
    account_id: str
    name: str | None
    metric: Literal["reach", "followers", "views"]
    points: list[GrowthPointOut]


class DashboardGrowthOut(ApiModel):
    period: DashboardPeriodOut
    series: list[GrowthSeriesOut]


class BestPostOut(ApiModel):
    id: str
    platform: DashPlatform
    account_name: str | None
    caption: str | None
    thumbnail_url: str | None
    permalink: str | None
    posted_at: datetime | None
    metric_value: float
    captured_at: datetime | None


class BestPostsPlatformOut(ApiModel):
    platform: DashPlatform
    items: list[BestPostOut]
    # Posts in the period without a reported value for the ranking metric (never ranked as 0).
    excluded: int
    # The ranking metric does not exist on this platform (e.g. saves on Facebook).
    not_applicable: bool = False


class DashboardBestPostsOut(ApiModel):
    period: DashboardPeriodOut
    metric: Literal["reach", "likes", "comments", "shares", "saves", "views"]
    platforms: list[BestPostsPlatformOut]
