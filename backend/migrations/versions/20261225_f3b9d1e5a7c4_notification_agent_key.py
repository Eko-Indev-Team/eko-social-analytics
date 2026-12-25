"""notification_agent_key: the agent that created a notification (one owner per job)

Revision ID: f3b9d1e5a7c4
Revises: b7d3f1a9c5e2
Create Date: 2026-12-25 10:00:00

Additive only: one nullable column. Agent tools (notify, create_task, lead follow-up notices) fill it; every other
notification keeps it null.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3b9d1e5a7c4"
down_revision: Union[str, None] = "b7d3f1a9c5e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("agent_key", sa.String(length=48), nullable=True))


def downgrade() -> None:
    op.drop_column("notifications", "agent_key")
