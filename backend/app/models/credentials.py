"""Credential health (P1-20): the latest scheduled check of each stored Meta credential.

One row per credential (``kind`` + ``connection_id``): the Instagram connection's token, a Facebook Page token, or the
workspace's Facebook business (System User) credential, which is also the Meta Ads credential. The row never holds a
token. ``status`` is what the provider told us (or could not tell us); see ``app.services.credentials.health``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, WorkspaceOwned

CREDENTIAL_KINDS = ("instagram", "facebook_page", "facebook_business")
HEALTH_STATUSES = ("unknown", "valid", "expiring", "invalid", "insufficient_permissions", "unavailable")


class CredentialHealth(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "credential_health"
    __table_args__ = (
        UniqueConstraint("kind", "connection_id"),
        Index("ix_credential_health_due", "next_check_at"),
        CheckConstraint("kind IN ('instagram', 'facebook_page', 'facebook_business')", name="kind_values"),
        CheckConstraint("status IN ('unknown', 'valid', 'expiring', 'invalid', 'insufficient_permissions', 'unavailable')",
                        name="status_values"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24))
    connection_id: Mapped[str] = mapped_column(String(64))  # instagram_connections.id / facebook_pages.id / workspace id (business)
    status: Mapped[str] = mapped_column(String(32), server_default="unknown")
    # How the status was established: debug_token (documented contract) or the Instagram-Login /me probe.
    method: Mapped[str | None] = mapped_column(String(24))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last check that got an answer
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last attempt (answer or not)
    # Only what the provider reported (or the stored token's own expiry for Instagram Login); NULL = none reported.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_scopes: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    error_code: Mapped[str | None] = mapped_column(String(64))  # our own safe code, never provider text
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default="0")
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # a worker is checking it (no overlap)
    credential_generation: Mapped[int | None] = mapped_column(Integer)  # the generation this status describes
