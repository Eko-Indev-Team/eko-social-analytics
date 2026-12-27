"""merge_v1_release_and_main: one Alembic head again after merging the 22 Dec V1 release into main

Revision ID: cab2b6bc41aa
Revises: b8d2f4a6c0e1, d5f1b7c3e9a2
Create Date: 2026-12-26 22:00:00

No schema change. The V1 release stack (PRs #19-#51, head b8d2f4a6c0e1 instagram_mentions) and main (PRs #52-#67, head
d5f1b7c3e9a2 captions_to_creative_studio) branched at commit 31cee42. This revision joins the two chains.
"""

from typing import Sequence, Union

revision: str = "cab2b6bc41aa"
down_revision: Union[str, Sequence[str], None] = ("b8d2f4a6c0e1", "d5f1b7c3e9a2")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
