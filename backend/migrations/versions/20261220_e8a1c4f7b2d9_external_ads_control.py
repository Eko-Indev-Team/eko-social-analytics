"""external_ads_control (Wave 0 B3)

Additive: ``workspaces.external_ads_control`` — whether NADIA may change advertising objects that were created outside
NADIA (in Meta Ads Manager): ``off`` (default, existing rows included), ``pause_only`` or ``full``. Only the Owner changes
it (audited); every provider write re-checks it at send time. Downgrade drops the column, which is the same as ``off``.

Revision ID: e8a1c4f7b2d9
Revises: d7f9b3e5a2c8
Create Date: 2026-12-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e8a1c4f7b2d9'
down_revision: Union[str, None] = 'd7f9b3e5a2c8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("external_ads_control", sa.String(16), nullable=False, server_default="off"))
    op.create_check_constraint("external_ads_control", "workspaces",
                               "external_ads_control IN ('off', 'pause_only', 'full')")


def downgrade() -> None:
    op.drop_constraint("external_ads_control", "workspaces", type_="check")
    op.drop_column("workspaces", "external_ads_control")
