"""post calendar (repeating posts, first-comment website link, Facebook video uploads)

Four tables: ``post_series`` (a repeating Facebook or Instagram post), ``post_series_items`` (its dates, pending in
NADIA until they come inside Meta's scheduling window), ``post_first_comments`` (the website link NADIA adds as the
first comment once a post is live) and ``facebook_video_assets`` (videos uploaded for Facebook Page video posts).
Two nullable columns on ``facebook_posts``: ``media_kind`` and ``media`` (what NADIA sent). Additive only; downgrade
drops them (repeating series, first-comment records and uploaded videos are lost; posts on Meta stay).

Revision ID: d4f6a8c0e2b5
Revises: c3e5a7b9d1f4
Create Date: 2026-12-31 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d4f6a8c0e2b5"
down_revision: Union[str, None] = "c3e5a7b9d1f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _timestamps() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)]


def _workspace(table: str) -> list:
    return [sa.Column("workspace_id", sa.String(length=64), nullable=False)]


def _workspace_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f(f"fk_{table}_workspace_id_workspaces"), ondelete="CASCADE")


def _member_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["created_by_member_id"], ["team_members.id"], name=op.f(f"fk_{table}_created_by_member_id_team_members"),
                                   ondelete="SET NULL")


def upgrade() -> None:
    op.add_column("facebook_posts", sa.Column("media_kind", sa.String(length=16), nullable=True))
    op.add_column("facebook_posts", sa.Column("media", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False))

    op.create_table(
        "post_series",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("content", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("rule", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("first_comment", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("created_by_member_id", sa.String(length=80), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        *_workspace("post_series"),
        *_timestamps(),
        sa.CheckConstraint("platform IN ('facebook', 'instagram')", name=op.f("ck_post_series_platform_values")),
        sa.CheckConstraint("status IN ('active', 'cancelled', 'finished')", name=op.f("ck_post_series_status_values")),
        _member_fk("post_series"),
        _workspace_fk("post_series"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_series")),
    )
    op.create_index("ix_post_series_workspace_created", "post_series", ["workspace_id", "created_at"], unique=False)
    op.create_index(op.f("ix_post_series_workspace_id"), "post_series", ["workspace_id"], unique=False)

    op.create_table(
        "post_series_items",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("series_id", sa.String(length=64), nullable=False),
        sa.Column("occurrence", sa.Integer(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("facebook_post_id", sa.String(length=64), nullable=True),
        sa.Column("instagram_publication_id", sa.String(length=64), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        *_workspace("post_series_items"),
        *_timestamps(),
        sa.CheckConstraint("status IN ('pending', 'scheduled', 'published', 'failed', 'cancelled')", name=op.f("ck_post_series_items_status_values")),
        sa.ForeignKeyConstraint(["series_id"], ["post_series.id"], name=op.f("fk_post_series_items_series_id_post_series"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["facebook_post_id"], ["facebook_posts.id"], name=op.f("fk_post_series_items_facebook_post_id_facebook_posts"),
                                ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["instagram_publication_id"], ["instagram_publications.id"],
                                name=op.f("fk_post_series_items_instagram_publication_id_instagram_publications"), ondelete="SET NULL"),
        _workspace_fk("post_series_items"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_series_items")),
        sa.UniqueConstraint("series_id", "scheduled_at", name=op.f("uq_post_series_items_series_id_scheduled_at")),
    )
    op.create_index("ix_post_series_items_due", "post_series_items", ["status", "scheduled_at"], unique=False)
    op.create_index(op.f("ix_post_series_items_series_id"), "post_series_items", ["series_id"], unique=False)
    op.create_index(op.f("ix_post_series_items_workspace_id"), "post_series_items", ["workspace_id"], unique=False)

    op.create_table(
        "post_first_comments",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("facebook_post_id", sa.String(length=64), nullable=True),
        sa.Column("instagram_publication_id", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("comment_id", sa.String(length=128), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by_member_id", sa.String(length=80), nullable=True),
        *_workspace("post_first_comments"),
        *_timestamps(),
        sa.CheckConstraint("platform IN ('facebook', 'instagram')", name=op.f("ck_post_first_comments_platform_values")),
        sa.CheckConstraint("status IN ('pending', 'posted', 'skipped', 'failed')", name=op.f("ck_post_first_comments_status_values")),
        sa.CheckConstraint("(facebook_post_id IS NULL) <> (instagram_publication_id IS NULL)", name=op.f("ck_post_first_comments_one_post")),
        sa.ForeignKeyConstraint(["facebook_post_id"], ["facebook_posts.id"], name=op.f("fk_post_first_comments_facebook_post_id_facebook_posts"),
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["instagram_publication_id"], ["instagram_publications.id"],
                                name=op.f("fk_post_first_comments_instagram_publication_id_instagram_publications"), ondelete="CASCADE"),
        _member_fk("post_first_comments"),
        _workspace_fk("post_first_comments"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_first_comments")),
        sa.UniqueConstraint("facebook_post_id", name=op.f("uq_post_first_comments_facebook_post_id")),
        sa.UniqueConstraint("instagram_publication_id", name=op.f("uq_post_first_comments_instagram_publication_id")),
    )
    op.create_index("ix_post_first_comments_due", "post_first_comments", ["status", "due_at"], unique=False)
    op.create_index(op.f("ix_post_first_comments_workspace_id"), "post_first_comments", ["workspace_id"], unique=False)

    op.create_table(
        "facebook_video_assets",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=True),
        sa.Column("created_by_member_id", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        *_workspace("facebook_video_assets"),
        _member_fk("facebook_video_assets"),
        _workspace_fk("facebook_video_assets"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facebook_video_assets")),
    )
    op.create_index(op.f("ix_facebook_video_assets_workspace_id"), "facebook_video_assets", ["workspace_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_facebook_video_assets_workspace_id"), table_name="facebook_video_assets")
    op.drop_table("facebook_video_assets")
    op.drop_index(op.f("ix_post_first_comments_workspace_id"), table_name="post_first_comments")
    op.drop_index("ix_post_first_comments_due", table_name="post_first_comments")
    op.drop_table("post_first_comments")
    op.drop_index(op.f("ix_post_series_items_workspace_id"), table_name="post_series_items")
    op.drop_index(op.f("ix_post_series_items_series_id"), table_name="post_series_items")
    op.drop_index("ix_post_series_items_due", table_name="post_series_items")
    op.drop_table("post_series_items")
    op.drop_index(op.f("ix_post_series_workspace_id"), table_name="post_series")
    op.drop_index("ix_post_series_workspace_created", table_name="post_series")
    op.drop_table("post_series")
    op.drop_column("facebook_posts", "media")
    op.drop_column("facebook_posts", "media_kind")
