"""Select multiple Facebook Pages within a workspace (P1-24, D-3).

Revision ID: a6c1e9f3b2d4
Revises: e7b9d1f3a5c8
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6c1e9f3b2d4"
down_revision: Union[str, None] = "e7b9d1f3a5c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.execute(sa.text("""
        SELECT ig_user_id FROM instagram_connections
        WHERE status != 'disconnected' GROUP BY ig_user_id HAVING count(*) > 1 LIMIT 1
    """)).first()
    if duplicates:
        raise RuntimeError("Cannot apply D-3: an Instagram account is active in more than one workspace; resolve ownership first.")
    duplicates = bind.execute(sa.text("""
        SELECT page_id FROM facebook_pages
        WHERE status != 'disconnected' GROUP BY page_id HAVING count(*) > 1 LIMIT 1
    """)).first()
    if duplicates:
        raise RuntimeError("Cannot apply D-3: a Facebook Page is active in more than one workspace; resolve ownership first.")
    op.create_index("uq_instagram_connections_active_ig_user_id", "instagram_connections", ["ig_user_id"], unique=True,
                    postgresql_where=sa.text("status != 'disconnected'"), sqlite_where=sa.text("status != 'disconnected'"))
    op.drop_constraint(op.f("ck_facebook_business_assets_asset_type_values"), "facebook_business_assets", type_="check")
    op.create_check_constraint(op.f("ck_facebook_business_assets_asset_type_values"), "facebook_business_assets",
                               "asset_type IN ('ad_account', 'page')")
    op.execute("""
        INSERT INTO facebook_business_assets (workspace_id, asset_type, asset_id, environment)
        SELECT workspace_id, 'page', page_id, 'unlabelled'
        FROM facebook_business_connections WHERE page_id IS NOT NULL
        ON CONFLICT (workspace_id, asset_type, asset_id) DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM facebook_business_assets WHERE asset_type = 'page'")
    op.drop_constraint(op.f("ck_facebook_business_assets_asset_type_values"), "facebook_business_assets", type_="check")
    op.create_check_constraint(op.f("ck_facebook_business_assets_asset_type_values"), "facebook_business_assets",
                               "asset_type IN ('ad_account')")
    op.drop_index("uq_instagram_connections_active_ig_user_id", table_name="instagram_connections")
