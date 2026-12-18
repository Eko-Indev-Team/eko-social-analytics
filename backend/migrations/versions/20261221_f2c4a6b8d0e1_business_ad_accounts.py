"""business_ad_accounts (P1-24)

Several ad accounts per workspace. Adds ``facebook_business_assets`` (the ad accounts an Admin selected for the
workspace's business connection, each labelled production, sandbox or unlabelled) and ``ads_studio_drafts.ad_account_id``
(the account chosen for a draft; NULL = the workspace default).

Data-preserving: every existing connection's selected ad account becomes a row labelled ``unlabelled``; the connection
keeps it as its default, so nothing that worked before changes. D-3: an asset stays in one workspace (unique asset id).
Downgrade drops the table and the column; the default selection on each connection is untouched.

Revision ID: f2c4a6b8d0e1
Revises: e8a1c4f7b2d9
Create Date: 2026-12-21 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f2c4a6b8d0e1'
down_revision: Union[str, None] = 'e8a1c4f7b2d9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "facebook_business_assets",
        sa.Column("workspace_id", sa.String(64), sa.ForeignKey("facebook_business_connections.workspace_id", ondelete="CASCADE",
                                name=op.f("fk_facebook_business_assets_workspace_id_facebook_business_connections")), nullable=False),
        sa.Column("asset_type", sa.String(16), nullable=False),
        sa.Column("asset_id", sa.String(64), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False, server_default="unlabelled"),
        sa.Column("selected_by", sa.String(64), nullable=True),
        sa.Column("selected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("workspace_id", "asset_type", "asset_id", name=op.f("pk_facebook_business_assets")),
        sa.UniqueConstraint("asset_type", "asset_id", name=op.f("uq_facebook_business_assets_asset_type_asset_id")),
        sa.CheckConstraint("asset_type IN ('ad_account')", name=op.f("ck_facebook_business_assets_asset_type_values")),
        sa.CheckConstraint("environment IN ('production', 'sandbox', 'unlabelled')",
                           name=op.f("ck_facebook_business_assets_environment_values")),
    )
    op.create_index(op.f("ix_facebook_business_assets_workspace_id"), "facebook_business_assets", ["workspace_id"])
    op.execute("""
        INSERT INTO facebook_business_assets (workspace_id, asset_type, asset_id, environment)
        SELECT workspace_id, 'ad_account', ad_account_id, 'unlabelled'
        FROM facebook_business_connections WHERE ad_account_id IS NOT NULL
    """)
    op.add_column("ads_studio_drafts", sa.Column("ad_account_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("ads_studio_drafts", "ad_account_id")
    op.drop_index(op.f("ix_facebook_business_assets_workspace_id"), table_name="facebook_business_assets")
    op.drop_table("facebook_business_assets")
