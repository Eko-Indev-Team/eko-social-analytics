"""Audit trail provenance: client IP, user agent and request id on activity events (P0-7).

Additive only. All three columns are nullable: rows written before this revision, demo rows and background work
(workers, webhook processing, scheduled agents) have no request, so they stay NULL.
"""

import sqlalchemy as sa
from alembic import op

revision = "e7a1c3b5d9f2"
down_revision = "c4f8a2d6e0b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("activity_events", sa.Column("ip_address", sa.String(64)))
    op.add_column("activity_events", sa.Column("user_agent", sa.String(300)))
    op.add_column("activity_events", sa.Column("request_id", sa.String(64)))
    op.create_index("ix_activity_events_request_id", "activity_events", ["request_id"])


def downgrade() -> None:
    op.drop_index("ix_activity_events_request_id", table_name="activity_events")
    op.drop_column("activity_events", "request_id")
    op.drop_column("activity_events", "user_agent")
    op.drop_column("activity_events", "ip_address")
