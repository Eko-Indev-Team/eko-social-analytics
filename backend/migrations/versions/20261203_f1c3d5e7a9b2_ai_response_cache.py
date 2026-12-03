"""ai_response_cache: 7-day cache of structured AI answers (claude_cli frugality)

Revision ID: f1c3d5e7a9b2
Revises: e5b8c1d4a2f6
Create Date: 2026-12-03 10:00:00

Identical requests (same system prompt, masked user payload, schema and model) are answered from here for 7 days, so
repeats cost nothing on the shared Claude subscription. Workspace-scoped (CASCADE with the workspace).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f1c3d5e7a9b2"
down_revision: Union[str, None] = "e5b8c1d4a2f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_response_cache",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("task", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("hits", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_ai_response_cache_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_response_cache")),
        sa.UniqueConstraint("workspace_id", "cache_key", name=op.f("uq_ai_response_cache_workspace_id_cache_key")),
    )
    op.create_index(op.f("ix_ai_response_cache_workspace_id"), "ai_response_cache", ["workspace_id"], unique=False)
    op.create_index(op.f("ix_ai_response_cache_expires_at"), "ai_response_cache", ["expires_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_ai_response_cache_expires_at"), table_name="ai_response_cache")
    op.drop_index(op.f("ix_ai_response_cache_workspace_id"), table_name="ai_response_cache")
    op.drop_table("ai_response_cache")
