"""Ad Studio request/response schemas (camelCase JSON). Contract documented in the ads-studio API note for the frontend.

Meta request bodies (``payload``, ``metaTargeting``) are passed through as-is: their keys are Meta's (snake_case).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import Field, model_validator

from .base import ApiModel, optional

Angle = Literal["general_opportunity", "women_first", "shop_owner"]
Objective = Literal["leads", "sales", "traffic", "awareness", "engagement"]
Gender = Literal["all", "male", "female"]
AdFormat = Literal["image", "video", "carousel"]
Placements = Literal["advantage", "manual"]
# P1-9: Meta Marketing API position values offered for manual placements (Messenger / Audience Network are not offered).
FacebookPosition = Literal["feed", "story", "facebook_reels", "marketplace", "video_feeds", "search", "right_hand_column", "instream_video"]
InstagramPosition = Literal["stream", "story", "reels", "explore", "explore_home", "profile_feed"]
BudgetType = Literal["daily", "lifetime"]
# P1-8: where the budget lives on Meta: the ad set, or the campaign (campaign budget optimisation, CBO).
BudgetLevel = Literal["ad_set", "campaign"]
# P1-8: LOWEST_COST_WITH_MIN_ROAS needs a value-optimised (purchase) goal, which Ad Studio does not offer yet.
BidStrategy = Literal["LOWEST_COST_WITHOUT_CAP", "LOWEST_COST_WITH_BID_CAP", "COST_CAP"]
CopySource = Literal["locked_caption", "ai", "locked_caption_fallback", "custom"]
Platform = Literal["facebook", "instagram", "both"]
DestinationType = Literal["website", "lead_form"]
LeadFormQuestionType = Literal["full_name", "phone", "zip", "custom"]


# ------------------------------------------------------------------------------------------------- inputs
class BriefIn(ApiModel):
    product: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=600)
    objective: Objective = "leads"
    tone: str | None = Field(default=None, max_length=120)
    visual_style: str | None = Field(default=None, max_length=160)
    language: Literal["hindi", "english"] = "hindi"
    angle: Angle = "general_opportunity"
    # Where people land: a website (destination.url) or a Meta lead form (leadForm). Also accepted as destination.type.
    destination: DestinationType | None = None


class CopyRequestIn(ApiModel):
    mode: Literal["locked", "generate"] = "locked"
    caption_index: int | None = Field(default=None, ge=1, le=5)
    brief: BriefIn = Field(default_factory=BriefIn)


class CarouselCardIn(ApiModel):
    """One carousel card: its own headline, description and (optionally) link; its picture / video are uploaded per card."""
    key: str = Field(pattern=r"^[a-z0-9]{4,12}$")
    headline: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=200)
    link: str | None = Field(default=None, max_length=500)


class AdCopyIn(ApiModel):
    headline_line1: str = Field(min_length=1, max_length=120)
    headline_line2: str = Field(default="", max_length=120)
    subheading: str = Field(default="", max_length=200)
    primary_text: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=200)
    bullets: list[str] = Field(default_factory=list, max_length=6)
    cta_text: str = Field(min_length=1, max_length=60)
    headline: str | None = Field(default=None, max_length=200)
    source: CopySource = "custom"
    caption_index: int | None = Field(default=None, ge=1, le=5)
    ai_model: str | None = Field(default=None, max_length=120)
    # Video / carousel ads. Omitted format on a copy edit keeps the ad's current format (single image for a new ad).
    format: AdFormat | None = None
    cards: list[CarouselCardIn] = Field(default_factory=list, max_length=10)
    multi_share_optimized: bool = True
    end_card: bool = True


class AdFormatIn(ApiModel):
    """Choose one ad's format: single image, single video (with thumbnail) or carousel (2–10 cards)."""
    position: int = Field(default=1, ge=1, le=4)
    format: AdFormat
    cards: list[CarouselCardIn] = Field(default_factory=list, max_length=10)
    multi_share_optimized: bool = True
    end_card: bool = True


class VideoUploadIn(ApiModel):
    content_type: str = Field(min_length=5, max_length=40)
    size: int = Field(gt=0, le=4 * 1024 * 1024 * 1024)


class MediaOut(ApiModel):
    id: str
    position: int
    slot: str
    kind: str
    content_type: str
    size_bytes: int
    received_bytes: int
    status: str
    duration_ms: int | None = None
    url: str | None = None
    chunk_bytes: int


class DetailedTargetingIn(ApiModel):
    """P1-10: an interest or behaviour picked from Meta's targeting search (sent as flexible_spec by id)."""
    kind: Literal["interests", "behaviors"]
    id: str = Field(pattern=r"^\d{1,20}$")
    name: str = Field(default="", max_length=200)


class TargetingIn(ApiModel):
    # Whole Indian states / UTs (official names, see targeting.INDIAN_STATES); sent to Meta as geo_locations.regions.
    states: list[str] = Field(default_factory=list, max_length=40)
    districts: list[str] = Field(default_factory=list, max_length=60)
    village_codes: list[str] = Field(default_factory=list, max_length=500)
    age_min: int = Field(default=21, ge=18, le=65)
    age_max: int = Field(default=45, ge=18, le=65)
    gender: Gender = "all"
    daily_budget: float = Field(default=500, gt=0, le=1_000_000)
    schedule_days: int = Field(default=7, ge=1, le=90)
    placements: Placements = "advantage"
    # P1-9: positions per platform, used only with manual placements.
    facebook_positions: list[FacebookPosition] | None = Field(default=None, max_length=8)
    instagram_positions: list[InstagramPosition] | None = Field(default=None, max_length=6)
    # P1-7: the ad set's run window, with a UTC offset; sent in the ad account's timezone.
    start_time: datetime | None = None
    end_time: datetime | None = None
    # P1-8: a lifetime budget is spread over the run window; ``daily_budget`` then holds the daily-equivalent rate.
    budget_type: BudgetType = "daily"
    lifetime_budget: float | None = Field(default=None, gt=0, le=100_000_000, allow_inf_nan=False)
    budget_level: BudgetLevel = "ad_set"
    bid_strategy: BidStrategy = "LOWEST_COST_WITHOUT_CAP"
    bid_amount: float | None = Field(default=None, gt=0, le=1_000_000, allow_inf_nan=False)
    # P1-10: interests/behaviours from search; never exclusions (no documented format) and refused for special categories.
    detailed_targeting: list[DetailedTargetingIn] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _check(self) -> TargetingIn:
        for name in ("start_time", "end_time"):
            value = getattr(self, name)
            if value is not None and value.tzinfo is None:
                raise ValueError(f"{name} needs a timezone offset, for example 2027-01-05T09:00:00+05:30")
        from app.services.ads.studio.targeting import normalize_states

        self.states = normalize_states(self.states)  # unknown names refused (422), never dropped
        if self.end_time is not None:
            if self.end_time <= (self.start_time or datetime.now(timezone.utc)):
                raise ValueError("The end time must be after the start time (and in the future).")
        if self.budget_type == "lifetime":
            if self.end_time is None:
                raise ValueError("A lifetime budget needs an end time.")
            if self.lifetime_budget is None:
                raise ValueError("Enter the lifetime budget.")
        elif self.lifetime_budget is not None:
            raise ValueError("A lifetime budget is set but the budget type is daily.")
        if self.bid_strategy == "LOWEST_COST_WITHOUT_CAP" and self.bid_amount is not None:
            raise ValueError("A bid amount is used only with a bid cap or cost cap.")
        if self.bid_strategy != "LOWEST_COST_WITHOUT_CAP" and self.bid_amount is None:
            raise ValueError("A bid cap or cost cap needs a bid amount.")
        if self.placements == "advantage" and (self.facebook_positions or self.instagram_positions):
            raise ValueError("Positions are chosen only with manual placements.")
        if self.placements == "manual" and not (self.facebook_positions or self.instagram_positions):
            raise ValueError("Manual placements need at least one position.")
        return self


class DestinationIn(ApiModel):
    url: str | None = Field(default=None, max_length=500)
    number: str | None = Field(default=None, max_length=30, pattern=r"^[0-9+()\- ]*$")
    type: DestinationType | None = None


class LeadFormQuestionIn(ApiModel):
    key: str = Field(default="", max_length=60)
    type: LeadFormQuestionType
    label: str = Field(max_length=300)
    # Multiple-choice answers (custom questions); none = short answer.
    options: list[str] | None = Field(default=None, max_length=20)


class LeadFormIn(ApiModel):
    intro: str = Field(default="", max_length=1000)
    questions: list[LeadFormQuestionIn] = Field(min_length=1, max_length=15)
    privacy_policy_url: str = Field(default="", max_length=500)
    thank_you_text: str = Field(default="", max_length=500)


class DraftCreateIn(ApiModel):
    brief: BriefIn = Field(default_factory=BriefIn)
    copy_: AdCopyIn = Field(alias="copy")
    targeting: TargetingIn = Field(default_factory=TargetingIn)
    destination: DestinationIn = Field(default_factory=DestinationIn)
    target_cpa: float | None = Field(default=150, gt=0, le=1_000_000)
    # Facebook / Instagram / Both. Omitted = the campaign's platform, else 'both'.
    platform: Platform | None = None
    campaign_id: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9_.\-]+$")
    # The Instant Form for a lead-form draft; omitted = the default SBI / ESAF questions.
    lead_form: LeadFormIn | None = None
    # P1-24: one of the workspace's selected ad accounts; omitted = the workspace default.
    ad_account_id: str | None = Field(default=None, pattern=r"^(act_)?[0-9]{1,32}$")
    # Several ads, one budget: ads 2–4 (own copy; pictures uploaded per ad afterwards). Same ad set, budget and link.
    extra_ads: list[AdCopyIn] = Field(default_factory=list, max_length=3)


class ExtraAdsIn(ApiModel):
    """Replace ads 2–4 of a dry-run draft (an empty list leaves only ad 1)."""
    ads: list[AdCopyIn] = Field(default_factory=list, max_length=3)


class ExistingDraftIn(ApiModel):
    """Add 1–4 new ads (PAUSED) to an existing ad set, under its own budget. The ad set is read live from Meta first."""
    campaign_id: str = Field(min_length=1, max_length=64, pattern=r"^[0-9]{1,64}$")
    ad_set_id: str = Field(min_length=1, max_length=64, pattern=r"^[0-9]{1,64}$")
    ads: list[AdCopyIn] = Field(min_length=1, max_length=4)
    url: str | None = Field(default=None, max_length=500)
    product: str | None = Field(default=None, max_length=200)
    angle: Angle = "general_opportunity"


class BusinessDraftUpdateIn(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    daily_budget: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    pause: bool = False
    # P1-6 (AC-P1-6b): a budget increase is sent only when this repeats the new daily budget.
    confirm_daily_budget: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class InterestOut(ApiModel):
    id: str
    name: str
    kind: Literal["interests", "behaviors"]
    path: list[str]
    audience_lower: int | None = None
    audience_upper: int | None = None


class AdAccountBalanceOut(ApiModel):
    """The selected Meta ad account's amount due, with NADIA's GST estimate (rupees). ``available`` false ⇒ every amount
    is null with a ``reason`` (never 0). Non-INR accounts get no GST figures. ``sample`` ⇒ demonstration figures."""
    available: bool
    reason: Literal["not_connected", "no_ad_account", "meta_unavailable", "balance_missing"] | None = None
    message: str | None = None
    sample: bool
    source: Literal["meta", "sample"] | None = None
    outstanding_balance: float | None = None
    gst_percent: float | None = None
    gst_amount: float | None = None
    outstanding_with_gst: float | None = None
    amount_spent: float | None = None
    currency: str | None = None
    is_prepay: bool | None = None
    ad_account_id: str | None = None
    as_of: str
    note: str


class InterestSearchOut(ApiModel):
    """P1-10: Meta's targeting search relayed (ids and names only), or unavailable with a reason."""
    q: str
    kind: Literal["interests", "behaviors"]
    results: list[InterestOut]
    available: bool
    reason: str | None = None
    note: str


class AudienceEstimateOut(ApiModel):
    """P1-10: Meta's delivery estimate for the draft's targeting, or unavailable (never a guessed number)."""
    lower: int | None = None
    upper: int | None = None
    ready: bool | None = None
    available: bool
    reason: str | None = None
    note: str


class PreviewOut(ApiModel):
    """P1-12: ``source`` meta (``src`` is Meta's preview iframe URL, checked against ``origins``), mockup (NADIA's own,
    labelled "Not a Meta preview") or unavailable. Never Meta's raw HTML."""
    platform: str
    format: str
    ad_format: str
    source: Literal["meta", "mockup", "unavailable"]
    label: str
    src: str | None = None
    sandbox: str
    origins: list[str]
    reason: str | None = None
    note: str


class MetaPreviewOut(ApiModel):
    """Meta's own previews of a draft before publishing (media uploaded to the ad account first, then
    ``/act_X/generatepreviews``), one per placement. ``src`` passes the same checks as published-ad previews."""
    previews: list[PreviewOut]
    uploaded: list[str] = []
    reused: list[str] = []
    note: str


class EditOptionsOut(ApiModel):
    ad_set: list[str] = []
    ad: list[str] = []
    reason: str | None = None
    not_offered: dict[str, str] = {}


class EditIn(ApiModel):
    """P1-13: one change to a published ad set or ad (only what ``editOptions`` offers). ``value``: targeting
    ``{ageMin, ageMax, gender}``, bid amount in rupees, end time ISO-8601 with offset, or the ad name."""
    object: Literal["ad_set", "ad"]
    field: Literal["targeting", "bid_amount", "end_time", "name"]
    value: Any


class ActivateIn(ApiModel):
    confirm_daily_budget: float = Field(gt=0)


class DeliveryIn(ApiModel):
    """Provider-backed pause / resume (P0-1). Starting delivery spends money: the daily budget must be confirmed."""
    status: Literal["active", "paused"]
    confirm_daily_budget: float | None = Field(default=None, gt=0)


class DuplicateIn(ApiModel):
    campaign_id: str | None = Field(default=None, max_length=80)


class SpecialCategoryIn(ApiModel):
    categories: list[str] = Field(min_length=1, max_length=5)
    statement: str = Field(min_length=10, max_length=1000)
    confirm: Literal[True]


class ResolveOperationIn(ApiModel):
    outcome: str = Field(min_length=3, max_length=40)
    statement: str = Field(min_length=10, max_length=1000)
    provider_ids: dict[str, str] = Field(default_factory=dict)
    # B1: the ids are objects made outside this operation (Ads Manager); later changes then follow external_ads_control.
    external: bool = False
    confirm: Literal[True]


class ExternalAdsControlIn(ApiModel):
    # B3: may NADIA change campaigns created outside NADIA (Ads Manager)? Owner only.
    external_ads_control: Literal["off", "pause_only", "full"]
    confirm: Literal[True]


class SpendingPolicyIn(ApiModel):
    # D-11: the workspace's own limit (rupees per day); null removes it (then nothing can start spending).
    max_daily_budget: float | None = Field(default=None, gt=0, le=10_000_000, allow_inf_nan=False)
    note: str | None = Field(default=None, max_length=300)
    confirm: Literal[True]


# ------------------------------------------------------------------------------------------------ outputs
class OptionItem(ApiModel):
    id: str
    label: str
    description: str | None = None


class CtaOut(ApiModel):
    text: str
    meta_type: str


class LockedCaptionOut(ApiModel):
    index: int
    text: str
    hook: str
    body: str
    cta_text: str
    cta: str


class DistrictOut(ApiModel):
    name: str
    state: str | None
    anchor_count: int
    village_count: int
    sources: list[str]
    excluded: bool
    excluded_reason: str | None


class VillageOut(ApiModel):
    code: str
    village: str | None
    tehsil: str | None
    district: str
    state: str | None
    pincode: str | None
    pincode_match_level: str | None


class InstagramPublishAccountOut(ApiModel):
    id: str
    username: str


class PublishIn(ApiModel):
    # Publish with this connected Instagram account's token (Instagram placements only); omitted = the server token.
    instagram_account_id: str | None = Field(default=None, max_length=64, pattern=r"^igc_[a-f0-9]+$")


class CapabilitiesOut(ApiModel):
    ai_copy: bool
    ai_provider: str | None
    image_generation: bool
    image_provider: str
    image_upload: bool
    max_image_bytes: int
    accepted_image_types: list[str]
    max_video_bytes: int = 0
    accepted_video_types: list[str] = []
    video_chunk_bytes: int = 0
    live_publish: bool
    live_publish_missing: list[str]
    # Connected Instagram accounts (Meta Unified login, ads_management) that can publish ads with their own token.
    instagram_publish_accounts: list[InstagramPublishAccountOut] = []
    can_edit: bool
    can_publish: bool
    # The Facebook Page ads (and lead forms) are published from (META_ADS_PAGE_ID); null when not set.
    facebook_page: FacebookPageRefOut | None = None
    instagram_identity: InstagramIdentityRefOut | None = None
    # The ad account the workspace publishes to (``act_…``); null when none is selected or publishing is not authorized.
    ad_account_id: str | None = None
    # A lead form can be published (Page set; the privacy link may still come from the form itself).
    lead_form_publish: bool = False
    lead_form_privacy_url_configured: bool = False


class LeadFormQuestionOut(ApiModel):
    __omit_if_none__ = optional("options")
    key: str
    type: LeadFormQuestionType
    label: str
    options: list[str] | None = None


class LeadFormOut(ApiModel):
    intro: str
    questions: list[LeadFormQuestionOut]
    privacy_policy_url: str
    thank_you_text: str
    # Qualification field (pincode / education / canInvest / esaf) → the question key that feeds it (null = not asked).
    qualification_mapping: dict[str, str | None] = {}


class FacebookPageRefOut(ApiModel):
    id: str
    name: str | None = None


class InstagramIdentityRefOut(ApiModel):
    """ADS-OAUTH-4: the Instagram account the workspace's ads run as (chosen among those linked to the selected Page)."""
    id: str
    username: str | None = None


class StudioDefaultsOut(ApiModel):
    brief: dict[str, Any]
    targeting: dict[str, Any]
    destination_url: str
    target_cpa: float
    platform: Platform = "both"
    destination: DestinationType = "website"
    lead_form: LeadFormOut | None = None


class StudioOptionsOut(ApiModel):
    # Unit 5: objective / destination combinations (P0-9), special ad categories and D-12, spending policy (D-11).
    compatibility: list[dict[str, Any]] = []
    special_ad_categories: list[str] = []
    special_ad_category_note: str = ""
    special_ad_category_rules: dict[str, Any] = {}
    spending_policy: dict[str, Any] = {}
    # P1-24: the workspace's selected ad accounts (default first); a draft may name one of them. Empty without a business connection.
    ad_accounts: list[dict[str, Any]] = []
    workspace_demo: bool = False
    angles: list[OptionItem]
    ctas: list[CtaOut]
    banned_phrases: list[str]
    locked_captions: list[LockedCaptionOut]
    objectives: list[OptionItem]
    genders: list[str]
    placements: list[str]
    languages: list[str]
    platforms: list[str] = ["facebook", "instagram", "both"]
    destinations: list[str] = ["website", "lead_form"]
    districts: list[DistrictOut]
    reference_data_loaded: bool
    defaults: StudioDefaultsOut
    capabilities: CapabilitiesOut
    notes: list[str]


class CopyGuardrailsOut(ApiModel):
    ok: bool
    violations: list[str]
    removed_phrases: list[str]
    cta_replaced: bool


class CarouselCardOut(ApiModel):
    key: str
    headline: str
    description: str = ""
    link: str | None = None
    has_video: bool = False


class AdCopyOut(ApiModel):
    headline_line1: str
    headline_line2: str
    subheading: str
    primary_text: str
    description: str
    bullets: list[str]
    cta_text: str
    cta: str
    headline: str
    angle: str
    source: CopySource
    caption_index: int | None
    ai_model: str | None
    note: str | None
    guardrails: CopyGuardrailsOut
    format: AdFormat = "image"
    cards: list[CarouselCardOut] = []
    multi_share_optimized: bool = True
    end_card: bool = True


class AnchorOut(ApiModel):
    district: str
    tehsil: str | None
    anchor: str | None
    state: str | None
    lat: float
    lon: float
    radius_km: float
    match_precision: str | None
    source: str


class TargetingOut(ApiModel):
    districts: list[str]
    removed: list[str]
    anchors: list[AnchorOut]
    villages: list[VillageOut]
    pincodes: list[str]
    unresolved_districts: list[str]
    states: list[str] = Field(default_factory=list)
    region_states: list[str] = Field(default_factory=list)
    narrowed_states: dict[str, list[str]] = Field(default_factory=dict)
    age_min: int
    age_max: int
    gender: str
    daily_budget: float
    schedule_days: int
    placements: str
    meta_targeting: dict[str, Any]
    notes: list[str]
    detailed_targeting: list[DetailedTargetingIn] = Field(default_factory=list)


class DestinationOut(ApiModel):
    type: DestinationType
    url: str
    number: str | None


class DraftGuardrailsOut(ApiModel):
    max_daily_spend: float | None
    target_cpa: float | None


class MetaIdsOut(ApiModel):
    __omit_if_none__ = optional("lead_form_id")  # only lead-form ads have one
    lead_form_id: str | None = None
    campaign_id: str | None = None
    ad_set_id: str | None = None
    image_hash: str | None = None
    creative_id: str | None = None
    ad_id: str | None = None


class DraftSummaryOut(ApiModel):
    id: str
    ad_account_id: str | None = None
    platform: Platform
    campaign_id: str | None
    destination_type: DestinationType
    status: Literal["draft", "built", "active", "failed", "unresolved"]
    mode: Literal["dry_run", "live"]
    created_at: str
    updated_at: str
    created_by_name: str | None
    headline: str
    angle: str
    objective: str
    copy_source: str
    districts: list[str]
    pincode_count: int
    daily_budget: float
    has_image: bool
    image_url: str | None
    meta_ids: MetaIdsOut
    error: str | None


class ExtraAdOut(ApiModel):
    """One extra ad (2–4) of a multi-ad draft: its copy, picture and, once published, its Meta ids."""
    position: int
    headline: str
    headline_line1: str
    headline_line2: str
    primary_text: str
    description: str
    cta_text: str
    cta: str
    has_image: bool
    image_url: str | None
    creative_id: str | None = None
    ad_id: str | None = None
    format: AdFormat = "image"
    cards: list[CarouselCardOut] = []
    multi_share_optimized: bool = True
    end_card: bool = True


class ExistingTargetOut(ApiModel):
    """The existing ad set new ads go into (read live from Meta when the draft was made). Budgets are in rupees."""
    campaign_id: str
    campaign_name: str | None
    ad_set_id: str
    ad_set_name: str | None
    optimization_goal: str | None
    destination_type: str | None
    promoted_object: dict[str, Any] = {}
    special_ad_categories: list[str] = []
    budget_level: Literal["ad_set", "campaign"] | None
    budget_kind: Literal["daily", "lifetime"] | None
    budget_amount: float | None
    shared_daily_budget: float | None
    active_ads: int
    new_ads: int
    ads_after: int
    recommended_max: int
    over_recommended: bool
    campaign_owner: Literal["nadia", "external"]
    external_ads_control: Literal["off", "pause_only", "full"]
    create_allowed: bool
    read_at: str | None


class DraftOut(DraftSummaryOut):
    brief: dict[str, Any]
    copy_: AdCopyOut = Field(alias="copy")
    targeting: TargetingOut
    destination: DestinationOut
    # The Instant Form of a lead-form draft (null for a website draft).
    lead_form: LeadFormOut | None = None
    guardrails: DraftGuardrailsOut
    image_source: str | None
    payload: dict[str, Any]
    can_publish: bool
    can_activate: bool
    # "@username" when published with an Instagram account's token, "server" for the META_ADS_* token, None for a dry run.
    published_with: str | None = None
    published_at: str | None
    activated_at: str | None
    notes: list[str]
    # Unit 5: the latest journalled operation (camelCase dict), Meta's statuses as last read (desired / configured /
    # effective), the special ad category declaration and the objective compatibility. Never fabricated: null = unknown.
    operation: dict[str, Any] | None = None
    provider_state: dict[str, Any] | None = None
    special_ad_category: dict[str, Any] = {}
    compatibility: dict[str, Any] = {}
    can_pause: bool = False
    can_resume: bool = False
    can_declare_category: bool = False
    can_resolve: bool = False
    workspace_demo: bool = False
    # P1-13 (AC-P1-13c): the edits offered now, per object (``adSet`` / ``ad`` field lists, empty = none), why none are
    # offered (``reason``), and what is never offered with the reason (``notOffered``).
    edit_options: EditOptionsOut | None = None
    # P1-13: a PAUSED deep copy on Meta may be requested now (``copy_blocked``: why not, when not).
    can_copy: bool = False
    copy_blocked: str | None = None
    # Several ads, one budget: ads 2–4 (ad 1 is ``copy`` + the draft picture) and how many ads the draft holds.
    extra_ads: list[ExtraAdOut] = []
    ad_count: int = 1
    max_ads: int = 4
    # Set when the draft adds ads to an existing ad set (its budget is shared, never changed).
    existing_target: ExistingTargetOut | None = None
    # Video / carousel ads: the draft's uploaded videos and pictures, what is still missing before publish, and whether
    # "Preview on Meta" (uploads the media to the ad account, then Meta renders the previews) may be pressed.
    media: list[MediaOut] = []
    media_missing: list[str] = []
    can_preview_on_meta: bool = False


class AdviceOut(ApiModel):
    action: Literal["pause", "increase_budget", "flag_fatigue", "budget_unavailable", "hold"]
    reason: str
    tone: Literal["good", "warn"]
    text: str


class InsightMetricsOut(ApiModel):
    reach: int
    impressions: int
    frequency: float
    clicks: int
    ctr: float
    cpc: float
    cpm: float
    spend: float
    leads: int
    cpa: float | None


class DailyBudgetCheckOut(ApiModel):
    """M-27: today's spend (a day in the ad account's timezone) against the draft's max daily spend."""
    status: Literal["within", "over", "unavailable", "not_set"]
    window: Literal["today"]
    timezone: str | None
    date: str | None
    spend: float | None
    reason: str | None


class DraftInsightsOut(ApiModel):
    draft_id: str
    mode: str
    available: bool
    source: Literal["live", "none"]
    metrics: InsightMetricsOut | None
    advice: list[AdviceOut]
    guardrails: DraftGuardrailsOut
    fetched_at: str | None
    note: str
    metrics_status: Literal["ok", "unavailable", "none"] = "none"
    metrics_window: Literal["maximum"] | None = None
    captured_at: str | None = None
    daily_check: DailyBudgetCheckOut | None = None


class ExistingAdSetItemOut(ApiModel):
    id: str
    name: str
    status: str | None
    effective_status: str | None
    optimization_goal: str | None
    daily_budget: float | None
    lifetime_budget: float | None
    active_ads: int


class ExistingCampaignOut(ApiModel):
    id: str
    name: str
    status: str | None
    effective_status: str | None
    objective: str | None
    account_id: str
    currency: str | None
    daily_budget: float | None
    lifetime_budget: float | None
    owner: Literal["nadia", "external"]
    create_allowed: bool
    ad_sets: list[ExistingAdSetItemOut]


class ExistingTargetsOut(ApiModel):
    """Synced campaigns and ad sets new ads can be added to (from the last sync; no Meta call)."""
    campaigns: list[ExistingCampaignOut]
    external_ads_control: Literal["off", "pause_only", "full"]
    max_ads: int
    recommended_max: int


class ExistingAdSetOut(ApiModel):
    """One ad set read live from Meta (read-only). Budgets in rupees; ``shared_daily_budget`` is what the new ads share a day."""
    campaign_id: str
    campaign_name: str | None
    campaign_objective: str | None
    campaign_status: str | None
    ad_set_id: str
    ad_set_name: str | None
    ad_set_status: str | None
    optimization_goal: str | None
    billing_event: str | None
    bid_strategy: str | None
    destination_type: str | None
    promoted_object: dict[str, Any] = {}
    special_ad_categories: list[str]
    budget_level: Literal["ad_set", "campaign"] | None
    budget_kind: Literal["daily", "lifetime"] | None
    budget_amount: float | None
    shared_daily_budget: float | None
    active_ads: int
    recommended_max: int
    platform: Platform
    supported: bool
    reason: str | None
    campaign_owner: Literal["nadia", "external"]
    external_ads_control: Literal["off", "pause_only", "full"]
    create_allowed: bool
    read_at: str
