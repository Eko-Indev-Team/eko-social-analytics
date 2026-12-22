"""meta_webhook_events: durable log of Meta (Facebook Page / Instagram) webhook events; 'webhook' sync trigger

Revision ID: a3e9c7b5d1f2
Revises: f1c3d5e7a9b2
Create Date: 2026-12-04 10:00:00

Additive only: a new table, and the instagram_sync_runs trigger check now also allows 'webhook' (an Instagram comment
webhook for media NADIA has not stored yet queues a normal sync). Downgrade turns 'webhook' runs into 'scheduled' ones
before restoring the old check, so no row is lost.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a3e9c7b5d1f2"
down_revision: Union[str, None] = "f1c3d5e7a9b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "meta_webhook_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("app_id", sa.String(length=64), nullable=True),
        sa.Column("object", sa.String(length=32), nullable=False),
        sa.Column("field", sa.String(length=64), nullable=False),
        sa.Column("account_id", sa.String(length=64), nullable=True),
        sa.Column("dedup_key", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.CheckConstraint("source IN ('facebook', 'instagram')", name=op.f("ck_meta_webhook_events_source_values")),
        sa.CheckConstraint("status IN ('queued', 'processing', 'retrying', 'processed', 'ignored', 'failed')",
                           name=op.f("ck_meta_webhook_events_status_values")),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_meta_webhook_events_workspace_id_workspaces"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meta_webhook_events")),
        sa.UniqueConstraint("source", "dedup_key", name=op.f("uq_meta_webhook_events_source_dedup_key")),
    )
    op.create_index(op.f("ix_meta_webhook_events_workspace_id"), "meta_webhook_events", ["workspace_id"], unique=False)
    op.create_index("ix_meta_webhook_events_status_due", "meta_webhook_events", ["status", "next_attempt_at"], unique=False)
    op.create_index("ix_meta_webhook_events_received_at", "meta_webhook_events", ["received_at"], unique=False)

    op.drop_constraint("trigger_values", "instagram_sync_runs", type_="check")
    op.create_check_constraint("trigger_values", "instagram_sync_runs", "trigger IN ('connect', 'manual', 'scheduled', 'webhook')")


def downgrade() -> None:
    op.execute("UPDATE instagram_sync_runs SET trigger = 'scheduled' WHERE trigger = 'webhook'")
    op.drop_constraint("trigger_values", "instagram_sync_runs", type_="check")
    op.create_check_constraint("trigger_values", "instagram_sync_runs", "trigger IN ('connect', 'manual', 'scheduled')")

    op.drop_index("ix_meta_webhook_events_received_at", table_name="meta_webhook_events")
    op.drop_index("ix_meta_webhook_events_status_due", table_name="meta_webhook_events")
    op.drop_index(op.f("ix_meta_webhook_events_workspace_id"), table_name="meta_webhook_events")
    op.drop_table("meta_webhook_events")
