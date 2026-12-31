"""Facebook Page API shapes (camelCase JSON). No schema here has a token, secret or ciphertext field."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field

from .base import ApiModel
from .credentials import RevocationOut, CredentialHealthOut, PageSyncOut
from .dashboard import DashboardMetricOut, DashboardPeriodOut


class FacebookPageOut(ApiModel):
    id: str
    page_id: str
    name: str
    picture_url: str | None
    category: str | None
    followers_count: int | None
    fan_count: int | None
    status: str  # connected | action_required | expired | disconnected
    granted_scopes: list[str]
    missing_scopes: list[str]
    connected_at: datetime
    last_synced_at: datetime | None
    last_error_code: str | None
    last_error: str | None
    credential_health: CredentialHealthOut | None = None
    sync: PageSyncOut | None = None
    revocation: RevocationOut | None = None  # P1-19: set on the disconnect response only


class FacebookBusinessAssetOut(ApiModel):
    id: str
    name: str
    tasks: list[str]


class FacebookLeadFormOut(FacebookBusinessAssetOut):
    status: str | None = None          # Meta's form status (ACTIVE, ARCHIVED, …) as last read
    discovered_at: str | None = None   # set for forms found after the Page was selected (ADS-OAUTH-3)
    source: str | None = None          # sync | webhook | manual: what found it
    missing_since: str | None = None   # Meta stopped listing it; kept, never removed


class LeadFormsStatusOut(ApiModel):
    """ADS-OAUTH-3: the selected Page's lead forms and their leads, as counts (no lead content)."""
    total: int
    missing: int
    last_refreshed_at: datetime | None
    last_attempted_at: datetime | None
    last_error: str | None             # permission_missing | page_token_unavailable | token_expired | meta_error | pagination_incomplete
    partial: bool
    last_trigger: str | None
    stored_leads: int                  # every stored lead of these forms (one row per Meta lead id)
    unattributed_leads: int            # of which assigned to no stored ad: outside every ad-lead KPI
    pending_lead_events: int           # lead notifications waiting for their form to be confirmed
    # ADS-LEADS-CAP: five numbers that are never mixed. Meta's insights count (lags; not capped against), the stored leads
    # whose own Meta lead object names an ad or campaign, and people = distinct valid Indian mobiles (leads without one
    # cannot be de-duplicated and are counted separately).
    insights_leads: int = 0
    verified_attributed_leads: int = 0
    unique_people: int = 0
    leads_without_mobile: int = 0


class FacebookBusinessAssetsIn(ApiModel):
    page_id: str = Field(pattern=r"^[0-9]{1,32}$")
    # Omitted / null = Page only (organic features; Ads stay unavailable until an ad account is selected).
    ad_account_id: str | None = Field(default=None, pattern=r"^[0-9]{1,32}$")


class InstagramIdentityOut(ApiModel):
    id: str
    username: str | None = None


class PixelOut(ApiModel):
    id: str
    name: str


class PixelIn(ApiModel):
    # null clears the selection (website-conversion objectives then become unavailable; lead-form ads are unaffected).
    pixel_id: str | None = Field(default=None, pattern=r"^[0-9]{1,32}$")


class InstagramIdentityIn(ApiModel):
    # null clears the identity (ads then name only the Page).
    instagram_actor_id: str | None = Field(default=None, pattern=r"^[0-9]{1,32}$")


class SelectedAdAccountIn(ApiModel):
    # P1-24: the Admin's own label; Meta's sandbox flag is not read.
    environment: Literal["production", "sandbox"]


class SelectedAdAccountOut(ApiModel):
    id: str
    name: str
    environment: Literal["production", "sandbox", "unlabelled"]
    is_default: bool


class FacebookBusinessOut(ApiModel):
    business_id: str
    status: str
    token_type: str
    expires_at: datetime | None
    data_access_expires_at: datetime | None
    scopes: list[str]
    missing_scopes: list[str]
    pages: list[FacebookBusinessAssetOut]
    ad_accounts: list[FacebookBusinessAssetOut]
    forms: list[FacebookLeadFormOut]
    forms_status: LeadFormsStatusOut | None = None
    page_id: str | None
    ad_account_id: str | None
    ads_available: bool = False  # a Page and an ad account are selected and ads_read is granted
    selected_ad_accounts: list[SelectedAdAccountOut] = []  # P1-24: the default first
    selected_pages: list[SelectedAdAccountOut] = []  # P1-24: Pages selected for workspace sync and publishing
    instagram_identities: list[InstagramIdentityOut] = []
    instagram_actor_id: str | None = None
    pixels: list[PixelOut] = []
    pixel_id: str | None = None
    pixel_verified_at: datetime | None = None
    page_webhook_status: str | None = None
    credential_health: CredentialHealthOut | None = None


class FacebookStatusOut(ApiModel):
    configured: bool
    missing_config: list[str]  # setting names only (never values)
    api_version: str
    requested_scopes: list[str]
    can_manage: bool   # connect / disconnect (Admin+)
    can_publish: bool  # post / reply / hide / delete (facebook:publish, Editor+)
    pages: list[FacebookPageOut]
    business: FacebookBusinessOut | None = None
    auth_token_type: str = "user"


class ConnectUrlOut(ApiModel):
    url: str
    authorization_url: str  # same value (Instagram's field name)
    expires_in_seconds: int


class DailyPointOut(ApiModel):
    date: date  # the day the value covers, in the workspace timezone (M-13); one point per period day, null when not reported
    followers: int | None
    reach: int | None  # that day's unique reach: shown per day, never added up (M-2)
    engagements: int | None


class FacebookSummaryMetricsOut(ApiModel):
    """Each Page KPI over ``period`` with its status (docs/METRICS.md §3.1 rules, shared with the live dashboard)."""
    followers: DashboardMetricOut
    new_followers: DashboardMetricOut
    unfollows: DashboardMetricOut
    net_followers: DashboardMetricOut  # new − unfollows, only when every day of both is reported (M-5)
    reach: DashboardMetricOut  # always unavailable/not_additive: daily unique counts are never summed (M-2)
    views: DashboardMetricOut  # Page media views (page_media_view): views, not impressions (M-1)
    engagements: DashboardMetricOut
    engagement_rate: DashboardMetricOut  # unavailable/not_additive: needs a deduplicated period reach (M-3)
    page_views: DashboardMetricOut


class SummaryOut(ApiModel):
    page_id: str
    days: int
    period: DashboardPeriodOut  # complete days ending yesterday, workspace timezone (M-9)
    metrics: FacebookSummaryMetricsOut
    # Flat values kept for older clients: the metric's value when reported or partial, else null.
    followers: int | None
    followers_delta: int | None  # = metrics.netFollowers
    reach: int | None  # always null (M-2)
    impressions: int | None  # always null: the stored daily value is media views (metrics.views, M-1)
    engagements: int | None
    engagement_rate: float | None  # always null (M-3)
    page_views: int | None
    last_synced_at: datetime | None
    daily: list[DailyPointOut]


class FacebookPostOut(ApiModel):
    id: str
    page_id: str
    fb_post_id: str
    message: str | None
    link: str | None
    permalink: str | None
    created_time: datetime | None
    type: str | None
    media_url: str | None
    likes: int | None
    comments: int | None
    shares: int | None
    reach: int | None
    impressions: int | None
    engaged_users: int | None
    status: str  # published | scheduled | deleted
    scheduled_publish_time: datetime | None
    last_synced_at: datetime | None
    # B6: a post NADIA did not create needs the Owner setting and a typed confirmation before it can be deleted.
    created_in_nadia: bool = False
    media_kind: str | None = None
    # Why the website-link first comment could not be added (missing permission …); the post itself is fine.
    first_comment_warning: str | None = None


class PostsPageOut(ApiModel):
    items: list[FacebookPostOut]
    total: int
    page: int
    page_size: int


class FirstCommentIn(ApiModel):
    """The website link as the post's first comment (``{link}`` = the tracked Kiosk link; added at the end when missing)."""
    enabled: bool = False
    text: str | None = Field(default=None, max_length=1000)


class CreatePostIn(ApiModel):
    message: str | None = Field(default=None, max_length=63_206)
    link: str | None = Field(default=None, max_length=2048)
    image_asset_id: str | None = Field(default=None, max_length=64, pattern=r"^iga_[a-f0-9]+$")
    scheduled_at: datetime | None = None
    # Post calendar: 2–10 photos in one post, or a video (``fbva_``) with an optional JPEG thumbnail and a title.
    photo_asset_ids: list[Annotated[str, Field(max_length=64, pattern=r"^iga_[a-f0-9]+$")]] = Field(default_factory=list, max_length=10)
    video_asset_id: str | None = Field(default=None, max_length=64, pattern=r"^fbva_[a-f0-9]+$")
    thumbnail_asset_id: str | None = Field(default=None, max_length=64, pattern=r"^iga_[a-f0-9]+$")
    title: str | None = Field(default=None, max_length=255)
    first_comment: FirstCommentIn | None = None


class VideoAssetOut(ApiModel):
    id: str
    byte_size: int
    content_type: str


class FacebookCommentOut(ApiModel):
    id: str
    page_id: str
    post_id: str
    fb_comment_id: str
    parent_id: str | None
    author_name: str | None
    from_page: bool
    message: str | None
    created_time: datetime | None
    like_count: int | None
    is_hidden: bool
    replied_by_page: bool
    our_reply_id: str | None
    post_message: str | None
    post_permalink: str | None


class CommentsPageOut(ApiModel):
    items: list[FacebookCommentOut]
    total: int
    page: int
    page_size: int


class EditPostIn(ApiModel):
    message: str = Field(min_length=1, max_length=63_206)


class ReplyIn(ApiModel):
    message: str = Field(min_length=1, max_length=8000)


class HideIn(ApiModel):
    hidden: bool


class OkOut(ApiModel):
    ok: bool = True
    id: str


class SyncQueuedOut(ApiModel):
    """``queued`` means a job exists (queued or running): it never means the sync completed."""
    queued: bool
    page_id: str
    job_id: str | None = None
    status: str | None = None  # queued / running / retrying
    deduplicated: bool = False  # the Page already had an active job; that job is returned


class AssetOut(ApiModel):
    id: str
    byte_size: int
    width: int | None
    height: int | None
    preview_url: str
