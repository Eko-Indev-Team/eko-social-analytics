"""direct_messages: Instagram / Messenger DMs for the DM Responder agent

Revision ID: c8e4a2f6b0d3
Revises: a6c2e8f4b1d9
Create Date: 2026-12-25 20:00:00

Phase 3 of docs/AGENTS_PLAN.md §2b. Additive only: one new workspace-scoped table. NADIA stored no DMs before (the
webhook kept only metadata); rows are written at webhook intake only while ``dm_responder`` is switched on for the
workspace, and deleted after 30 days.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c8e4a2f6b0d3"
down_revision: Union[str, None] = "a6c2e8f4b1d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

T = "direct_messages"


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("account_id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=64), nullable=False),
        sa.Column("mid", sa.String(length=128), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("has_attachments", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f(f"fk_{T}_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.CheckConstraint("platform IN ('instagram', 'facebook')", name=op.f(f"ck_{T}_platform_values")),
        sa.CheckConstraint("direction IN ('in', 'out')", name=op.f(f"ck_{T}_direction_values")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{T}")),
        sa.UniqueConstraint("platform", "mid", name=op.f(f"uq_{T}_platform_mid")),
    )
    op.create_index(op.f(f"ix_{T}_workspace_id"), T, ["workspace_id"], unique=False)
    op.create_index("ix_direct_messages_workspace_thread", T, ["workspace_id", "platform", "thread_id", "sent_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_direct_messages_workspace_thread", table_name=T)
    op.drop_index(op.f(f"ix_{T}_workspace_id"), table_name=T)
    op.drop_table(T)
