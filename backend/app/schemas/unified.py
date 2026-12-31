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
    # Kiosk website sign-ups from Meta ads shown on this platform (by their {{placement}} evidence, services/ads/
    # platform_split.signup_platform); cost_per_signup = spend / website_signups (null without sign-ups).
    website_signups: int | None = None
    cost_per_signup: float | None = None


class PlatformSplitOut(ApiModel):
    facebook: PlatformAdMetricsOut
    instagram: PlatformAdMetricsOut
    # Meta-ad website sign-ups whose platform is not known (older links without placement): in no platform.
    signups_platform_unknown: int | None = None


class LeadAttributionOut(ApiModel):
    """Which ad platform brought the lead, and how sure that is (services/lead_attribution.py)."""

    meta_ad: bool
    # The Leads tab this lead is counted under; null = only All (and Kiosk form). A Meta ad whose platform was not
    # recorded is counted under facebook (the ads run from the Bank Sakhi Facebook Page).
    counted_under: LeadPlatform | None
    placement: Literal["facebook", "instagram", "messenger", "audience_network", "threads"] | None
    # exact = Meta said it ({{site_source_name}} / lead-form platform); tagged = typed into the ad link; unrecorded = a
    # Meta ad, platform not recorded; organic = NADIA's own Instagram lead; none = not a Meta ad.
    certainty: Literal["exact", "tagged", "unrecorded", "organic", "none"]
    chip: str
    evidence: str
    channel: str | None = None
    campaign: str | None = None
    ad: str | None = None


class LeadAttributionCountsOut(ApiModel):
    """Reconciles the tabs: facebook = facebook_*, instagram = instagram_*, kiosk = kiosk_meta + kiosk_other,
    all = facebook + instagram + kiosk_other."""

    facebook_exact: int
    facebook_tagged: int
    facebook_unrecorded: int
    facebook_organic: int
    instagram_exact: int
    instagram_tagged: int
    instagram_organic: int
    kiosk_meta: int
    kiosk_other: int


class UnifiedLeadOut(ApiModel):
    # "ig:<lead id>" (NADIA / Instagram lead), "ad:<Meta lead id>" (Meta lead-form lead) or "kiosk:<signup id>"
    # (Kiosk Application Form applicant, synced from the form's admin API into ads_website_signups).
    id: str
    kind: Literal["instagram", "ad", "kiosk"]
    # The platform actually recorded (Meta lead-form platform, or utm_source fb/ig/facebook/instagram on a Kiosk form
    # applicant); null when it was not recorded. The tab a lead is counted under is attribution.counted_under.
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
    attribution: LeadAttributionOut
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
    kiosk: int = 0


class UnifiedLeadsOut(ApiModel):
    items: list[UnifiedLeadOut]
    total: int
    counts: UnifiedLeadCountsOut
    attribution_counts: LeadAttributionCountsOut
    page: int
    page_size: int
    # False when the Kiosk Application Form admin API is not configured on the server (EKO_SIGNUP_ADMIN_*), so no
    # applicants can be synced; the Leads page says so instead of showing an empty list as if nobody applied.
    kiosk_configured: bool = False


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
    # Kiosk website sign-ups from Meta ads on this platform (by their {{placement}} evidence; All = every Meta-ad sign-up,
    # platform known or not) and ad spend / sign-ups. null = no synced Meta ads; cost null without sign-ups.
    website_signups: int | None = None
    cost_per_signup_inr: float | None = None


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
    # Meta-ad website sign-ups whose platform is not known (no placement on the link); null = no synced Meta ads.
    signups_platform_unknown: int | None = None
