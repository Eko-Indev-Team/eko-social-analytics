"""Live audience (Batch 14, P1-2): ``GET /audience/live``. Built only from synced Instagram observations."""

from __future__ import annotations

from datetime import datetime

from app.schemas.base import ApiModel
from app.schemas.instagram import HistoryPointOut


class FollowerChangeOut(ApiModel):
    """Net follower change between the first and last day with a stored follower count in the period. Null with a
    reason when fewer than two days were observed: it is never computed from one observation or a filled-in value."""

    status: str  # ok | unavailable
    value: int | None
    from_date: datetime | None
    to_date: datetime | None
    reason: str | None


class DemographicsOut(ApiModel):
    status: str  # not_synced
    reason: str


class LiveAudienceAccountOut(ApiModel):
    id: str
    username: str
    name: str | None
    profile_picture_url: str | None
    followers_count: int | None
    follows_count: int | None
    profile_fetched_at: datetime | None
    last_synced_at: datetime | None
    follower_change: FollowerChangeOut
    follower_series: list[HistoryPointOut]
    observed_days: int
    demographics: DemographicsOut


class LiveAudienceOut(ApiModel):
    source: str = "instagram_api"
    days: int
    synced_at: datetime | None
    accounts: list[LiveAudienceAccountOut]
    note: str
