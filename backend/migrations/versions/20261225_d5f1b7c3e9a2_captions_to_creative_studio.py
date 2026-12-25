"""captions_to_creative_studio: the post caption templates move from content_scheduler to creative_studio

Revision ID: d5f1b7c3e9a2
Revises: c8e4a2f6b0d3
Create Date: 2026-12-25 20:10:00

Phase 3 of docs/AGENTS_PLAN.md §2b: Creative studio writes post captions, the Content scheduler only schedules. Data
only, no schema change. Every version (active, retired, draft) of the scheduler's ``caption.*`` entries and of
``template.repost`` is re-owned by ``creative_studio``, so manual edits and their history survive; ``template.repost``
becomes ``repost.template`` (Creative studio's ``template.*`` keys are its ad copy templates). A key that Creative studio
already has in a workspace is left where it is (no unique-constraint conflict). Open knowledge proposals of the
scheduler for these keys are expired: the scheduler no longer owns them.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "d5f1b7c3e9a2"
down_revision: Union[str, None] = "c8e4a2f6b0d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MOVED = "(k.key LIKE 'caption.%' OR k.key = 'template.repost')"
NEW_KEY = "CASE WHEN k.key = 'template.repost' THEN 'repost.template' ELSE k.key END"


def upgrade() -> None:
    op.execute(f"""
        UPDATE agent_knowledge AS k
           SET owner_agent_key = 'creative_studio', key = {NEW_KEY}, updated_at = now()
         WHERE k.owner_agent_key = 'content_scheduler' AND {MOVED}
           AND NOT EXISTS (SELECT 1 FROM agent_knowledge AS c
                            WHERE c.workspace_id = k.workspace_id AND c.owner_agent_key = 'creative_studio' AND c.key = {NEW_KEY})
    """)
    op.execute("""
        UPDATE agent_actions
           SET status = 'expired'
         WHERE agent_key = 'content_scheduler' AND kind = 'propose_kb_change' AND status IN ('proposed', 'approved', 'modified')
           AND (payload->>'key' LIKE 'caption.%' OR payload->>'key' = 'template.repost')
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE agent_knowledge AS k
           SET owner_agent_key = 'content_scheduler',
               key = CASE WHEN k.key = 'repost.template' THEN 'template.repost' ELSE k.key END, updated_at = now()
         WHERE k.owner_agent_key = 'creative_studio' AND (k.key LIKE 'caption.%' OR k.key = 'repost.template')
           AND NOT EXISTS (SELECT 1 FROM agent_knowledge AS c
                            WHERE c.workspace_id = k.workspace_id AND c.owner_agent_key = 'content_scheduler'
                              AND c.key = CASE WHEN k.key = 'repost.template' THEN 'template.repost' ELSE k.key END)
    """)
