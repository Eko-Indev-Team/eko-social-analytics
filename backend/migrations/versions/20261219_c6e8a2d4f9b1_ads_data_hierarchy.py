"""ads_data_hierarchy (ADS-DATA-1)

Additive only: three new tables, no existing table changes.

- ``ads_entities``: every campaign, ad set and ad of a synced ad account (Meta ids, names, status, budgets/goal
  in ``details``). Upserted, never deleted by a failed or partial read.
- ``ads_insights_daily``: one row per (level, Meta object, day) from Meta insights with ``time_increment=1``.
  Additive metrics (impressions, clicks, link clicks, leads, spend) sum over any range; ``reach`` is per day only.
- ``ads_data_sync_states``: per ad account, the sync health (never / complete / partial / failed), the backfill
  window and the day through which every level was read (resumable across runs).

No personal data: Meta object ids, names and aggregated delivery numbers only. The legacy AdMarketer tables
(``ads_meta_ads`` …) and the reports built on them are unchanged.

Downgrade drops the three tables; the next sync after an upgrade reads the hierarchy and history again.

Revision ID: c6e8a2d4f9b1
Revises: b4d2e6f8a1c3
Create Date: 2026-12-19 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c6e8a2d4f9b1'
down_revision: Union[str, None] = 'b4d2e6f8a1c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _workspace(table: str) -> sa.Column:
    return sa.Column("workspace_id", sa.String(64), sa.ForeignKey("workspaces.id", ondelete="CASCADE",
                                                                   name=f"fk_{table}_workspace_id_workspaces"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "ads_entities",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("level", sa.String(8), nullable=False),
        sa.Column("meta_id", sa.String(64), nullable=False),
        sa.Column("account_id", sa.String(64), nullable=False),
        sa.Column("campaign_id", sa.String(64), nullable=True),
        sa.Column("adset_id", sa.String(64), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("effective_status", sa.String(48), nullable=True),
        sa.Column("objective", sa.String(64), nullable=True),
        sa.Column("details", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        _workspace("ads_entities"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ads_entities"),
        sa.UniqueConstraint("workspace_id", "level", "meta_id", name="uq_ads_entities_workspace_id_level_meta_id"),
        sa.CheckConstraint("level IN ('campaign', 'adset', 'ad')", name="ck_ads_entities_entity_level_values"),
    )
    op.create_index("ix_ads_entities_parent", "ads_entities", ["workspace_id", "account_id", "level", "campaign_id"])
    op.create_index("ix_ads_entities_workspace_id", "ads_entities", ["workspace_id"])

    op.create_table(
        "ads_insights_daily",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("level", sa.String(8), nullable=False),
        sa.Column("meta_id", sa.String(64), nullable=False),
        sa.Column("account_id", sa.String(64), nullable=False),
        sa.Column("campaign_id", sa.String(64), nullable=True),
        sa.Column("adset_id", sa.String(64), nullable=True),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("impressions", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("clicks", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("link_clicks", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("leads", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("spend", sa.Numeric(14, 2), server_default="0", nullable=False),
        sa.Column("reach", sa.BigInteger(), nullable=True),
        sa.Column("actions", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        _workspace("ads_insights_daily"),
        sa.PrimaryKeyConstraint("id", name="pk_ads_insights_daily"),
        sa.UniqueConstraint("workspace_id", "level", "meta_id", "day", name="uq_ads_insights_daily_workspace_id_level_meta_id_day"),
        sa.CheckConstraint("level IN ('account', 'campaign', 'adset', 'ad')", name="ck_ads_insights_daily_insight_level_values"),
    )
    op.create_index("ix_ads_insights_daily_account_day", "ads_insights_daily", ["workspace_id", "account_id", "level", "day"])
    op.create_index("ix_ads_insights_daily_workspace_id", "ads_insights_daily", ["workspace_id"])

    op.create_table(
        "ads_data_sync_states",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("account_id", sa.String(64), nullable=False),
        sa.Column("currency", sa.String(8), nullable=True),
        sa.Column("state", sa.String(16), server_default="never", nullable=False),
        sa.Column("backfill_since", sa.Date(), nullable=True),
        sa.Column("insights_from", sa.Date(), nullable=True),
        sa.Column("insights_through", sa.Date(), nullable=True),
        sa.Column("counts", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("problems", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        _workspace("ads_data_sync_states"),
        sa.PrimaryKeyConstraint("id", name="pk_ads_data_sync_states"),
        sa.UniqueConstraint("workspace_id", "account_id", name="uq_ads_data_sync_states_workspace_id_account_id"),
        sa.CheckConstraint("state IN ('never', 'complete', 'partial', 'failed')", name="ck_ads_data_sync_states_data_state_values"),
    )
    op.create_index("ix_ads_data_sync_states_workspace_id", "ads_data_sync_states", ["workspace_id"])


def downgrade() -> None:
    op.drop_table("ads_data_sync_states")
    op.drop_table("ads_insights_daily")
    op.drop_table("ads_entities")
