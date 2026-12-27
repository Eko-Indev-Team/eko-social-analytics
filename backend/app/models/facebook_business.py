"""Workspace-scoped Meta Business Integration System User authorization."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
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


class FacebookBusinessAsset(WorkspaceOwned, Base):
    """P1-24: an ad account an Admin selected for the workspace's business connection, besides or including the default
    (``FacebookBusinessConnection.ad_account_id``). D-3: one asset belongs to one workspace at most (global uniqueness).

    ``environment`` is the Admin's own label (Meta's sandbox flag is not read): ``production``, ``sandbox`` or
    ``unlabelled`` (a default selected before P1-24). It is shown wherever an account is chosen, so sandbox and production
    accounts are never confused; it does not change any credential or permission check."""

    __tablename__ = "facebook_business_assets"
    __table_args__ = (
        UniqueConstraint("asset_type", "asset_id"),
        CheckConstraint("asset_type IN ('ad_account', 'page')", name="asset_type_values"),
        CheckConstraint("environment IN ('production', 'sandbox', 'unlabelled')", name="environment_values"),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("facebook_business_connections.workspace_id", ondelete="CASCADE"), primary_key=True, index=True)
    asset_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    asset_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    environment: Mapped[str] = mapped_column(String(16), server_default="unlabelled")
    selected_by: Mapped[str | None] = mapped_column(String(64))
    selected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

