"""unified campaigns: platform on campaigns, studio drafts and ad leads; drafts linked to campaigns; lead-form destination

Revision ID: b3f1c9d2e4a7
Revises: fafb675e9ba0
Create Date: 2026-11-30 10:00:00

* ``campaigns.platform`` ('facebook' | 'instagram' | 'both'), existing rows become 'instagram' (every campaign so far was
  an Instagram planning record). ``campaigns.account_id`` becomes nullable (a Facebook-only campaign has no Instagram
  account). ``campaigns.studio_draft_id`` → ``ads_studio_drafts.id`` (ON DELETE SET NULL).
* ``ads_studio_drafts.platform`` (default 'both') and ``ads_studio_drafts.campaign_id`` → ``campaigns.id`` (SET NULL).
* ``ads_leads.platform`` ('facebook' | 'instagram' | NULL = Meta did not say), filled by the next Meta sync.

The lead-form destination needs no column: it lives in the draft's ``brief`` JSON.

Downgrade removes the new columns (platform labels and draft links are lost). ``campaigns.account_id`` becomes NOT NULL
again only when every campaign has an Instagram account; while Facebook-only campaigns exist it stays nullable (a
warning is printed) rather than deleting campaigns or inventing an account for them.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b3f1c9d2e4a7"
down_revision: Union[str, None] = "fafb675e9ba0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- campaigns ------------------------------------------------------------------------------------------
    op.add_column("campaigns", sa.Column("platform", sa.String(length=16), server_default="instagram", nullable=False))
    op.create_check_constraint(op.f("ck_campaigns_platform_values"), "campaigns", "platform IN ('facebook', 'instagram', 'both')")
    op.create_index(op.f("ix_campaigns_platform"), "campaigns", ["platform"], unique=False)
    op.alter_column("campaigns", "account_id", existing_type=sa.String(length=64), nullable=True)
    op.add_column("campaigns", sa.Column("studio_draft_id", sa.String(length=64), nullable=True))
    op.create_index(op.f("ix_campaigns_studio_draft_id"), "campaigns", ["studio_draft_id"], unique=False)
    op.create_foreign_key(op.f("fk_campaigns_studio_draft_id_ads_studio_drafts"), "campaigns", "ads_studio_drafts",
                          ["studio_draft_id"], ["id"], ondelete="SET NULL")

    # --- ads_studio_drafts ----------------------------------------------------------------------------------
    op.add_column("ads_studio_drafts", sa.Column("platform", sa.String(length=16), server_default="both", nullable=False))
    op.create_check_constraint(op.f("ck_ads_studio_drafts_platform_values"), "ads_studio_drafts",
                               "platform IN ('facebook', 'instagram', 'both')")
    op.add_column("ads_studio_drafts", sa.Column("campaign_id", sa.String(length=80), nullable=True))
    op.create_index(op.f("ix_ads_studio_drafts_campaign_id"), "ads_studio_drafts", ["campaign_id"], unique=False)
    op.create_foreign_key(op.f("fk_ads_studio_drafts_campaign_id_campaigns"), "ads_studio_drafts", "campaigns",
                          ["campaign_id"], ["id"], ondelete="SET NULL")

    # --- ads_leads ------------------------------------------------------------------------------------------
    op.add_column("ads_leads", sa.Column("platform", sa.String(length=16), nullable=True))
    op.create_check_constraint(op.f("ck_ads_leads_platform_values"), "ads_leads",
                               "platform IS NULL OR platform IN ('facebook', 'instagram')")


def downgrade() -> None:
    orphans = op.get_bind().execute(sa.text("SELECT count(*) FROM campaigns WHERE account_id IS NULL")).scalar() or 0

    op.drop_constraint(op.f("ck_ads_leads_platform_values"), "ads_leads", type_="check")
    op.drop_column("ads_leads", "platform")

    op.drop_constraint(op.f("fk_ads_studio_drafts_campaign_id_campaigns"), "ads_studio_drafts", type_="foreignkey")
    op.drop_index(op.f("ix_ads_studio_drafts_campaign_id"), table_name="ads_studio_drafts")
    op.drop_column("ads_studio_drafts", "campaign_id")
    op.drop_constraint(op.f("ck_ads_studio_drafts_platform_values"), "ads_studio_drafts", type_="check")
    op.drop_column("ads_studio_drafts", "platform")

    op.drop_constraint(op.f("fk_campaigns_studio_draft_id_ads_studio_drafts"), "campaigns", type_="foreignkey")
    op.drop_index(op.f("ix_campaigns_studio_draft_id"), table_name="campaigns")
    op.drop_column("campaigns", "studio_draft_id")
    if orphans:
        print(f"WARNING: {orphans} Facebook-only campaign(s) have no Instagram account; campaigns.account_id is left nullable.")
    else:
        op.alter_column("campaigns", "account_id", existing_type=sa.String(length=64), nullable=False)
    op.drop_index(op.f("ix_campaigns_platform"), table_name="campaigns")
    op.drop_constraint(op.f("ck_campaigns_platform_values"), "campaigns", type_="check")
    op.drop_column("campaigns", "platform")
