"""Facebook Page integration (Part B of the unified Facebook + Instagram plan, 2026-11-30).

Provider-sourced records only; demo mode never writes here. Every table is workspace-owned, so the tenant filter in
``app.core.tenancy`` applies. Meta's identifiers (``page_id``, ``fb_post_id``, ``fb_comment_id``) are kept separate from
our primary keys (``fbpg_…``, ``fbpo_…``, ``fbcm_…``).

The Page access token is stored only as Fernet ciphertext (same keyring as Instagram, ``INSTAGRAM_TOKEN_ENCRYPTION_KEY``)
in ``facebook_pages.token_ciphertext`` — deferred-loaded and never part of an API schema. The user access token used during
the connect flow is never stored.
"""

from __future__ import annotations

import datetime as dt
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, WorkspaceOwned

FACEBOOK_PAGE_STATUSES = ("connected", "action_required", "expired", "disconnected")
FACEBOOK_POST_STATUSES = ("published", "scheduled", "deleted")


class FacebookPage(WorkspaceOwned, TimestampMixin, Base):
    """A Facebook Page connected to one workspace (one row per Page per workspace; reconnecting updates it)."""

    __tablename__ = "facebook_pages"
    __table_args__ = (
        UniqueConstraint("workspace_id", "page_id"),
        CheckConstraint("status IN ('connected', 'action_required', 'expired', 'disconnected')", name="status_values"),
        Index("ix_facebook_pages_status_synced", "status", "posts_synced_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    page_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    picture_url: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(200))
    # As returned by the Graph API; NULL means "not returned", never 0.
    followers_count: Mapped[int | None] = mapped_column(Integer)
    fan_count: Mapped[int | None] = mapped_column(Integer)
    # Fernet ciphertext of the long-lived Page access token + the keyring version it was encrypted with.
    token_ciphertext: Mapped[str | None] = mapped_column(Text, deferred=True)
    token_key_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    granted_scopes: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    connected_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last successful sync
    posts_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    insights_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Our own safe error code/message (never raw provider payloads or tokens).
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(Text)
    # Legacy User flow: the app-scoped ID of the person whose login produced the Page token (signed callbacks match it).
    provider_user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # X-5: bumped whenever the stored Page token is replaced, revoked or removed. Jobs and checks capture it and may
    # only change this Page while it is unchanged (a stale worker cannot touch a newer credential).
    credential_generation: Mapped[int] = mapped_column(Integer, server_default="0")
    # When the OAuth attempt that produced the stored token *started*: an older attempt finishing later is ignored.
    credential_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Webhook subscription lifecycle (subscribed / resubscribe_required / unsubscribed / failed).
    webhook_status: Mapped[str | None] = mapped_column(String(24))
    webhook_fields: Mapped[list[Any] | None] = mapped_column()
    webhook_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FacebookPost(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "facebook_posts"
    __table_args__ = (
        UniqueConstraint("page_id", "fb_post_id"),
        CheckConstraint("status IN ('published', 'scheduled', 'deleted')", name="status_values"),
        Index("ix_facebook_posts_page_created", "page_id", "created_time"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    page_id: Mapped[str] = mapped_column(ForeignKey("facebook_pages.id", ondelete="CASCADE"))
    fb_post_id: Mapped[str] = mapped_column(String(128))
    message: Mapped[str | None] = mapped_column(Text)
    link_url: Mapped[str | None] = mapped_column(Text)
    permalink: Mapped[str | None] = mapped_column(Text)
    created_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    type: Mapped[str | None] = mapped_column(String(64))  # Meta's status_type (added_photos, mobile_status_update, shared_story …)
    media_url: Mapped[str | None] = mapped_column(Text)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    reach: Mapped[int | None] = mapped_column(BigInteger)
    impressions: Mapped[int | None] = mapped_column(BigInteger)
    engaged_users: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    scheduled_publish_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Post calendar: what NADIA sent (text | link | photo | photos | video; None = read from Meta) and its media
    # ({"photoAssetIds": [...], "videoAssetId": ..., "thumbnailAssetId": ..., "title": ...}). A ``video`` row holds
    # Meta's *video* id, which the Page feed lists do not return, so the sync never treats it as deleted.
    media_kind: Mapped[str | None] = mapped_column(String(16))
    media: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class FacebookComment(WorkspaceOwned, TimestampMixin, Base):
    """A comment on a Page post. Only the author's display name is kept (no Facebook user id)."""

    __tablename__ = "facebook_comments"
    __table_args__ = (
        UniqueConstraint("page_id", "fb_comment_id"),
        Index("ix_facebook_comments_page_created", "page_id", "created_time"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    page_id: Mapped[str] = mapped_column(ForeignKey("facebook_pages.id", ondelete="CASCADE"))
    post_id: Mapped[str] = mapped_column(ForeignKey("facebook_posts.id", ondelete="CASCADE"), index=True)
    fb_comment_id: Mapped[str] = mapped_column(String(128))
    parent_id: Mapped[str | None] = mapped_column(String(128))  # Meta id of the parent comment (replies only)
    author_name: Mapped[str | None] = mapped_column(String(200))
    from_page: Mapped[bool] = mapped_column(Boolean, server_default="false")  # written by the Page itself
    message: Mapped[str | None] = mapped_column(Text)
    created_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    like_count: Mapped[int | None] = mapped_column(Integer)
    is_hidden: Mapped[bool] = mapped_column(Boolean, server_default="false")
    replied_by_page: Mapped[bool] = mapped_column(Boolean, server_default="false")
    our_reply_id: Mapped[str | None] = mapped_column(String(128))


class FacebookPageDaily(WorkspaceOwned, Base):
    """One row per Page per day. A metric Meta did not return stays NULL (never a fabricated 0)."""

    __tablename__ = "facebook_page_daily"
    __table_args__ = (UniqueConstraint("page_id", "date"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    page_id: Mapped[str] = mapped_column(ForeignKey("facebook_pages.id", ondelete="CASCADE"))
    date: Mapped[dt.date] = mapped_column(Date)
    followers: Mapped[int | None] = mapped_column(BigInteger)
    new_followers: Mapped[int | None] = mapped_column(BigInteger)
    unfollows: Mapped[int | None] = mapped_column(BigInteger)
    reach: Mapped[int | None] = mapped_column(BigInteger)
    impressions: Mapped[int | None] = mapped_column(BigInteger)
    engagements: Mapped[int | None] = mapped_column(BigInteger)
    page_views: Mapped[int | None] = mapped_column(BigInteger)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


FACEBOOK_SYNC_ACTIVE = ("queued", "running", "retrying")


class FacebookSyncJob(WorkspaceOwned, Base):
    """Durable Facebook Page sync job (SYNC-1), modelled on ``instagram_sync_runs``.

    At most one *active* job (queued / running / retrying) per Page is enforced by a partial unique index, so the
    per-Page route, sync-all, the scheduler and agents can never queue duplicates. The job captures the Page's
    ``credential_generation``: a job whose credential was replaced or revoked ends ``stale`` without calling Meta.
    ``claim_token`` is a fencing token: every claim (first run, retry, recovery after a lost worker) increments it, and
    a worker may only write results while its token is still the job's current one."""

    __tablename__ = "facebook_sync_jobs"
    __table_args__ = (
        Index("uq_facebook_sync_jobs_one_active", "page_id", unique=True, postgresql_where=text("status IN ('queued', 'running', 'retrying')")),
        Index("ix_facebook_sync_jobs_status_due", "status", "next_retry_at"),
        Index("ix_facebook_sync_jobs_page_queued", "page_id", "queued_at"),
        CheckConstraint("status IN ('queued', 'running', 'retrying', 'succeeded', 'failed', 'cancelled', 'stale')", name="status_values"),
        CheckConstraint("trigger IN ('manual', 'sync_all', 'scheduled', 'agent', 'connect', 'webhook')", name="trigger_values"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    page_id: Mapped[str] = mapped_column(ForeignKey("facebook_pages.id", ondelete="CASCADE"))
    credential_generation: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(16))
    triggered_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    include_insights: Mapped[bool | None] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(16))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retry_count: Mapped[int] = mapped_column(Integer, server_default="0")
    max_retries: Mapped[int] = mapped_column(Integer, server_default="3")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[int] = mapped_column(Integer, server_default="0")
    dispatch_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_category: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
