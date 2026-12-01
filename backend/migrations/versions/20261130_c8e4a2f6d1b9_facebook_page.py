"""facebook page: connected Pages (encrypted page token), posts, comments and daily Page insights

Revision ID: c8e4a2f6d1b9
Revises: b3f1c9d2e4a7
Create Date: 2026-11-30 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c8e4a2f6d1b9"
down_revision: Union[str, None] = "b3f1c9d2e4a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def _workspace(table: str) -> tuple[sa.Column, sa.ForeignKeyConstraint]:
    return (sa.Column("workspace_id", sa.String(length=64), nullable=False),
            sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f(f"fk_{table}_workspace_id_workspaces"), ondelete="CASCADE"))


def upgrade() -> None:
    ws_col, ws_fk = _workspace("facebook_pages")
    op.create_table(
        "facebook_pages",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("page_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("picture_url", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=200), nullable=True),
        sa.Column("followers_count", sa.Integer(), nullable=True),
        sa.Column("fan_count", sa.Integer(), nullable=True),
        sa.Column("token_ciphertext", sa.Text(), nullable=True),
        sa.Column("token_key_version", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("granted_scopes", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("connected_by_member_id", sa.String(length=80), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posts_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("insights_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        ws_col,
        *_timestamps(),
        sa.CheckConstraint("status IN ('connected', 'action_required', 'expired', 'disconnected')",
                           name=op.f("ck_facebook_pages_status_values")),
        sa.ForeignKeyConstraint(["connected_by_member_id"], ["team_members.id"],
                                name=op.f("fk_facebook_pages_connected_by_member_id_team_members"), ondelete="SET NULL"),
        ws_fk,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facebook_pages")),
        sa.UniqueConstraint("workspace_id", "page_id", name=op.f("uq_facebook_pages_workspace_id_page_id")),
    )
    op.create_index("ix_facebook_pages_status_synced", "facebook_pages", ["status", "posts_synced_at"], unique=False)
    op.create_index(op.f("ix_facebook_pages_workspace_id"), "facebook_pages", ["workspace_id"], unique=False)

    ws_col, ws_fk = _workspace("facebook_posts")
    op.create_table(
        "facebook_posts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("page_id", sa.String(length=64), nullable=False),
        sa.Column("fb_post_id", sa.String(length=128), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("link_url", sa.Text(), nullable=True),
        sa.Column("permalink", sa.Text(), nullable=True),
        sa.Column("created_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("type", sa.String(length=64), nullable=True),
        sa.Column("media_url", sa.Text(), nullable=True),
        sa.Column("likes", sa.Integer(), nullable=True),
        sa.Column("comments", sa.Integer(), nullable=True),
        sa.Column("shares", sa.Integer(), nullable=True),
        sa.Column("reach", sa.BigInteger(), nullable=True),
        sa.Column("impressions", sa.BigInteger(), nullable=True),
        sa.Column("engaged_users", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("scheduled_publish_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_member_id", sa.String(length=80), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        ws_col,
        *_timestamps(),
        sa.CheckConstraint("status IN ('published', 'scheduled', 'deleted')", name=op.f("ck_facebook_posts_status_values")),
        sa.ForeignKeyConstraint(["page_id"], ["facebook_pages.id"], name=op.f("fk_facebook_posts_page_id_facebook_pages"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_member_id"], ["team_members.id"],
                                name=op.f("fk_facebook_posts_created_by_member_id_team_members"), ondelete="SET NULL"),
        ws_fk,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facebook_posts")),
        sa.UniqueConstraint("page_id", "fb_post_id", name=op.f("uq_facebook_posts_page_id_fb_post_id")),
    )
    op.create_index("ix_facebook_posts_page_created", "facebook_posts", ["page_id", "created_time"], unique=False)
    op.create_index(op.f("ix_facebook_posts_workspace_id"), "facebook_posts", ["workspace_id"], unique=False)

    ws_col, ws_fk = _workspace("facebook_comments")
    op.create_table(
        "facebook_comments",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("page_id", sa.String(length=64), nullable=False),
        sa.Column("post_id", sa.String(length=64), nullable=False),
        sa.Column("fb_comment_id", sa.String(length=128), nullable=False),
        sa.Column("parent_id", sa.String(length=128), nullable=True),
        sa.Column("author_name", sa.String(length=200), nullable=True),
        sa.Column("from_page", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("created_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("like_count", sa.Integer(), nullable=True),
        sa.Column("is_hidden", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("replied_by_page", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("our_reply_id", sa.String(length=128), nullable=True),
        ws_col,
        *_timestamps(),
        sa.ForeignKeyConstraint(["page_id"], ["facebook_pages.id"], name=op.f("fk_facebook_comments_page_id_facebook_pages"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["post_id"], ["facebook_posts.id"], name=op.f("fk_facebook_comments_post_id_facebook_posts"), ondelete="CASCADE"),
        ws_fk,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facebook_comments")),
        sa.UniqueConstraint("page_id", "fb_comment_id", name=op.f("uq_facebook_comments_page_id_fb_comment_id")),
    )
    op.create_index("ix_facebook_comments_page_created", "facebook_comments", ["page_id", "created_time"], unique=False)
    op.create_index(op.f("ix_facebook_comments_post_id"), "facebook_comments", ["post_id"], unique=False)
    op.create_index(op.f("ix_facebook_comments_workspace_id"), "facebook_comments", ["workspace_id"], unique=False)

    ws_col, ws_fk = _workspace("facebook_page_daily")
    op.create_table(
        "facebook_page_daily",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("page_id", sa.String(length=64), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("followers", sa.BigInteger(), nullable=True),
        sa.Column("new_followers", sa.BigInteger(), nullable=True),
        sa.Column("unfollows", sa.BigInteger(), nullable=True),
        sa.Column("reach", sa.BigInteger(), nullable=True),
        sa.Column("impressions", sa.BigInteger(), nullable=True),
        sa.Column("engagements", sa.BigInteger(), nullable=True),
        sa.Column("page_views", sa.BigInteger(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        ws_col,
        sa.ForeignKeyConstraint(["page_id"], ["facebook_pages.id"], name=op.f("fk_facebook_page_daily_page_id_facebook_pages"), ondelete="CASCADE"),
        ws_fk,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facebook_page_daily")),
        sa.UniqueConstraint("page_id", "date", name=op.f("uq_facebook_page_daily_page_id_date")),
    )
    op.create_index(op.f("ix_facebook_page_daily_workspace_id"), "facebook_page_daily", ["workspace_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_facebook_page_daily_workspace_id"), table_name="facebook_page_daily")
    op.drop_table("facebook_page_daily")
    op.drop_index(op.f("ix_facebook_comments_workspace_id"), table_name="facebook_comments")
    op.drop_index(op.f("ix_facebook_comments_post_id"), table_name="facebook_comments")
    op.drop_index("ix_facebook_comments_page_created", table_name="facebook_comments")
    op.drop_table("facebook_comments")
    op.drop_index(op.f("ix_facebook_posts_workspace_id"), table_name="facebook_posts")
    op.drop_index("ix_facebook_posts_page_created", table_name="facebook_posts")
    op.drop_table("facebook_posts")
    op.drop_index(op.f("ix_facebook_pages_workspace_id"), table_name="facebook_pages")
    op.drop_index("ix_facebook_pages_status_synced", table_name="facebook_pages")
    op.drop_table("facebook_pages")
