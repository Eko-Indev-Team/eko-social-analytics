"""Ads module API schemas (camelCase JSON). Lead PII fields are null / masked for roles without ``ads:leads``."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from .unified import PlatformSplitOut
from .base import ApiModel


QualificationStatus = Literal["sbi_strong", "esaf_strong", "esaf_pitch", "needs_info", "not_qualified"]
LeadStatusFilter = Literal["all", "pincode", "qualified", "sbi_strong", "esaf_strong", "esaf_pitch", "needs_info", "not_qualified"]
LeadWorkflowStatus = Literal["new", "contacted", "qualified", "converted", "lost"]


class AdsJobRef(ApiModel):
    id: str
    status: str
    kind: str


class AdsConnectionOut(ApiModel):
    """ADS-OAUTH-1: this workspace's Ads connection (``via``: workspace | server | None)."""
    configured: bool
    via: Literal["workspace", "server"] | None
    status: Literal["connected", "needs_attention", "not_connected"]
    account_id: str | None
    reason: str | None


class AdsStatusOut(ApiModel):
    configured: bool
    connection: AdsConnectionOut
    signups_configured: bool
    studio_publish_configured: bool
    last_synced_at: datetime | None
    last_sync_status: str | None
    last_error_code: str | None
    last_error_message: str | None
    token_expired: bool
    current_job: AdsJobRef | None
    ad_count: int
    lead_count: int
    can_sync: bool
    can_see_leads: bool


class AdsSyncIn(ApiModel):
    kind: Literal["meta", "signups"] = "meta"


class AdsSyncOut(ApiModel):
    job_id: str
    status: str
    kind: str
    deduplicated: bool


class MissingInsightsOut(ApiModel):
    ad_id: str
    ad_name: str | None
    status: Literal["failed"]


class AdsSummaryOut(ApiModel):
    spend: float
    impressions: int
    # M-16: null unless Meta reported it for the only ad; reach_status: reported | not_additive | unavailable.
    reach: int | None
    reach_status: str
    clicks: int
    link_clicks: int
    landing_page_views: int
    leads: int
    pincode_qualified_leads: int
    qualified_leads: int
    website_signups: int
    strong_signups: int
    ad_count: int
    active_ad_count: int
    completed_ad_count: int
    # Leads per qualification status (sbi_strong, esaf_strong, esaf_pitch, needs_info, not_qualified).
    qualification_counts: dict[str, int]
    cost_per_lead: float | None
    cost_per_qualified_lead: float | None
    currency: str = "INR"
    # Facebook vs Instagram split of spend / reach / clicks / leads / CPL (unified plan, "Cost is split per platform").
    by_platform: PlatformSplitOut
    # M-18: False when some ads' insights could not be read; those ads are left out of the insights totals above.
    insights_complete: bool = True
    insights_missing: list[MissingInsightsOut] = Field(default_factory=list)


class AdCreativeOut(ApiModel):
    type: str
    primary_text: str
    headline: str
    description: str
    cta: str
    image_hash: str | None
    image_url: str | None
    image_type: str | None


class AdMetricsOut(ApiModel):
    """Lifetime numbers at the last sync. M-18: all null when ``insights_status`` is ``failed``; ``ctr``/``cpm`` null
    without impressions, ``cpc`` null without clicks."""
    impressions: int | None
    reach: int | None
    clicks: int | None
    ctr: float | None
    cpc: float | None
    cpm: float | None
    spend: float | None
    link_clicks: int | None
    landing_page_views: int | None
    leads: int | None
    insights_status: Literal["ok", "no_data", "failed", "not_recorded"] = "not_recorded"


class AdLeadCountsOut(ApiModel):
    total: int
    pincode_qualified: int
    qualified: int


class AdTargetingOut(ApiModel):
    locations: list[str]
    pincode_count: int
    interests_behaviors: str | None
    age_range: str | None
    genders: str | None
    placements: list[str]
    advantage_audience: bool | None
    restored_from_db: bool
    pincode_check_ok: bool


class AdTargetingDetailOut(AdTargetingOut):
    pincodes: list[str]
    categories: dict[str, list[str]]
    suggested_age_range: Any = None


class AdRowOut(ApiModel):
    id: str
    campaign_id: str
    campaign_name: str | None
    ad_name: str | None
    account_name: str | None
    status: str | None
    objective: str | None
    channel: Literal["lead_form", "website", "other"]
    created_time: str | None
    first_impression_date: str | None
    first_impression_hour: str | None
    creative: AdCreativeOut
    metrics: AdMetricsOut
    lead_counts: AdLeadCountsOut
    targeting: AdTargetingOut
    by_platform: PlatformSplitOut


class BreakdownRowOut(ApiModel):
    age: str | None = None
    gender: str | None = None
    publisher_platform: str | None = None
    platform_position: str | None = None
    region: str | None = None
    impressions: int
    reach: int
    clicks: int
    spend: float
    leads: int


class AdBreakdownsOut(ApiModel):
    age_gender: list[BreakdownRowOut]
    platform: list[BreakdownRowOut]
    region: list[BreakdownRowOut]


class AdDetailOut(AdRowOut):
    targeting: AdTargetingDetailOut
    breakdowns: AdBreakdownsOut
    lead_form_id: str | None


class LeadAnswerOut(ApiModel):
    question: str
    answer: str


class AdLeadOut(ApiModel):
    id: str
    ad_id: str | None
    ad_name: str | None
    campaign_name: str | None
    created_time: str | None
    # Where the lead form was filled in (Meta's lead platform); null = Meta did not say.
    platform: Literal["facebook", "instagram"] | None = None
    name: str | None
    phone: str | None
    submitted_pincode: str | None
    pincode_qualified: bool | None
    passes_screening: bool
    qualified: bool
    qualification_status: QualificationStatus
    sbi_reasons: list[str]
    pincode_match: bool | None
    education_level: str | None
    education_ok: bool | None
    can_invest: bool | None
    esaf_response: Literal["yes", "no"] | None
    esaf_response_source: Literal["form", "staff"] | None
    answers: list[LeadAnswerOut] | None
    # Follow-up workflow (P1-17), set by staff only. ``notes`` is null without ads:leads (PII).
    status: LeadWorkflowStatus = "new"
    status_changed_at: str | None = None
    notes: str | None = None
    assignee_member_id: str | None = None
    assignee_name: str | None = None
    # False = the assigned member was suspended or is pending since; null = nobody assigned.
    assignee_active: bool | None = None
    workflow_version: int = 0
    # Meta provider ids (not NADIA ids); null = not known. campaignAttribution: "lead" = Meta's lead object said so,
    # "ad" = from the stored ad the lead is assigned to. The ad set is only ever taken from Meta's lead object.
    meta_campaign_id: str | None = None
    meta_adset_id: str | None = None
    campaign_attribution: Literal["lead", "ad"] | None = None


LeadWorkflowStatusIn = Literal["new", "contacted", "qualified", "converted", "lost"]


class AdLeadPatchIn(ApiModel):
    """PATCH /ads/leads/{leadId}: staff edits. Send only what changes (at least one field):
    ``esafResponse`` (null = clear, back to the lead form's answer), ``status``, ``notes`` (null or blank = clear) and
    ``assigneeMemberId`` (null = unassign). ``expectedVersion`` = the ``workflowVersion`` read; 409 when it moved on."""

    model_config = ApiModel.model_config | {"extra": "forbid"}
    esaf_response: Literal["yes", "no"] | None = None
    status: LeadWorkflowStatusIn | None = None
    notes: str | None = Field(default=None, max_length=4000)
    assignee_member_id: str | None = Field(default=None, min_length=1, max_length=80)
    expected_version: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _present(self) -> AdLeadPatchIn:
        if not self.model_fields_set - {"expected_version"}:
            raise ValueError("Provide at least one of esafResponse, status, notes or assigneeMemberId")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status cannot be null")
        return self

    def changes(self) -> dict[str, object]:
        return {name: getattr(self, name) for name in ("esaf_response", "status", "notes", "assignee_member_id")
                if name in self.model_fields_set}


class CreativeLabelOut(ApiModel):
    image_hash: str
    image_type: str | None
    ad_ids: list[str] = Field(default_factory=list)
    image_url: str | None = None


class CreativeLabelIn(ApiModel):
    image_type: str | None = Field(default=None, max_length=300)
