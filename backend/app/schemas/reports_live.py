"""Live performance report (Batch 14, P1-2 / P2-3a): ``GET /reports/live``. Computed by the server from synced data."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from app.schemas.ads_data import AdsPeriodGroupOut
from app.schemas.base import ApiModel
from app.schemas.dashboard import DashboardLeadsOut, DashboardPeriodOut, DashboardSourceOut, OrganicSourceKpisOut


class LiveReportAdsOut(ApiModel):
    """Ads over the report's dates, from ADS-DATA-1's stored daily rows (``hierarchy.period_totals``), per currency."""

    day_basis: Literal["ad_account_timezone"] = "ad_account_timezone"
    complete: bool
    groups: list[AdsPeriodGroupOut]


class LiveReportOut(ApiModel):
    kind: Literal["performance_summary"] = "performance_summary"
    # ready: at least one source has synced data; no_data: nothing synced yet (the report shows no figures)
    status: Literal["ready", "no_data"]
    period: DashboardPeriodOut
    generated_at: datetime
    sources: list[DashboardSourceOut]
    organic: list[OrganicSourceKpisOut]
    ads: LiveReportAdsOut
    leads: DashboardLeadsOut
    note: str
