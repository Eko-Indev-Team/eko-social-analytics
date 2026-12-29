"""messaging_import_runs (import old conversations)

One table: each import of old Messenger / Instagram Direct conversations from Meta's Conversations API (job + history),
at most one queued / running import per workspace. Additive only: no existing table changes. Downgrade drops the table
(the imported messages stay in ``messages``; only the run history goes).

Revision ID: b2d4f6a8c0e3
Revises: f1a3c5e7b9d2
Create Date: 2026-12-28 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b2d4f6a8c0e3"
down_revision: Union[str, None] = "f1a3c5e7b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "messaging_import_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("triggered_by_member_id", sa.String(length=80), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("counts", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status_values"),
        sa.ForeignKeyConstraint(["triggered_by_member_id"], ["team_members.id"],
                                name=op.f("fk_messaging_import_runs_triggered_by_member_id_team_members"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_messaging_import_runs_workspace_id_workspaces"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messaging_import_runs")),
    )
    op.create_index(op.f("ix_messaging_import_runs_workspace_id"), "messaging_import_runs", ["workspace_id"], unique=False)
    op.create_index("ix_messaging_import_runs_workspace_queued", "messaging_import_runs", ["workspace_id", "queued_at"], unique=False)
    op.create_index("uq_messaging_import_runs_one_active", "messaging_import_runs", ["workspace_id"], unique=True,
                    postgresql_where=sa.text("status IN ('queued', 'running')"))


def downgrade() -> None:
    op.drop_index("uq_messaging_import_runs_one_active", table_name="messaging_import_runs")
    op.drop_index("ix_messaging_import_runs_workspace_queued", table_name="messaging_import_runs")
    op.drop_index(op.f("ix_messaging_import_runs_workspace_id"), table_name="messaging_import_runs")
    op.drop_table("messaging_import_runs")
