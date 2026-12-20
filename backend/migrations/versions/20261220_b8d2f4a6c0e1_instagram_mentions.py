"""Store fetched Instagram mentions and resumable tagged-media pagination.

Revision ID: b8d2f4a6c0e1
Revises: a6c1e9f3b2d4
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8d2f4a6c0e1"
down_revision: Union[str, None] = "a6c1e9f3b2d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("instagram_connections", sa.Column("tagged_media_cursor", sa.String(length=512), nullable=True))
    op.create_table(
        "instagram_mentions",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("connection_id", sa.String(length=64), nullable=False),
        sa.Column("mention_key", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("ig_media_id", sa.String(length=64), nullable=False),
        sa.Column("ig_comment_id", sa.String(length=64), nullable=True),
        sa.Column("media_type", sa.String(length=32), nullable=True),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("comment_text", sa.Text(), nullable=True),
        sa.Column("permalink", sa.Text(), nullable=True),
        sa.Column("mentioned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", sa.String(length=32), server_default="instagram_api", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["connection_id"], ["instagram_connections.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("connection_id", "mention_key", name="uq_instagram_mentions_connection_key"),
        sa.CheckConstraint("kind IN ('comment', 'caption', 'tag')", name=op.f("ck_instagram_mentions_kind_values")),
    )
    op.create_index("ix_instagram_mentions_connection_id", "instagram_mentions", ["connection_id"])
    op.create_index("ix_instagram_mentions_workspace_id", "instagram_mentions", ["workspace_id"])
    op.create_index("ix_instagram_mentions_connection_created", "instagram_mentions", ["connection_id", "mentioned_at"])


def downgrade() -> None:
    op.drop_index("ix_instagram_mentions_connection_created", table_name="instagram_mentions")
    op.drop_index("ix_instagram_mentions_workspace_id", table_name="instagram_mentions")
    op.drop_index("ix_instagram_mentions_connection_id", table_name="instagram_mentions")
    op.drop_table("instagram_mentions")
    op.drop_column("instagram_connections", "tagged_media_cursor")
