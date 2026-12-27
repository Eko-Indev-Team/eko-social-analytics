"""Unit 10 (X-12, P1-2 slice A + B): synced content and comments of a live workspace.

Every number here is a value Meta reported and a sync stored; nothing is estimated, filled or summed. Each metric is a
``SyncedMetricOut`` whose ``status`` says what a missing value means, so a client never has to guess a zero:

* ``reported``: Meta returned the value (``value`` is set, ``capturedAt`` is when the sync stored it);
* ``unavailable``: the platform has this metric for this item, but Meta did not return it, or no sync has fetched it
  yet (``value`` is null, never 0);
* ``not_applicable``: the platform does not have this metric for this kind of item (``value`` is null).

Definitions, Meta sources and limits: docs/METRICS.md (section "Synced content and comments").
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from app.schemas.base import ApiModel
from app.schemas.instagram import LiveCommentAiOut

MetricStatus = Literal["reported", "unavailable", "not_applicable"]
SyncedPlatform = Literal["instagram", "facebook"]
ContentFormat = Literal["reel", "image", "video", "carousel", "story", "post", "other"]


class SyncedMetricOut(ApiModel):
    value: int | None
    status: MetricStatus
    captured_at: datetime | None


class SyncedContentMetricsOut(ApiModel):
    likes: SyncedMetricOut
    comments: SyncedMetricOut
    shares: SyncedMetricOut
    saves: SyncedMetricOut
    reach: SyncedMetricOut
    views: SyncedMetricOut
    impressions: SyncedMetricOut
    total_interactions: SyncedMetricOut


class SyncSourceOut(ApiModel):
    """One stored Instagram account or Facebook Page whose synced rows this workspace holds."""

    platform: SyncedPlatform
    id: str
    name: str
    status: str
    last_synced_at: datetime | None


class SyncedContentItemOut(ApiModel):
    id: str
    platform: SyncedPlatform
    account_id: str
    account_name: str
    format: ContentFormat
    media_type: str | None  # Meta's own value: Instagram media_type / media_product_type, Facebook status_type
    caption: str | None
    permalink: str | None
    thumbnail_url: str | None
    posted_at: datetime | None
    metrics: SyncedContentMetricsOut
    source: Literal["synced"] = "synced"
    synced_at: datetime | None


class SyncedCountsOut(ApiModel):
    all: int
    instagram: int
    facebook: int


class SyncedContentPageOut(ApiModel):
    items: list[SyncedContentItemOut]
    total: int
    counts: SyncedCountsOut
    page: int
    page_size: int
    sources: list[SyncSourceOut]
    last_synced_at: datetime | None


class MetricObservationOut(ApiModel):
    metric: str
    value: int | None
    status: Literal["reported", "unavailable"]
    captured_at: datetime


class SyncedContentDetailOut(ApiModel):
    item: SyncedContentItemOut
    history: list[MetricObservationOut]  # Instagram insight snapshots, oldest first; empty for Facebook (latest only)
    history_available: bool
    stored_comments: int  # comments of this item that a sync stored in NADIA (not Meta's comment count)
    sources: list[SyncSourceOut]


class SyncedCommentPostOut(ApiModel):
    id: str
    caption: str | None
    permalink: str | None
    posted_at: datetime | None


class SyncedCommentOut(ApiModel):
    id: str
    platform: SyncedPlatform
    account_id: str
    account_name: str
    text: str | None
    author: str | None
    from_account: bool  # written by the connected account / Page itself
    is_reply: bool
    like_count: int | None  # null = Meta did not return it, never 0
    hidden: bool | None  # null = Meta did not say
    commented_at: datetime | None
    post: SyncedCommentPostOut | None
    source: Literal["synced"] = "synced"
    synced_at: datetime | None
    ai: LiveCommentAiOut | None = None  # newest AI label (Instagram, and people's comments on the Facebook Page)


class SyncedCommentsPageOut(ApiModel):
    items: list[SyncedCommentOut]
    total: int
    counts: SyncedCountsOut
    page: int
    page_size: int
    sources: list[SyncSourceOut]
    last_synced_at: datetime | None
