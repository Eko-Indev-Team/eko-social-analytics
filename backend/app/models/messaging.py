"""Messaging inbox (P1-1): Messenger and Instagram Direct conversations of the workspace's connected Pages / accounts.

Every table is workspace-owned (tenant filter in ``app.core.tenancy``). Rows exist only when ``MESSAGING_ENABLED`` is
on: the worker fetches each message by its Meta id with the connection's own token (the webhook log keeps no text).

* ``conversations`` — one per (workspace, platform, business account, customer). ``participant_id`` is the
  page-scoped / Instagram-scoped id Meta gives the customer (personal data); ``last_inbound_at`` drives the reply window.
* ``messages`` — ``(workspace_id, platform, provider_message_id)`` is unique, so a redelivered or replayed webhook stores
  a message once. An outbound reply is written (``sending``) *before* Meta is called, under a unique
  ``(workspace_id, idempotency_key)``, so a double click or a retried request can never send twice.
* ``message_attachments`` — the attachment type only (Meta's attachment URLs expire and are not stored).
"""

from __future__ import annotations

from datetime import datetime

from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, WorkspaceOwned

MESSAGING_PLATFORMS = ("facebook", "instagram")
MESSAGE_DIRECTIONS = ("inbound", "outbound")
# sending: written before the Meta call; sent: Meta returned a message id; failed: Meta refused (nothing was delivered);
# unknown: no answer (timeout / network) — it may or may not have been delivered, so it is never retried automatically.
MESSAGE_STATUSES = ("received", "sending", "sent", "failed", "unknown")
MESSAGE_ORIGINS = ("customer", "staff", "ai_draft", "page_echo")
IMPORT_STATUSES = ("queued", "running", "succeeded", "failed")
IMPORT_ACTIVE = ("queued", "running")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class Conversation(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "platform", "account_external_id", "participant_id"),
        CheckConstraint(_in("platform", MESSAGING_PLATFORMS), name="platform_values"),
        Index("ix_conversations_workspace_last_message", "workspace_id", "last_message_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # mcv_…
    platform: Mapped[str] = mapped_column(String(16))
    # The connected business side: facebook_pages.id (fbpg_…) or instagram_connections.id (igc_…), and its Meta id.
    account_ref: Mapped[str] = mapped_column(String(64))
    account_external_id: Mapped[str] = mapped_column(String(64))
    participant_id: Mapped[str] = mapped_column(String(64))       # PSID / IGSID (personal data)
    participant_name: Mapped[str | None] = mapped_column(String(200))
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unread_count: Mapped[int] = mapped_column(Integer, server_default="0")


class Message(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("workspace_id", "platform", "provider_message_id"),
        UniqueConstraint("workspace_id", "idempotency_key"),
        CheckConstraint(_in("platform", MESSAGING_PLATFORMS), name="platform_values"),
        CheckConstraint(_in("direction", MESSAGE_DIRECTIONS), name="direction_values"),
        CheckConstraint(_in("status", MESSAGE_STATUSES), name="status_values"),
        CheckConstraint(_in("origin", MESSAGE_ORIGINS), name="origin_values"),
        Index("ix_messages_conversation_sent", "conversation_id", "sent_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # msg_…
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    platform: Mapped[str] = mapped_column(String(16))
    provider_message_id: Mapped[str | None] = mapped_column(String(200))  # Meta's mid (NULL until Meta accepted a reply)
    direction: Mapped[str] = mapped_column(String(16))
    origin: Mapped[str] = mapped_column(String(16))
    text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    sent_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    # Messenger tag used for a reply after 24 hours (HUMAN_AGENT), else NULL (standard RESPONSE).
    message_tag: Mapped[str | None] = mapped_column(String(32))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_message: Mapped[str | None] = mapped_column(Text)
    has_attachments: Mapped[bool] = mapped_column(Boolean, server_default="false")


class MessageAttachment(WorkspaceOwned, Base):
    __tablename__ = "message_attachments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # mat_…
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    attachment_type: Mapped[str] = mapped_column(String(32))  # image | video | audio | file | share | story_mention | …
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MessagingImportRun(WorkspaceOwned, Base):
    """One import of old conversations from Meta's Conversations API (job + history; ``services.messaging.history``).

    At most one queued / running import per workspace (partial unique index), so repeated clicks cannot pile up.
    ``counts`` holds totals and a per-account summary (ids and our own codes only, never message text); the error fields
    hold our own safe codes and messages, never tokens or provider payloads."""

    __tablename__ = "messaging_import_runs"
    __table_args__ = (
        Index("uq_messaging_import_runs_one_active", "workspace_id", unique=True, postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_messaging_import_runs_workspace_queued", "workspace_id", "queued_at"),
        CheckConstraint(_in("status", IMPORT_STATUSES), name="status_values"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # mir_…
    status: Mapped[str] = mapped_column(String(16))
    triggered_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
