"""ads_lead_meta_ad (ADS-LEADS-CAP)

Additive: ``ads_leads.meta_ad_id`` (nullable), the ad Meta's own lead object names. It is the evidence for "verified
ad-attributed" lead counts; nothing is inferred into it. Existing rows stay NULL until a sync reads the lead again.
Downgrade drops the column (the next sync after an upgrade fills it again).

Revision ID: d7f9b3e5a2c8
Revises: c6e8a2d4f9b1
Create Date: 2026-12-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd7f9b3e5a2c8'
down_revision: Union[str, None] = 'c6e8a2d4f9b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ads_leads", sa.Column("meta_ad_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("ads_leads", "meta_ad_id")
