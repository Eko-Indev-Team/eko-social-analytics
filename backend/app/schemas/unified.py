"""Unified Facebook + Instagram read models (docs/UNIFIED_PLATFORM_PLAN.md, Part A): ``GET /leads/unified`` and
``GET /dashboard/summary``. camelCase JSON like every other schema."""

from __future__ import annotations

from typing import Literal

from .base import ApiModel

LeadPlatform = Literal["facebook", "instagram"]
QualificationStatus = Literal["sbi_strong", "esaf_strong", "esaf_pitch", "needs_info", "not_qualified"]


class PlatformAdMetricsOut(ApiModel):
    """Meta ad results on one platform (publisher_platform breakdown; messenger / audience network count as facebook)."""

    spend: float
    impressions: int
    reach: int
    clicks: int
    ctr: float | None
    # Lead-form leads Meta attributed to this platform; cpl = spend / leads (null without leads).
    leads: int
    cpl: float | None


class PlatformSplitOut(ApiModel):
    facebook: PlatformAdMetricsOut
    instagram: PlatformAdMetricsOut


class UnifiedLeadOut(ApiModel):
    # "ig:<lead id>" (NADIA / Instagram lead) or "ad:<Meta lead id>" (Meta lead-form lead).
    id: str
    kind: Literal["instagram", "ad"]
    # null = an ad lead Meta did not say the platform of (only listed under "all").
    platform: LeadPlatform | None
    # null for an ad lead when the caller lacks ads:leads (masked, as on /ads/leads).
    name: str | None
    phone_masked: str | None
    location: str | None
    pincode: str | None
    source_label: str
    # NADIA campaign id (an ad lead has one only when its ad was built in the campaign flow).
    campaign_id: str | None
    campaign_name: str | None
    ad_name: str | None
    created_at: str | None
    # NADIA pipeline status (Instagram leads); null for ad leads (they have no pipeline status).
    status: Literal["new", "contacted", "qualified", "converted", "lost"] | None
    qualification_status: QualificationStatus | None
    # The lead's answer to the ESAF pitch (from the form or recorded by staff); null = not answered yet.
    esaf_response: Literal["yes", "no"] | None = None


class UnifiedLeadCountsOut(ApiModel):
    all: int
    facebook: int
    instagram: int


class UnifiedLeadsOut(ApiModel):
    items: list[UnifiedLeadOut]
    total: int
    counts: UnifiedLeadCountsOut
    page: int
    page_size: int


class DashboardKpisOut(ApiModel):
    """Every value is null when none of its sources is available (never a 0-filled guess)."""

    reach: int | None
    impressions: int | None
    engagement_rate: float | None
    leads: int | None
    qualified_leads: int | None
    ad_spend_inr: float | None
    cost_per_lead_inr: float | None
    followers: int | None


class DashboardByPlatformOut(ApiModel):
    facebook: DashboardKpisOut
    instagram: DashboardKpisOut


class DashboardSourcesOut(ApiModel):
    instagram: bool
    facebook_ads: bool
    facebook_page: bool


class DashboardSummaryOut(ApiModel):
    platform: Literal["all", "facebook", "instagram"]
    kpis: DashboardKpisOut
    by_platform: DashboardByPlatformOut
    sources: DashboardSourcesOut
    notes: list[str]
