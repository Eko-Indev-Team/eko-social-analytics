"""Workspace Facebook Business Integration credentials."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d9c2f4e7a1b6"
down_revision = "a3e9c7b5d1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "facebook_business_connections",
        sa.Column("workspace_id", sa.String(64), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("business_id", sa.String(64), nullable=False, unique=True),
        sa.Column("token_ciphertext", sa.Text()),
        sa.Column("token_key_version", sa.Integer()),
        sa.Column("token_type", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("data_access_expires_at", sa.DateTime(timezone=True)),
        sa.Column("scopes", postgresql.JSONB(), nullable=False),
        sa.Column("granular_scopes", postgresql.JSONB(), nullable=False),
        sa.Column("pages", postgresql.JSONB(), nullable=False),
        sa.Column("ad_accounts", postgresql.JSONB(), nullable=False),
        sa.Column("forms", postgresql.JSONB(), nullable=False),
        sa.Column("page_id", sa.String(64), unique=True),
        sa.Column("ad_account_id", sa.String(64), unique=True),
    )


def downgrade() -> None:
    op.drop_table("facebook_business_connections")
