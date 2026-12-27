"""AI insights (stored output only — no model is called in this phase), reports, notifications, activity."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, SmallInteger, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, DemoMixin, TimestampMixin, str_enum, WorkspaceOwned
from .enums import (
    ActionStatus,
    ActivityCategory,
    ActivityOutcome,
    ActorKind,
    InsightCategory,
    InsightPriority,
    InsightStatus,
    NotificationCategory,
    NotificationGroup,
    NotificationPriority,
    NotificationTone,
    ReportRunStatus,
    ReportRunTrigger,
    ReportSchedule,
    ReportScope,
    ReportSource,
    ReportStatus,
    ReportType,
)


class Insight(WorkspaceOwned, TimestampMixin, DemoMixin, Base):
    __tablename__ = "insights"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 100", name="confidence_range"),
        CheckConstraint("origin IN ('demo', 'ai')", name="origin_values"),
        Index("uq_insights_workspace_fingerprint", "workspace_id", "fingerprint", unique=True, postgresql_where=text("fingerprint IS NOT NULL")),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    category: Mapped[InsightCategory] = mapped_column(str_enum(InsightCategory, "insight_category"), index=True)
    priority: Mapped[InsightPriority] = mapped_column(str_enum(InsightPriority, "insight_priority"), index=True)
    confidence: Mapped[int] = mapped_column(SmallInteger)
    title: Mapped[str] = mapped_column(Text)
    observed: Mapped[str] = mapped_column(Text)
    interpretation: Mapped[str] = mapped_column(Text)
    impact: Mapped[dict[str, Any]] = mapped_column()
    primary_link: Mapped[dict[str, Any]] = mapped_column()
    generated_label: Mapped[str] = mapped_column(String(80))
    status: Mapped[InsightStatus] = mapped_column(str_enum(InsightStatus, "insight_status"), index=True)
    completed_step_ids: Mapped[list[Any]] = mapped_column()
    # Evidence layout (telemetry table, reasoning, action steps, artifacts, audit) — presentation document.
    detail: Mapped[dict[str, Any] | None] = mapped_column()
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    # Phase 7 provenance. origin='demo' rows are the seeded demonstration output; origin='ai' rows were generated
    # from database evidence by the configured model (details + evidence in ``ai_meta`` / ``detail``).
    origin: Mapped[str] = mapped_column(String(8), server_default="demo")
    fingerprint: Mapped[str | None] = mapped_column(String(64))  # dedupe key for AI insights
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_meta: Mapped[dict[str, Any] | None] = mapped_column()

    actions: Mapped[list[RecommendedAction]] = relationship(back_populates="insight", cascade="all, delete-orphan")


class RecommendedAction(WorkspaceOwned, TimestampMixin, DemoMixin, Base):
    __tablename__ = "recommended_actions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    insight_id: Mapped[str] = mapped_column(ForeignKey("insights.id", ondelete="CASCADE"), index=True)
    priority: Mapped[InsightPriority] = mapped_column(str_enum(InsightPriority, "action_priority"))
    title: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    metric: Mapped[str] = mapped_column(String(80))
    metric_note: Mapped[str] = mapped_column(String(120))
    metric_note_tone: Mapped[str | None] = mapped_column(String(20))
    impact: Mapped[str] = mapped_column(Text)
    target: Mapped[dict[str, Any]] = mapped_column()
    status: Mapped[ActionStatus] = mapped_column(str_enum(ActionStatus, "action_status"), index=True)
    feedback: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, server_default="0")

    insight: Mapped[Insight] = relationship(back_populates="actions")


class Report(WorkspaceOwned, TimestampMixin, DemoMixin, Base):
    """A saved report configuration.

    ``source = sample``: figures are computed on read from the seeded campaign/content data (the frontend's report
    engine). ``source = live`` (P2-3): figures are computed by the server from the workspace's synced data, one
    :class:`ReportRun` per generation; ``account_id`` is then empty and ``period_days`` the on-demand period."""

    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint("period_end >= period_start", name="period_order"),
        CheckConstraint("(source = 'sample' AND account_id IS NOT NULL AND period_days IS NULL) OR "
                        "(source = 'live' AND account_id IS NULL AND period_days IS NOT NULL AND period_days IN (7, 28, 30, 90))", name="source_fields"),
        CheckConstraint("attachment_format IS NULL OR (source = 'live' AND attachment_format IN ('csv', 'xlsx', 'both'))",
                        name="attachment_format"),
        UniqueConstraint("workspace_id", "code"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    code: Mapped[str] = mapped_column(String(40))  # unique per workspace
    title: Mapped[str] = mapped_column(String(240))
    type: Mapped[ReportType] = mapped_column(str_enum(ReportType, "report_type"), index=True)
    scope: Mapped[ReportScope] = mapped_column(str_enum(ReportScope, "report_scope"))
    source: Mapped[ReportSource] = mapped_column(str_enum(ReportSource, "report_source"), server_default="sample")
    account_id: Mapped[str | None] = mapped_column(ForeignKey("instagram_accounts.id", ondelete="RESTRICT"), index=True)
    period_days: Mapped[int | None] = mapped_column(Integer)
    attachment_format: Mapped[str | None] = mapped_column(String(8))  # live only: what delivery e-mails attach (None = nothing)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    metrics: Mapped[list[Any]] = mapped_column()
    sections: Mapped[list[Any]] = mapped_column()
    compare_baseline: Mapped[bool] = mapped_column(Boolean)
    formats: Mapped[list[Any]] = mapped_column()
    schedule: Mapped[ReportSchedule] = mapped_column(str_enum(ReportSchedule, "report_schedule"))
    # Saved only — nothing is ever emailed in this phase.
    recipients: Mapped[list[Any]] = mapped_column()
    has_content_focus: Mapped[bool] = mapped_column(Boolean, server_default="false")
    status: Mapped[ReportStatus] = mapped_column(str_enum(ReportStatus, "report_status"), index=True)
    icon: Mapped[str] = mapped_column(String(40))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    generated_label: Mapped[str] = mapped_column(String(120))
    created_by: Mapped[str] = mapped_column(String(160))
    next_run_label: Mapped[str | None] = mapped_column(String(120))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    narrative: Mapped[dict[str, Any] | None] = mapped_column()

    campaign_links: Mapped[list[ReportCampaign]] = relationship(cascade="all, delete-orphan", order_by="ReportCampaign.position", lazy="selectin")
    content_links: Mapped[list[ReportContentItem]] = relationship(cascade="all, delete-orphan", order_by="ReportContentItem.position", lazy="selectin")


class ReportRun(WorkspaceOwned, TimestampMixin, Base):
    """P2-3: one generation of a live saved report: its period, state, bounded attempts and server-computed figures
    (a ``LiveReportOut`` dump). A scheduled period has at most one run, so it is generated and delivered once."""

    __tablename__ = "report_runs"
    __table_args__ = (
        CheckConstraint("period_to >= period_from", name="period_order"),
        CheckConstraint("(trigger = 'schedule') = (period_key IS NOT NULL)", name="schedule_key"),
        CheckConstraint("figures_sha256 IS NULL OR figures IS NOT NULL", name="figures_digest"),
        Index("ix_report_runs_status_created", "status", "created_at"),
        Index("uq_report_runs_scheduled_period", "report_id", "period_key", unique=True, postgresql_where=text("trigger = 'schedule'")),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    trigger: Mapped[ReportRunTrigger] = mapped_column(str_enum(ReportRunTrigger, "report_run_trigger"))
    period_key: Mapped[str | None] = mapped_column(String(16))  # 2026-W51 / 2026-11 (scheduled runs only)
    period_from: Mapped[date] = mapped_column(Date)
    period_to: Mapped[date] = mapped_column(Date)
    status: Mapped[ReportRunStatus] = mapped_column(str_enum(ReportRunStatus, "report_run_status"))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    figures: Mapped[dict[str, Any] | None] = mapped_column()
    # SHA-256 of the stored figures; once set, a database trigger refuses any change to figures or digest
    figures_sha256: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[str | None] = mapped_column(String(160))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportCampaign(Base):
    __tablename__ = "report_campaigns"

    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), primary_key=True, index=True)
    position: Mapped[int] = mapped_column(Integer, server_default="0")


class ReportContentItem(Base):
    __tablename__ = "report_content_items"

    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), primary_key=True)
    content_id: Mapped[str] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, server_default="0")


class Notification(WorkspaceOwned, TimestampMixin, DemoMixin, Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    category: Mapped[NotificationCategory] = mapped_column(str_enum(NotificationCategory, "notification_category"), index=True)
    priority: Mapped[NotificationPriority] = mapped_column(str_enum(NotificationPriority, "notification_priority"))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    emphasis: Mapped[list[Any] | None] = mapped_column()
    quote: Mapped[str | None] = mapped_column(Text)
    time_label: Mapped[str] = mapped_column(String(60))
    timestamp_label: Mapped[str] = mapped_column(String(80))
    group: Mapped[NotificationGroup] = mapped_column("group_key", str_enum(NotificationGroup, "notification_group"))
    read: Mapped[bool] = mapped_column(Boolean, server_default="false", index=True)
    href: Mapped[str | None] = mapped_column(Text)
    icon: Mapped[str] = mapped_column(String(40))
    tone: Mapped[NotificationTone] = mapped_column(str_enum(NotificationTone, "notification_tone"))
    badge: Mapped[dict[str, Any]] = mapped_column()
    tags: Mapped[list[Any]] = mapped_column()
    primary_action: Mapped[dict[str, Any]] = mapped_column()
    secondary_action: Mapped[dict[str, Any] | None] = mapped_column()
    meta: Mapped[list[Any]] = mapped_column()
    report_id: Mapped[str | None] = mapped_column(ForeignKey("reports.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    # The agent whose tool created this notification (null for everything else), so every alert has one owner.
    agent_key: Mapped[str | None] = mapped_column(String(48))
    # Core notification service (P2-2). A row with a recipient is that member's own; a row without one (seed data and
    # notifications written before P2-2) is shared by the workspace, as before.
    recipient_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="CASCADE"))
    event_type: Mapped[str | None] = mapped_column(String(80))  # e.g. "sync.failed"; NULL for legacy rows
    event_key: Mapped[str | None] = mapped_column(String(200))  # idempotency key: one row per (workspace, recipient, key)
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(120))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("uq_notifications_event", "workspace_id", "recipient_member_id", "event_key", unique=True,
              postgresql_where=text("event_key IS NOT NULL AND recipient_member_id IS NOT NULL")),
        Index("ix_notifications_inbox", "workspace_id", "recipient_member_id", "read"),
    )


class NotificationPreference(WorkspaceOwned, Base):
    """One member's own notification choices (P2-2). No row = the defaults: every category in-app, no e-mail."""

    __tablename__ = "notification_preferences"

    member_id: Mapped[str] = mapped_column(ForeignKey("team_members.id", ondelete="CASCADE"), primary_key=True)
    categories: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))  # category -> bool; missing = on
    email_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class NotificationDelivery(WorkspaceOwned, TimestampMixin, Base):
    """An optional external delivery (e-mail) of one notification. The notification itself never depends on it."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("notification_id", "channel"),
        CheckConstraint("channel IN ('email')", name="channel"),
        CheckConstraint("status IN ('pending', 'sending', 'sent', 'failed')", name="status"),
        Index("ix_notification_deliveries_due", "status", "next_attempt_at"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    notification_id: Mapped[str] = mapped_column(ForeignKey("notifications.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(120))  # an error class or reason code, never message content
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # files the SMTP server accepted with the message (name, bytes, sha256), written only after acceptance
    attachments: Mapped[list[Any] | None] = mapped_column()
    attachment_note: Mapped[str | None] = mapped_column(String(40))  # why files were left out, if they were


class ActivityActor(DemoMixin, Base):
    """System / AI actors in the audit log. Human actors are ``team_members`` rows."""

    __tablename__ = "activity_actors"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    kind: Mapped[ActorKind] = mapped_column(str_enum(ActorKind, "actor_kind"))
    name: Mapped[str] = mapped_column(String(160))
    short_label: Mapped[str] = mapped_column(String(80))
    icon: Mapped[str | None] = mapped_column(String(40))
    position: Mapped[int] = mapped_column(Integer, server_default="0")


class ActivityEvent(WorkspaceOwned, DemoMixin, Base):
    __tablename__ = "activity_events"
    __table_args__ = (Index("ix_activity_events_occurred_at", "occurred_at"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    category: Mapped[ActivityCategory] = mapped_column(str_enum(ActivityCategory, "activity_category"), index=True)
    kind: Mapped[str] = mapped_column(String(80))
    kind_icon: Mapped[str] = mapped_column(String(40))
    kind_tone: Mapped[str] = mapped_column(String(20))
    kind_icon_class: Mapped[str | None] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(Text)
    title_tag: Mapped[dict[str, Any] | None] = mapped_column()
    summary: Mapped[str] = mapped_column(Text)
    narrative: Mapped[str] = mapped_column(Text)
    target: Mapped[dict[str, Any]] = mapped_column()
    # Either a team_members.id or an activity_actors.id (validated by the service layer).
    actor_id: Mapped[str] = mapped_column(String(80), index=True)
    account_id: Mapped[str | None] = mapped_column(ForeignKey("instagram_accounts.id", ondelete="SET NULL"), index=True)
    outcome: Mapped[ActivityOutcome] = mapped_column(str_enum(ActivityOutcome, "activity_outcome"), index=True)
    outcome_label: Mapped[str | None] = mapped_column(String(80))
    response_status: Mapped[str] = mapped_column(String(80))
    origin: Mapped[str] = mapped_column(String(160))
    # Request provenance (P0-7). NULL for background work, demo rows and rows written before the column existed.
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    request_id: Mapped[str | None] = mapped_column(String(64), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column()
    diff: Mapped[list[Any] | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
