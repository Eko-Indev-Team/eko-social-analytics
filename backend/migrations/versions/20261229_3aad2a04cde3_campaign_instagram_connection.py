"""campaigns.instagram_connection_id (live campaigns use the connected Instagram account)

``campaigns.account_id`` points at ``instagram_accounts``, which holds demo (sample) accounts only, so a live workspace
could not plan an Instagram or Facebook + Instagram campaign. A nullable FK to ``instagram_connections`` (SET NULL, so
deleting a connection never blocks) carries a live workspace's account; a check keeps at most one of the two set.
Additive only: existing rows keep ``instagram_connection_id`` NULL. Downgrade drops the column (live campaigns then
show no Instagram account).

Revision ID: 3aad2a04cde3
Revises: b2d4f6a8c0e3
Create Date: 2026-12-29 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "3aad2a04cde3"
down_revision: Union[str, None] = "b2d4f6a8c0e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("instagram_connection_id", sa.String(length=64), nullable=True))
    op.create_foreign_key(op.f("fk_campaigns_instagram_connection_id_instagram_connections"), "campaigns", "instagram_connections",
                          ["instagram_connection_id"], ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_campaigns_instagram_connection_id"), "campaigns", ["instagram_connection_id"], unique=False)
    op.create_check_constraint(op.f("ck_campaigns_one_instagram_account"), "campaigns",
                               "account_id IS NULL OR instagram_connection_id IS NULL")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_campaigns_one_instagram_account"), "campaigns", type_="check")
    op.drop_index(op.f("ix_campaigns_instagram_connection_id"), table_name="campaigns")
    op.drop_constraint(op.f("fk_campaigns_instagram_connection_id_instagram_connections"), "campaigns", type_="foreignkey")
    op.drop_column("campaigns", "instagram_connection_id")
