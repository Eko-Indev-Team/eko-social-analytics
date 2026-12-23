"""chat_questions: Chat with NADIA's questions for Claude (queue, answers and the chat's Claude budget)

Revision ID: b7d3f1a9c5e2
Revises: e7a1c3b5d9f2
Create Date: 2026-12-24 10:00:00

Additive only: one new workspace-owned table. The host bridge (backend/scripts/nadia_chat_bridge.sh) claims waiting rows
and hands Claude's reply back; calls and tokens per 24 h / 5 h are counted from these rows (kept two days).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b7d3f1a9c5e2"
down_revision: Union[str, None] = "e7a1c3b5d9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chat_questions",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("member_id", sa.String(length=80), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="waiting", nullable=False),
        sa.Column("lang", sa.String(length=12), server_default="en", nullable=False),
        sa.Column("question", sa.Text(), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=True),
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("context_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("answer", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.CheckConstraint("status IN ('waiting', 'asking', 'answered', 'failed')", name=op.f("ck_chat_questions_status_values")),
        sa.ForeignKeyConstraint(["member_id"], ["team_members.id"], name=op.f("fk_chat_questions_member_id_team_members"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_chat_questions_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_questions")),
    )
    op.create_index(op.f("ix_chat_questions_workspace_id"), "chat_questions", ["workspace_id"], unique=False)
    op.create_index(op.f("ix_chat_questions_asked_at"), "chat_questions", ["asked_at"], unique=False)
    op.create_index("ix_chat_questions_status_created", "chat_questions", ["status", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_chat_questions_status_created", table_name="chat_questions")
    op.drop_index(op.f("ix_chat_questions_asked_at"), table_name="chat_questions")
    op.drop_index(op.f("ix_chat_questions_workspace_id"), table_name="chat_questions")
    op.drop_table("chat_questions")
