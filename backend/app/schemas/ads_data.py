"""ADS-DATA-1 read API: campaign → ad set → ad drill-down with date-range metrics and daily series."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from .base import ApiModel

Freshness = Literal["never", "complete", "partial", "failed", "stale"]
Coverage = Literal["full", "partial", "none"]


class RangeMetricsOut(ApiModel):
    impressions: int = 0
    clicks: int = 0
    link_clicks: int = 0
    leads: int = 0
    spend: float = 0
    ctr: float | None = None
    cpc: float | None = None
    cpm: float | None = None
    cpl: float | None = None
    reach: int | None = None
    # reported: Meta's unique people for that one day; not_additive: range longer than a day; unavailable: not sent
    reach_status: Literal["reported", "not_additive", "unavailable"] = "unavailable"
    days_with_data: int = 0


class AdsDataProblemOut(ApiModel):
    level: str
    stage: str
    error: str


class AdsDataAccountOut(ApiModel):
    account_id: str
    currency: str | None = None
    state: Freshness
    coverage: Coverage
    insights_from: date | None = None
    insights_through: date | None = None
    attempted_at: datetime | None = None
    completed_at: datetime | None = None
    counts: dict[str, int] = {}
    problems: list[AdsDataProblemOut] = []
    metrics: RangeMetricsOut | None = None


class AdsDataEntityOut(ApiModel):
    level: Literal["campaign", "adset", "ad"]
    id: str
    account_id: str
    campaign_id: str | None = None
    adset_id: str | None = None
    name: str | None = None
    status: str | None = None
    effective_status: str | None = None
    objective: str | None = None
    details: dict[str, str] = {}
    last_seen_at: datetime
    children: int = 0
    # None = no stored day for this object in the range (not the same as zero delivery)
    metrics: RangeMetricsOut | None = None


class AdsDataListOut(ApiModel):
    since: date
    until: date
    accounts: list[AdsDataAccountOut]
    items: list[AdsDataEntityOut]
    total: int


class AdsDataDayOut(ApiModel):
    day: date
    impressions: int
    clicks: int
    link_clicks: int
    leads: int
    spend: float
    ctr: float | None = None
    cpc: float | None = None
    cpm: float | None = None
    cpl: float | None = None
    reach: int | None = None


class AdsDataDetailOut(ApiModel):
    since: date
    until: date
    entity: AdsDataEntityOut
    account: AdsDataAccountOut
    days: list[AdsDataDayOut]


class AdsPeriodGroupOut(ApiModel):
    """One currency's totals (amounts in different currencies are never added). ``currency`` null = not reported."""
    currency: str | None
    account_ids: list[str]
    # full: every day of the range was read for every account of the group; partial / none otherwise
    coverage: Coverage
    # None = no stored day in the range for any account of the group (not the same as zero delivery)
    metrics: RangeMetricsOut | None = None


class AdsPeriodTotalsOut(ApiModel):
    """M-9: Ads totals over one explicit date range (inclusive), from ADS-DATA-1's stored daily rows."""
    since: date
    until: date
    # The default range: the last 30 complete days ending yesterday in the workspace timezone.
    default_range: bool
    timezone: str
    # Days are Meta's calendar days in each ad account's own timezone.
    day_basis: Literal["ad_account_timezone"] = "ad_account_timezone"
    complete: bool
    groups: list[AdsPeriodGroupOut]
    accounts: list[AdsDataAccountOut]

