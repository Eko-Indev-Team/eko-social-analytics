"""Privacy policies and legal holds (P0-5, P0-6). See docs/PRIVACY.md and ``app.services.privacy``.

Both tables are workspace-owned (the tenant filter applies) and start empty: an absent policy row means ``retain``, and no
retention period is set by the code. Neither table holds personal data about customers; ``approval_reference`` and the
hold ``note`` are internal text written by an Owner and are never shown on a public deletion receipt.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, WorkspaceOwned

POLICY_ACTIONS = ("retain", "delete", "anonymise")
HOLD_REASONS = ("litigation", "regulatory", "investigation", "customer_dispute", "other")


class DataRetentionPolicy(WorkspaceOwned, TimestampMixin, Base):
    """One approved policy per workspace and configurable data class (``app.services.privacy.classes``)."""

    __tablename__ = "data_retention_policies"
    __table_args__ = (
        UniqueConstraint("workspace_id", "data_class", name="uq_data_retention_policies_workspace_class"),
        CheckConstraint("action IN ('retain', 'delete', 'anonymise')", name="action_values"),
        # Never "delete everything now": a period is either absent (no time-based purge) or at least one day.
        CheckConstraint("retain_days IS NULL OR (retain_days >= 1 AND retain_days <= 36500)", name="retain_days_range"),
        CheckConstraint("action <> 'retain' OR retain_days IS NULL", name="retain_has_no_period"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    data_class: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(16), server_default="retain")
    retain_days: Mapped[int | None] = mapped_column(Integer)
    approval_reference: Mapped[str | None] = mapped_column(String(200))
    approved_by_member_id: Mapped[str | None] = mapped_column(String(80), ForeignKey("team_members.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")


class LegalHold(WorkspaceOwned, TimestampMixin, Base):
    """A hold blocks retention purges and the configurable part of deletion requests for its scope.

    ``data_class`` NULL = every configurable class of the workspace. Mandatory removals (credentials, provider
    identifiers) are never blocked by a hold. Released holds stay as history (``released_at``)."""

    __tablename__ = "legal_holds"
    __table_args__ = (
        Index("ix_legal_holds_active", "workspace_id", "data_class", postgresql_where=text("released_at IS NULL")),
        CheckConstraint("reason IN ('litigation', 'regulatory', 'investigation', 'customer_dispute', 'other')", name="reason_values"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    data_class: Mapped[str | None] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(String(500))  # internal; never on a receipt
    placed_by_member_id: Mapped[str | None] = mapped_column(String(80), ForeignKey("team_members.id", ondelete="SET NULL"))
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_by_member_id: Mapped[str | None] = mapped_column(String(80), ForeignKey("team_members.id", ondelete="SET NULL"))
    release_note: Mapped[str | None] = mapped_column(String(500))
