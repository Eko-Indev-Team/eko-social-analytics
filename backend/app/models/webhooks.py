"""Meta webhook event log: one row per accepted change (Facebook Page / Instagram event notification).

The row is written and committed *before* the endpoint answers 200, so an accepted event survives a worker or broker
outage; the worker processes it later (``app.services.webhooks.processing``). Not workspace-owned: the workspace is only
known after the event's Page / Instagram account has been matched to an authorized connection, then ``workspace_id``
is filled in.

Deduplication: ``(source, dedup_key)`` is unique. ``dedup_key`` is a SHA-256 of a stable identifier (the lead id for
``leadgen``, the message id for messaging) or of the canonical change payload, so Meta's redeliveries and concurrent
duplicate deliveries insert nothing new.

``payload`` holds only the sanitized change value (ids, comment text, author display name). It never holds tokens,
signatures, Facebook / Instagram user ids or message text, and finished rows are deleted after
``META_WEBHOOK_RETENTION_DAYS`` (``app.services.housekeeping``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

WEBHOOK_SOURCES = ("facebook", "instagram")
WEBHOOK_STATUSES = ("queued", "processing", "retrying", "processed", "ignored", "failed")
ACTIVE_WEBHOOK_STATUSES = ("queued", "processing", "retrying")


class MetaWebhookEvent(Base):
    __tablename__ = "meta_webhook_events"
    __table_args__ = (
        UniqueConstraint("source", "dedup_key"),
        CheckConstraint("source IN ('facebook', 'instagram')", name="source_values"),
        CheckConstraint("status IN ('queued', 'processing', 'retrying', 'processed', 'ignored', 'failed')", name="status_values"),
        Index("ix_meta_webhook_events_status_due", "status", "next_attempt_at"),
        Index("ix_meta_webhook_events_received_at", "received_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # mwh_…
    source: Mapped[str] = mapped_column(String(16))                 # which endpoint / Meta app received it
    app_id: Mapped[str | None] = mapped_column(String(64))          # the receiving Meta app's id (FACEBOOK_APP_ID / INSTAGRAM_APP_ID)
    object: Mapped[str] = mapped_column(String(32))                 # page | instagram | permissions | ad_account | …
    field: Mapped[str] = mapped_column(String(64))                  # leadgen | feed | comments | messages | …
    account_id: Mapped[str | None] = mapped_column(String(64))      # entry.id: Page id / Instagram professional account id
    dedup_key: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    workspace_id: Mapped[str | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Our own short outcome code (lead_saved, unknown_account, token_expired …) and a sanitized message — never raw
    # provider payloads or tokens.
    result_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
