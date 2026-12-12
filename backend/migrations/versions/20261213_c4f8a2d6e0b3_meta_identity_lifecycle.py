"""Meta credential provenance, revocation generations, webhook subscription state and per-provider deletion receipts.

Additive only: every new column is nullable or has a server default, so existing rows stay valid. Instagram connections
made before this revision keep ``auth_mode`` NULL (the server's configured flow is used until they are reconnected).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c4f8a2d6e0b3"
down_revision = "d9c2f4e7a1b6"
branch_labels = None
depends_on = None


def _webhook_columns(table: str) -> None:
    op.add_column(table, sa.Column("webhook_status", sa.String(24)))
    op.add_column(table, sa.Column("webhook_fields", postgresql.JSONB()))
    op.add_column(table, sa.Column("webhook_checked_at", sa.DateTime(timezone=True)))


def upgrade() -> None:
    op.add_column("instagram_connections", sa.Column("auth_mode", sa.String(24)))
    op.add_column("instagram_connections", sa.Column("config_id", sa.String(64)))
    op.add_column("instagram_connections", sa.Column("client_business_id", sa.String(64)))
    op.add_column("instagram_connections", sa.Column("provider_user_id", sa.String(64)))
    op.add_column("instagram_connections", sa.Column("credential_generation", sa.Integer(), server_default="0", nullable=False))
    _webhook_columns("instagram_connections")
    op.create_index("ix_instagram_connections_client_business_id", "instagram_connections", ["client_business_id"])
    op.create_index("ix_instagram_connections_provider_user_id", "instagram_connections", ["provider_user_id"])
    op.create_check_constraint(op.f("ck_instagram_connections_auth_mode_values"), "instagram_connections",
                               "auth_mode IS NULL OR auth_mode IN ('instagram_login', 'unified')")

    op.add_column("facebook_business_connections", sa.Column("provider_user_id", sa.String(64)))
    op.add_column("facebook_business_connections",
                  sa.Column("credential_generation", sa.Integer(), server_default="0", nullable=False))
    op.add_column("facebook_business_connections",
                  sa.Column("instagram_actors", postgresql.JSONB(), server_default="[]", nullable=False))
    op.add_column("facebook_business_connections", sa.Column("instagram_actor_id", sa.String(64)))
    op.create_index("ix_facebook_business_connections_provider_user_id", "facebook_business_connections", ["provider_user_id"])

    op.add_column("facebook_pages", sa.Column("provider_user_id", sa.String(64)))
    _webhook_columns("facebook_pages")
    op.create_index("ix_facebook_pages_provider_user_id", "facebook_pages", ["provider_user_id"])

    op.add_column("instagram_data_deletion_requests",
                  sa.Column("provider", sa.String(16), server_default="instagram", nullable=False))


def downgrade() -> None:
    op.drop_column("instagram_data_deletion_requests", "provider")

    op.drop_index("ix_facebook_pages_provider_user_id", table_name="facebook_pages")
    for column in ("webhook_checked_at", "webhook_fields", "webhook_status", "provider_user_id"):
        op.drop_column("facebook_pages", column)

    op.drop_index("ix_facebook_business_connections_provider_user_id", table_name="facebook_business_connections")
    for column in ("instagram_actor_id", "instagram_actors", "credential_generation", "provider_user_id"):
        op.drop_column("facebook_business_connections", column)

    op.drop_constraint(op.f("ck_instagram_connections_auth_mode_values"), "instagram_connections", type_="check")
    op.drop_index("ix_instagram_connections_provider_user_id", table_name="instagram_connections")
    op.drop_index("ix_instagram_connections_client_business_id", table_name="instagram_connections")
    for column in ("webhook_checked_at", "webhook_fields", "webhook_status", "credential_generation", "provider_user_id",
                   "client_business_id", "config_id", "auth_mode"):
        op.drop_column("instagram_connections", column)
