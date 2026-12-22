"""deletion_receipt_last_checked (PRIV-1)

Adds instagram_data_deletion_requests.last_checked_at (nullable, no default): when the hourly re-application last looked at
the receipt. Runs take the least recently checked first, so more than 50 permanently unmatched receipts no longer keep
newer pending receipts from being re-checked. Additive only; existing rows start NULL (checked first, oldest request
first, which is the previous order). Downgrade drops the column.

Revision ID: b7e2d4f6a8c1
Revises: a3d5f7b9c1e2
Create Date: 2026-12-23 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7e2d4f6a8c1'
down_revision: Union[str, None] = 'a3d5f7b9c1e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("instagram_data_deletion_requests", sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("instagram_data_deletion_requests", "last_checked_at")
