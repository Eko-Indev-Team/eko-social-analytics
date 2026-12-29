"""ads_studio_ad_images (several ads, one budget)

One table: the pictures of a multi-ad Ad Studio draft's extra ads (ads 2–4, all in the draft's one ad set and under its
one budget). Ad 1's picture stays on ``ads_studio_drafts.image``. The extra ads' copy lives in the draft's ``copy``
JSON (``extra_ads``), so no existing column changes. Additive only; downgrade drops the table (the extra ads' pictures
are lost; drafts and their Meta ids stay).

Revision ID: c3e5a7b9d1f4
Revises: 3aad2a04cde3
Create Date: 2026-12-29 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3e5a7b9d1f4"
down_revision: Union[str, None] = "3aad2a04cde3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ads_studio_ad_images",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("draft_id", sa.String(length=64), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("image", sa.LargeBinary(), nullable=False),
        sa.Column("image_content_type", sa.String(length=32), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("position BETWEEN 2 AND 4", name=op.f("ck_ads_studio_ad_images_position_values")),
        sa.ForeignKeyConstraint(["draft_id"], ["ads_studio_drafts.id"], name=op.f("fk_ads_studio_ad_images_draft_id_ads_studio_drafts"),
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_ads_studio_ad_images_workspace_id_workspaces"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_studio_ad_images")),
        sa.UniqueConstraint("draft_id", "position", name=op.f("uq_ads_studio_ad_images_draft_id_position")),
    )
    op.create_index(op.f("ix_ads_studio_ad_images_draft_id"), "ads_studio_ad_images", ["draft_id"], unique=False)
    op.create_index(op.f("ix_ads_studio_ad_images_workspace_id"), "ads_studio_ad_images", ["workspace_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_ads_studio_ad_images_workspace_id"), table_name="ads_studio_ad_images")
    op.drop_index(op.f("ix_ads_studio_ad_images_draft_id"), table_name="ads_studio_ad_images")
    op.drop_table("ads_studio_ad_images")
