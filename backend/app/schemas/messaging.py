"""Messaging inbox (P1-1) and webhook operations (P1-23) API shapes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .base import ApiModel


class MessagingStatusOut(ApiModel):
    enabled: bool
    read_only: bool
    demo_workspace: bool
    human_agent_approved: bool
    ai_drafts_available: bool
    ai_drafts_reason: str | None
    can_reply: bool


class ImportAccountOut(ApiModel):
    platform: str
    account_ref: str
    status: str  # imported | capped | scope_missing | unsupported_setup | token_* | permission_denied | provider_unavailable | not_configured
    conversations: int = 0
    messages_saved: int = 0


class ImportCountsOut(ApiModel):
    accounts: list[ImportAccountOut] = []
    conversations: int = 0
    messages_saved: int = 0
    duplicates: int = 0
    skipped: int = 0
    capped: bool = False


class ImportRunOut(ApiModel):
    id: str
    status: Literal["queued", "running", "succeeded", "failed"]
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    counts: ImportCountsOut
    error_code: str | None
    error_message: str | None


class ImportStatusOut(ApiModel):
    """The latest import of old conversations of this workspace (``run`` is null before the first one)."""
    run: ImportRunOut | None
    deduplicated: bool = False


class ReplyWindowOut(ApiModel):
    open: bool
    tag: str | None
    ends_at: datetime | None
    reason: str | None


class ConversationOut(ApiModel):
    id: str
    platform: str
    account_ref: str
    participant_name: str | None
    last_message_at: datetime | None
    last_inbound_at: datetime | None
    unread_count: int
    window: ReplyWindowOut


class ConversationPageOut(ApiModel):
    items: list[ConversationOut]
    total: int
    unread_total: int
    page: int
    page_size: int


class MessageOut(ApiModel):
    id: str
    direction: str
    origin: str
    text: str | None
    status: str
    sent_at: datetime
    message_tag: str | None
    failure_code: str | None
    failure_message: str | None
    has_attachments: bool
    attachment_types: list[str] = []


class ConversationDetailOut(ApiModel):
    conversation: ConversationOut
    messages: list[MessageOut]


class SendIn(ApiModel):
    text: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=8, max_length=80)
    origin: Literal["staff", "ai_draft"] = "staff"


class SendOut(ApiModel):
    message: MessageOut
    conversation: ConversationOut


class DraftOut(ApiModel):
    text: str
    uncertainty: str
    injection_suspected: bool
    requires_human_send: bool


# ------------------------------------------------------------------------------------ P1-23 webhook operations
class WebhookEventOut(ApiModel):
    id: str
    source: str
    object: str
    field: str
    status: str
    attempts: int
    result_code: str | None
    error_message: str | None
    received_at: datetime
    processed_at: datetime | None
    next_attempt_at: datetime | None


class WebhookEventPageOut(ApiModel):
    items: list[WebhookEventOut]
    total: int
    page: int
    page_size: int
    counts: dict[str, int]
    retention_days: int


class WebhookSubscriptionOut(ApiModel):
    source: str
    endpoint_configured: bool
    account: str | None
    account_label: str | None
    subscribed_fields: list[str]
    messaging_field_subscribed: bool
    can_subscribe: bool
    refusal: str | None
    refusal_message: str | None


class WebhookStatusOut(ApiModel):
    subscriptions: list[WebhookSubscriptionOut]
    messaging_enabled: bool
