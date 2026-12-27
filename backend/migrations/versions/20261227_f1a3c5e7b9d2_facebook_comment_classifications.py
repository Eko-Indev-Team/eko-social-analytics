"""facebook_comment_classifications: AI labels may also belong to synced Facebook Page comments

Revision ID: f1a3c5e7b9d2
Revises: cab2b6bc41aa
Create Date: 2026-12-27 21:00:00

``comment_classifications.source`` gains ``facebook`` (rows of ``facebook_comments``), next to ``workspace`` and
``instagram``. Downgrade deletes the Facebook labels first, so the old check holds again.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "f1a3c5e7b9d2"
down_revision: Union[str, Sequence[str], None] = "cab2b6bc41aa"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("source_values", "comment_classifications", type_="check")
    op.create_check_constraint("source_values", "comment_classifications", "source IN ('workspace', 'instagram', 'facebook')")


def downgrade() -> None:
    op.execute("DELETE FROM comment_classifications WHERE source = 'facebook'")
    op.drop_constraint("source_values", "comment_classifications", type_="check")
    op.create_check_constraint("source_values", "comment_classifications", "source IN ('workspace', 'instagram')")
