"""ads_lead_workflow (P1-17; Unit 9)

Additive only: eight columns on ``ads_leads`` for the follow-up workflow (status, notes, assigned member, status time,
edit version) and Meta attribution (campaign id, ad set id, attribution source), an index on (workspace, status) and on
the assigned member, and a foreign key to ``team_members`` (SET NULL when a member row is deleted). Existing leads get
status ``new``, version 0 and no notes or assignee: no workflow history is invented.

Backfill (bounded, no Meta call): a lead whose stored ad belongs to a stored campaign gets that campaign's Meta id
(``campaign_attribution = 'ad'``), joined on workspace AND Meta ad id — never across workspaces, never by name. Ad sets
are not stored before P1-15, so ``meta_adset_id`` stays NULL for existing leads. The statement is the same as
``app.services.ads.attribution.BACKFILL_SQL`` and changes nothing when run again.

Downgrade never discards what staff entered: it locks ``ads_leads`` and, when any lead has a non-default workflow value
or an attribution that cannot be re-derived (a status other than ``new``, notes, an assignee, a status time, a version
above 0, an ad set id or a campaign Meta's lead object named), copies those leads' columns into
``_held_ads_lead_workflow`` (primary key = lead id, foreign keys kept: the lead CASCADE, the member SET NULL) before
dropping the columns. Re-upgrading restores them. While downgraded the older code does not show or edit them; a lead
deleted meanwhile takes its held row with it. Anonymising a lead while downgraded does not clear its held notes: re-run
the anonymisation after re-upgrading (docs/PRIVACY.md).

Revision ID: e8b4a1c7d2f6
Revises: d7a4f2c9e1b3
Create Date: 2026-12-16 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e8b4a1c7d2f6'
down_revision: Union[str, None] = 'd7a4f2c9e1b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ads_leads"
HELD = "_held_ads_lead_workflow"
COLUMNS = ("status", "notes", "assignee_member_id", "status_changed_at", "workflow_version", "meta_campaign_id", "meta_adset_id",
           "campaign_attribution")
WORTH_KEEPING = ("status <> 'new' OR notes IS NOT NULL OR assignee_member_id IS NOT NULL OR status_changed_at IS NOT NULL "
                 "OR workflow_version > 0 OR meta_adset_id IS NOT NULL OR campaign_attribution = 'lead'")
BACKFILL_SQL = """
UPDATE ads_leads AS l
   SET meta_campaign_id = a.campaign_id, campaign_attribution = 'ad'
  FROM ads_meta_ads AS a
 WHERE l.meta_campaign_id IS NULL
   AND l.ad_id IS NOT NULL
   AND a.workspace_id = l.workspace_id
   AND a.ad_id = l.ad_id
   AND a.campaign_id ~ '^[0-9]{1,64}$'
   AND a.campaign_id !~ '^0+$'
"""


def upgrade() -> None:
    op.add_column(TABLE, sa.Column('status', sa.String(length=16), server_default='new', nullable=False))
    op.add_column(TABLE, sa.Column('notes', sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column('assignee_member_id', sa.String(length=80), nullable=True))
    op.add_column(TABLE, sa.Column('status_changed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column('workflow_version', sa.Integer(), server_default='0', nullable=False))
    op.add_column(TABLE, sa.Column('meta_campaign_id', sa.String(length=64), nullable=True))
    op.add_column(TABLE, sa.Column('meta_adset_id', sa.String(length=64), nullable=True))
    op.add_column(TABLE, sa.Column('campaign_attribution', sa.String(length=8), nullable=True))
    op.create_foreign_key(op.f('fk_ads_leads_assignee_member_id_team_members'), TABLE, 'team_members', ['assignee_member_id'], ['id'],
                          ondelete='SET NULL')
    op.create_index(op.f('ix_ads_leads_assignee_member_id'), TABLE, ['assignee_member_id'], unique=False)
    op.create_index('ix_ads_leads_workspace_status', TABLE, ['workspace_id', 'status'], unique=False)

    bind = op.get_bind()
    if sa.inspect(bind).has_table(HELD):
        bind.execute(sa.text(f"UPDATE {TABLE} l SET " + ", ".join(f"{c} = h.{c}" for c in COLUMNS) +
                             f" FROM {HELD} h WHERE h.lead_id = l.id"))
        op.drop_table(HELD)
    bind.execute(sa.text(BACKFILL_SQL))

    op.create_check_constraint(op.f('ck_ads_leads_status_values'), TABLE,
                               "status IN ('new', 'contacted', 'qualified', 'converted', 'lost')")
    op.create_check_constraint(op.f('ck_ads_leads_campaign_attribution_values'), TABLE,
                               "campaign_attribution IS NULL OR campaign_attribution IN ('lead', 'ad')")
    op.create_check_constraint(op.f('ck_ads_leads_campaign_attribution_present'), TABLE,
                               "(meta_campaign_id IS NULL) = (campaign_attribution IS NULL)")
    op.create_check_constraint(op.f('ck_ads_leads_workflow_version_range'), TABLE, "workflow_version >= 0")


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE"))
    if bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {TABLE} WHERE {WORTH_KEEPING})")):
        bind.execute(sa.text(f"CREATE TABLE {HELD} AS SELECT id AS lead_id, {', '.join(COLUMNS)} FROM {TABLE} WHERE {WORTH_KEEPING}"))
        op.create_primary_key(f"pk{HELD}", HELD, ["lead_id"])
        op.create_foreign_key(f"fk{HELD}_lead_id", HELD, TABLE, ["lead_id"], ["id"], ondelete="CASCADE")
        op.create_foreign_key(f"fk{HELD}_assignee_member_id", HELD, "team_members", ["assignee_member_id"], ["id"], ondelete="SET NULL")
    for name in ('workflow_version_range', 'campaign_attribution_present', 'campaign_attribution_values', 'status_values'):
        op.drop_constraint(op.f(f'ck_ads_leads_{name}'), TABLE, type_='check')
    op.drop_index('ix_ads_leads_workspace_status', table_name=TABLE)
    op.drop_index(op.f('ix_ads_leads_assignee_member_id'), table_name=TABLE)
    op.drop_constraint(op.f('fk_ads_leads_assignee_member_id_team_members'), TABLE, type_='foreignkey')
    for column in reversed(COLUMNS):
        op.drop_column(TABLE, column)
