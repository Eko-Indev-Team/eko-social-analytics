"""Post calendar: repeating posts, the website link added as a first comment, and Facebook video uploads.

* ``PostSeries`` — a repeating Facebook Page or Instagram post ("Daily", "Weekdays", "Weekly on Mon, Wed").
  It keeps the post's content and the repeat rule; each date is a ``PostSeriesItem``.
* ``PostSeriesItem`` — one date of a series. It stays ``pending`` in NADIA until the date comes inside Meta's
  scheduling window (Facebook 30 days, Instagram 75 days); then the calendar job creates the real scheduled post and
  links it (``facebook_post_id`` / ``instagram_publication_id``).
* ``PostFirstComment`` — the website link NADIA adds as the first comment once a post is live (Facebook: as the Page;
  Instagram: as the account). One per post; a missing permission is recorded as ``skipped`` and never fails the post.
* ``FacebookVideoAsset`` — a video uploaded for a Facebook Page video post. Kept until Facebook accepted it and no
  pending date of a series still needs it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, WorkspaceOwned

SERIES_STATUSES = ("active", "cancelled", "finished")
ITEM_STATUSES = ("pending", "scheduled", "published", "failed", "cancelled")
FIRST_COMMENT_STATUSES = ("pending", "posted", "skipped", "failed")


class PostSeries(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "post_series"
    __table_args__ = (
        CheckConstraint("platform IN ('facebook', 'instagram')", name="platform_values"),
        CheckConstraint("status IN ('active', 'cancelled', 'finished')", name="status_values"),
        Index("ix_post_series_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    platform: Mapped[str] = mapped_column(String(16))
    # fbpg_… (Facebook Page) or igc_… (Instagram account): no foreign key, so a disconnected target leaves the history.
    target_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # facebook: text|link|photo|photos|video; instagram: image|carousel|reel|story
    # The post as the composer sent it (text, link, asset ids, media links); never tokens.
    content: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # {"frequency": "daily"|"weekdays"|"weekly", "days": [0..6], "time": "HH:MM", "timezone": "Asia/Kolkata",
    #  "startDate": "YYYY-MM-DD", "until": "YYYY-MM-DD" | None, "count": int | None}
    rule: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # {"enabled": bool, "text": "…{link}…"} — the website link comment added to every post of the series.
    first_comment: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    created_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PostSeriesItem(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "post_series_items"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'scheduled', 'published', 'failed', 'cancelled')", name="status_values"),
        UniqueConstraint("series_id", "scheduled_at"),
        Index("ix_post_series_items_due", "status", "scheduled_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    series_id: Mapped[str] = mapped_column(ForeignKey("post_series.id", ondelete="CASCADE"), index=True)
    occurrence: Mapped[int] = mapped_column(Integer)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    # A text changed for this date only (None = the series text).
    message: Mapped[str | None] = mapped_column(Text)
    facebook_post_id: Mapped[str | None] = mapped_column(ForeignKey("facebook_posts.id", ondelete="SET NULL"))
    instagram_publication_id: Mapped[str | None] = mapped_column(ForeignKey("instagram_publications.id", ondelete="SET NULL"))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)


class PostFirstComment(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "post_first_comments"
    __table_args__ = (
        CheckConstraint("platform IN ('facebook', 'instagram')", name="platform_values"),
        CheckConstraint("status IN ('pending', 'posted', 'skipped', 'failed')", name="status_values"),
        CheckConstraint("(facebook_post_id IS NULL) <> (instagram_publication_id IS NULL)", name="one_post"),
        UniqueConstraint("facebook_post_id"),
        UniqueConstraint("instagram_publication_id"),
        Index("ix_post_first_comments_due", "status", "due_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    platform: Mapped[str] = mapped_column(String(16))
    facebook_post_id: Mapped[str | None] = mapped_column(ForeignKey("facebook_posts.id", ondelete="CASCADE"))
    instagram_publication_id: Mapped[str | None] = mapped_column(ForeignKey("instagram_publications.id", ondelete="CASCADE"))
    # The comment as written, with ``{link}`` where the tracked website link goes.
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    comment_id: Mapped[str | None] = mapped_column(String(128))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))


class FacebookVideoAsset(WorkspaceOwned, Base):
    __tablename__ = "facebook_video_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(32))
    byte_size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)  # emptied once no post needs it any more
    created_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
