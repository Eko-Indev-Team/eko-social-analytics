"""Credential health (P1-20): the latest scheduled check of each stored Meta credential.

One row per credential (``kind`` + ``connection_id``): the Instagram connection's token, a Facebook Page token, or the
workspace's Facebook business (System User) credential, which is also the Meta Ads credential. The row never holds a
token. ``status`` is what the provider told us (or could not tell us); see ``app.services.credentials.health``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, text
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


# P1-19: Meta grant revocation on disconnect. One row per disconnect of a Meta connection: the local disconnect is
# recorded together with what happened (or could not happen) to the grant at Meta. Never holds a token: the only
# documented automated revocation (Facebook Login user grants) is made with the *app* access token, so no user
# credential is ever retained for it. ``subject`` (the app-scoped user id the revocation is addressed to) is kept only
# while the revocation is open and cleared once it ends; ``grant_hash`` (SHA-256 of app + subject) stays for matching.
REVOCATION_STATES = (
    "pending", "in_progress", "unknown",                      # open: at most one per grant (partial unique index)
    "confirmed",            # Meta answered success to the documented revocation call (provider evidence)
    "failed",               # Meta refused it (definite answer); access at Meta remains
    "not_sent",             # decided but not sent (demo workspace, switched off, superseded, network error before sending)
    "not_supported",        # no documented revocation contract for this credential: manual removal at Meta
    "skipped_shared",       # the grant is still used by another active connection: never revoked automatically
    "skipped_unverified",   # the grant's identity is incomplete or uncertain: never revoked automatically
    "local_only",           # the person chose to disconnect in NADIA only
    "manually_resolved",    # a person recorded that they removed NADIA at Meta (human evidence, never Meta's)
)
REVOCATION_OPEN_STATES = ("pending", "in_progress", "unknown")
REVOCATION_CONNECTION_KINDS = ("facebook_page", "facebook_business", "instagram")


class CredentialRevocation(WorkspaceOwned, Base):
    __tablename__ = "credential_revocations"
    __table_args__ = (
        CheckConstraint("state IN ('pending', 'in_progress', 'unknown', 'confirmed', 'failed', 'not_sent', 'not_supported', "
                        "'skipped_shared', 'skipped_unverified', 'local_only', 'manually_resolved')", name="state_values"),
        CheckConstraint("connection_kind IN ('facebook_page', 'facebook_business', 'instagram')", name="connection_kind_values"),
        Index("ix_credential_revocations_workspace_created", "workspace_id", "created_at"),
        Index("uq_credential_revocations_one_open_per_grant", "grant_hash", unique=True,
              postgresql_where=text("state IN ('pending', 'in_progress', 'unknown') AND grant_hash IS NOT NULL")),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    connection_kind: Mapped[str] = mapped_column(String(24))
    connection_id: Mapped[str] = mapped_column(String(64))
    connection_label: Mapped[str] = mapped_column(String(200))
    # Which provider contract applies (see app.services.credentials.revocation.CONTRACTS).
    contract: Mapped[str] = mapped_column(String(40))
    grant_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    subject: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str | None] = mapped_column(String(64))
    requested: Mapped[bool] = mapped_column(server_default=text("false"))
    credential_generation: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    error_class: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(400))
    evidence: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    resolution: Mapped[dict[str, Any] | None] = mapped_column()
    requested_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    attempt_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
