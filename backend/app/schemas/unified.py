"""Unified Facebook + Instagram read models (docs/UNIFIED_PLATFORM_PLAN.md, Part A): ``GET /leads/unified`` and
``GET /dashboard/summary``. camelCase JSON like every other schema."""

from __future__ import annotations

from typing import Literal

from .base import ApiModel

LeadPlatform = Literal["facebook", "instagram"]
LeadOrigin = Literal["ad_form", "website", "comment", "dm", "other"]
QualificationStatus = Literal["sbi_strong", "esaf_strong", "esaf_pitch", "needs_info", "not_qualified"]


class PlatformAdMetricsOut(ApiModel):
    """Meta ad results on one platform (publisher_platform breakdown; messenger / audience network count as facebook)."""

    spend: float
    impressions: int
    reach: int | None  # M-16: null unless exactly one placement row of one ad reported it (unique people are not added)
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
    # Follow-up status: the same vocabulary for Instagram leads and ad leads (P1-17).
    status: Literal["new", "contacted", "qualified", "converted", "lost"] | None
    qualification_status: QualificationStatus | None
    # The lead's answer to the ESAF pitch (from the form or recorded by staff); null = not answered yet.
    esaf_response: Literal["yes", "no"] | None = None
    # Education at least 12th: true / false, null = not known (never a guessed false).
    education_ok: bool | None = None
    # Where the lead came from, computed by the server (the ``origin`` filter uses the same mapping).
    origin: LeadOrigin = "other"
    # Ad leads have the follow-up workflow (assignee, version, Meta attribution); Instagram leads keep theirs in /leads.
    assignable: bool = False
    assignee_member_id: str | None = None
    assignee_name: str | None = None
    workflow_version: int | None = None
    # Meta provider ids of an ad lead (not NADIA ids); null = not known / not an ad lead.
    meta_campaign_id: str | None = None
    meta_adset_id: str | None = None
    campaign_attribution: Literal["lead", "ad"] | None = None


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

    # X-3: Meta lead-form leads stored in NADIA (ingested lead records of stored ads, the same set /leads/unified lists),
    # not Meta's reported conversion count. Lifetime, like the ad spend. null = no synced Meta ads (source unavailable).
    ad_leads: int | None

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
