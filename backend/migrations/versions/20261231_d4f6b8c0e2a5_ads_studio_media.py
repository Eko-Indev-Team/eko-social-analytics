"""ads_studio_media + ads_studio_media_chunks (video and carousel ads)

Two tables: the videos and pictures of video / carousel ads in an Ad Studio draft (``ads_studio_media``: one row per
video, thumbnail or carousel card picture) and their bytes in ordered parts (``ads_studio_media_chunks``, ~8 MB each),
so a video is never one huge value. Both cascade with the draft and the workspace. Single-picture ads keep using
``ads_studio_drafts.image`` and ``ads_studio_ad_images``; the format and carousel cards live in the draft's ``copy`` JSON,
so no existing column changes. Additive only; downgrade drops both tables (uploaded videos and card pictures are lost).

Revision ID: d4f6b8c0e2a5
Revises: d4f6a8c0e2b5
Create Date: 2026-12-31 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d4f6b8c0e2a5"
down_revision: Union[str, None] = "d4f6a8c0e2b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ads_studio_media",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("draft_id", sa.String(length=64), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("slot", sa.String(length=40), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("received_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="uploading", nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("position BETWEEN 1 AND 4", name=op.f("ck_ads_studio_media_position_values")),
        sa.CheckConstraint("kind IN ('image', 'video')", name=op.f("ck_ads_studio_media_kind_values")),
        sa.CheckConstraint("status IN ('uploading', 'ready')", name=op.f("ck_ads_studio_media_status_values")),
        sa.ForeignKeyConstraint(["draft_id"], ["ads_studio_drafts.id"], name=op.f("fk_ads_studio_media_draft_id_ads_studio_drafts"),
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_ads_studio_media_workspace_id_workspaces"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_studio_media")),
        sa.UniqueConstraint("draft_id", "position", "slot", name=op.f("uq_ads_studio_media_draft_id_position_slot")),
    )
    op.create_index(op.f("ix_ads_studio_media_draft_id"), "ads_studio_media", ["draft_id"], unique=False)
    op.create_index(op.f("ix_ads_studio_media_workspace_id"), "ads_studio_media", ["workspace_id"], unique=False)
    op.create_table(
        "ads_studio_media_chunks",
        sa.Column("media_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["media_id"], ["ads_studio_media.id"], name=op.f("fk_ads_studio_media_chunks_media_id_ads_studio_media"),
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_ads_studio_media_chunks_workspace_id_workspaces"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("media_id", "seq", name=op.f("pk_ads_studio_media_chunks")),
    )
    op.create_index(op.f("ix_ads_studio_media_chunks_workspace_id"), "ads_studio_media_chunks", ["workspace_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_ads_studio_media_chunks_workspace_id"), table_name="ads_studio_media_chunks")
    op.drop_table("ads_studio_media_chunks")
    op.drop_index(op.f("ix_ads_studio_media_workspace_id"), table_name="ads_studio_media")
    op.drop_index(op.f("ix_ads_studio_media_draft_id"), table_name="ads_studio_media")
    op.drop_table("ads_studio_media")
