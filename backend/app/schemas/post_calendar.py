"""Content calendar shapes (camelCase JSON). No PII: sign-ups are counts only."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from .base import ApiModel
from .facebook import CreatePostIn, FirstCommentIn
from .instagram import PublicationCreateIn


class CalendarFirstCommentOut(ApiModel):
    status: str
    message: str
    error_message: str | None
    posted_at: datetime | None


class CalendarMetricsOut(ApiModel):
    likes: int | None
    comments: int | None
    shares: int | None
    reach: int | None


class CalendarItemOut(ApiModel):
    ref: str  # fbpo_ (Facebook post) | igp_ (NADIA Instagram post) | igm_ (Instagram media) | psi_ (repeat date not on Meta yet)
    platform: Literal["facebook", "instagram"]
    status: Literal["scheduled", "published", "failed"]
    at: datetime | None
    text: str | None
    thumbnail_url: str | None
    media_kind: str | None
    target_name: str | None
    target_picture: str | None
    target_id: str | None
    permalink: str | None
    created_in_nadia: bool
    created_by_name: str | None
    by_agent: bool
    series_id: str | None
    occurrence: int | None
    editable: bool
    reschedulable: bool
    cancellable: bool
    locked_reason: str | None
    waiting_for_window: bool
    first_comment: CalendarFirstCommentOut | None
    error_message: str | None
    metrics: CalendarMetricsOut | None
    organic_signups: int | None


class CalendarOut(ApiModel):
    items: list[CalendarItemOut]
    truncated: bool
    can_publish_facebook: bool
    can_publish_instagram: bool


class RepeatRuleIn(ApiModel):
    frequency: Literal["daily", "weekdays", "weekly"]
    weekdays: list[int] = Field(default_factory=list, max_length=7)  # 0 = Monday … 6 = Sunday
    until: date | None = None
    count: int | None = Field(default=None, ge=2, le=90)


class SeriesCreateIn(ApiModel):
    platform: Literal["facebook", "instagram"]
    page_id: str | None = Field(default=None, max_length=64, pattern=r"^fbpg_[a-f0-9]+$")
    facebook: CreatePostIn | None = None
    instagram: PublicationCreateIn | None = None
    repeat: RepeatRuleIn
    first_comment: FirstCommentIn | None = None


class SeriesItemOut(ApiModel):
    id: str
    occurrence: int
    scheduled_at: datetime
    status: str
    post_ref: str | None
    error_code: str | None
    error_message: str | None


class SeriesOut(ApiModel):
    id: str
    platform: str
    target_id: str
    kind: str
    status: str
    rule: dict
    first_comment: dict
    created_at: datetime | None
    items: list[SeriesItemOut]
    first_comment_warning: str | None = None


class SeriesCancelOut(ApiModel):
    id: str
    status: str
    cancelled: int
    kept: int


class CalendarItemUpdateIn(ApiModel):
    message: str | None = Field(default=None, max_length=63_206)
    scheduled_at: datetime | None = None


class CalendarItemActionOut(ApiModel):
    ref: str
    status: str
    scheduled_at: datetime | None = None
    message: str | None = None
