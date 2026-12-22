"""Workspace-scoped Meta Business Integration System User authorization."""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, WorkspaceOwned


class FacebookBusinessConnection(WorkspaceOwned, Base):
    __tablename__ = "facebook_business_connections"
    __table_args__ = (UniqueConstraint("business_id"), UniqueConstraint("page_id"), UniqueConstraint("ad_account_id"))

    workspace_id: Mapped[str] = mapped_column(String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    business_id: Mapped[str] = mapped_column(String(64))
    token_ciphertext: Mapped[str | None] = mapped_column(Text, deferred=True)
    token_key_version: Mapped[int | None] = mapped_column(Integer)
    token_type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scopes: Mapped[list[str]] = mapped_column(JSONB)
    granular_scopes: Mapped[dict[str, Any]]
    pages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    ad_accounts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    forms: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    page_id: Mapped[str | None] = mapped_column(String(64))
    ad_account_id: Mapped[str | None] = mapped_column(String(64))
    # debug_token ``user_id`` of the stored credential (the Business Integration System User). Used only to match a
    # signed Meta deauthorization/deletion callback; whether Meta sends this ID there is not verified.
    provider_user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    credential_generation: Mapped[int] = mapped_column(Integer, server_default="0")
    # When the OAuth attempt that produced the stored credential started (an older attempt finishing later is ignored).
    credential_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Instagram identity for ads, chosen among the accounts linked to the selected Page (re-checked at publish time).
    instagram_actors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    instagram_actor_id: Mapped[str | None] = mapped_column(String(64))
    # ADS-OAUTH-3: the last lead-form refresh of the selected Page (attemptedAt, refreshedAt, error, partial, added, trigger).
    forms_sync: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    # ADS-OAUTH-2: Pixels / Datasets of the selected ad account (as last read from Meta) and the one an Admin selected.
    pixels: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    pixel_id: Mapped[str | None] = mapped_column(String(64))
    pixel_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
