"""privacy_retention (P0-5, P0-6)

Additive only: two new, empty tables and five nullable receipt columns. No data is rewritten, nothing is enabled, and no
purge runs. Receipts written before this revision keep NULL in the new columns and read as before (completed_at set →
completed, else pending).

Downgrade never discards privacy evidence and has no override flag:

* it refuses while any legal hold is active (the older code cannot honour a hold) — release or export first, see
  docs/PRIVACY.md §10; a refused downgrade changes nothing;
* if there is nothing to keep (no policy, no hold, no receipt with a Unit 8 value) it simply drops what upgrade added;
* otherwise policies and hold history are kept in ``_held_data_retention_policies`` / ``_held_legal_holds`` and the
  receipts' Unit 8 columns in ``_held_receipt_extensions``, all with their foreign keys kept; re-upgrading restores all
  three. Because the keys stay, a further downgrade that would drop workspaces, team members or receipts (e.g. to base)
  is refused by PostgreSQL and the whole downgrade transaction rolls back, so held evidence is never orphaned.

While downgraded nothing applies a policy (the older code has no purge; deletion callbacks keep their older, narrower
behaviour). Revoked credentials and deleted rows are never restored by either direction.

Revision ID: d7a4f2c9e1b3
Revises: c6e301ae482d
Create Date: 2026-12-16 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd7a4f2c9e1b3'
down_revision: Union[str, None] = 'c6e301ae482d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RECEIPTS = "instagram_data_deletion_requests"


HELD = {"data_retention_policies": "_held_data_retention_policies", "legal_holds": "_held_legal_holds"}
HELD_RECEIPTS = "_held_receipt_extensions"
EXTENSION = ("state", "outcome", "workspace_outcomes", "request_digest", "updated_at")
RECEIPT_HAS_EXTENSION = "state IS NOT NULL OR outcome IS NOT NULL OR workspace_outcomes IS NOT NULL OR request_digest IS NOT NULL"


def _add_receipt_columns() -> None:
    op.add_column(RECEIPTS, sa.Column('state', sa.String(length=24), nullable=True))
    op.add_column(RECEIPTS, sa.Column('outcome', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column(RECEIPTS, sa.Column('workspace_outcomes', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column(RECEIPTS, sa.Column('request_digest', sa.String(length=64), nullable=True))
    op.add_column(RECEIPTS, sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint(op.f('uq_instagram_data_deletion_requests_request_digest'), RECEIPTS, ['request_digest'])


def _restore_held() -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(HELD["data_retention_policies"]):
        return False
    for table, held in HELD.items():
        op.rename_table(held, table)  # indexes, constraints and foreign keys kept their names while held
    _add_receipt_columns()
    bind = op.get_bind()
    bind.execute(sa.text(f"UPDATE {RECEIPTS} r SET state = h.state, outcome = h.outcome, workspace_outcomes = h.workspace_outcomes, "
                         f"request_digest = h.request_digest, updated_at = h.updated_at FROM {HELD_RECEIPTS} h "
                         "WHERE h.confirmation_code = r.confirmation_code"))
    op.drop_table(HELD_RECEIPTS)
    return True


def upgrade() -> None:
    if _restore_held():
        return
    op.create_table('data_retention_policies',
    sa.Column('id', sa.String(length=40), nullable=False),
    sa.Column('data_class', sa.String(length=40), nullable=False),
    sa.Column('action', sa.String(length=16), server_default='retain', nullable=False),
    sa.Column('retain_days', sa.Integer(), nullable=True),
    sa.Column('approval_reference', sa.String(length=200), nullable=True),
    sa.Column('approved_by_member_id', sa.String(length=80), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("action <> 'retain' OR retain_days IS NULL", name=op.f('ck_data_retention_policies_retain_has_no_period')),
    sa.CheckConstraint("action IN ('retain', 'delete', 'anonymise')", name=op.f('ck_data_retention_policies_action_values')),
    sa.CheckConstraint('retain_days IS NULL OR (retain_days >= 1 AND retain_days <= 36500)', name=op.f('ck_data_retention_policies_retain_days_range')),
    sa.ForeignKeyConstraint(['approved_by_member_id'], ['team_members.id'], name=op.f('fk_data_retention_policies_approved_by_member_id_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_data_retention_policies_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_data_retention_policies')),
    sa.UniqueConstraint('workspace_id', 'data_class', name='uq_data_retention_policies_workspace_class')
    )
    op.create_index(op.f('ix_data_retention_policies_workspace_id'), 'data_retention_policies', ['workspace_id'], unique=False)
    op.create_table('legal_holds',
    sa.Column('id', sa.String(length=40), nullable=False),
    sa.Column('data_class', sa.String(length=40), nullable=True),
    sa.Column('reason', sa.String(length=24), nullable=False),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('placed_by_member_id', sa.String(length=80), nullable=True),
    sa.Column('placed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('released_by_member_id', sa.String(length=80), nullable=True),
    sa.Column('release_note', sa.String(length=500), nullable=True),
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("reason IN ('litigation', 'regulatory', 'investigation', 'customer_dispute', 'other')", name=op.f('ck_legal_holds_reason_values')),
    sa.ForeignKeyConstraint(['placed_by_member_id'], ['team_members.id'], name=op.f('fk_legal_holds_placed_by_member_id_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['released_by_member_id'], ['team_members.id'], name=op.f('fk_legal_holds_released_by_member_id_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_legal_holds_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_legal_holds'))
    )
    op.create_index('ix_legal_holds_active', 'legal_holds', ['workspace_id', 'data_class'], unique=False, postgresql_where=sa.text('released_at IS NULL'))
    op.create_index(op.f('ix_legal_holds_workspace_id'), 'legal_holds', ['workspace_id'], unique=False)
    _add_receipt_columns()


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE data_retention_policies, legal_holds, instagram_data_deletion_requests IN ACCESS EXCLUSIVE MODE"))
    active = bind.scalar(sa.text("SELECT count(*) FROM legal_holds WHERE released_at IS NULL"))
    if active:
        raise RuntimeError(f"Refusing to downgrade below d7a4f2c9e1b3: {active} legal hold(s) are active and the older code cannot "
                           "honour them. Follow docs/PRIVACY.md §10 first.")
    keep = bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM data_retention_policies) OR EXISTS (SELECT 1 FROM legal_holds) "
                               f"OR EXISTS (SELECT 1 FROM {RECEIPTS} WHERE {RECEIPT_HAS_EXTENSION})"))
    if keep:
        bind.execute(sa.text(f"CREATE TABLE {HELD_RECEIPTS} AS SELECT confirmation_code, {', '.join(EXTENSION)} FROM {RECEIPTS} "
                             f"WHERE {RECEIPT_HAS_EXTENSION}"))
        op.create_primary_key(f"pk{HELD_RECEIPTS}", HELD_RECEIPTS, ["confirmation_code"])
        op.create_foreign_key(f"fk{HELD_RECEIPTS}_confirmation_code", HELD_RECEIPTS, RECEIPTS, ["confirmation_code"],
                              ["confirmation_code"], ondelete="CASCADE")
    op.drop_constraint(op.f('uq_instagram_data_deletion_requests_request_digest'), RECEIPTS, type_='unique')
    for column in reversed(EXTENSION):
        op.drop_column(RECEIPTS, column)
    if keep:
        for table, held in HELD.items():
            op.rename_table(table, held)
        return
    op.drop_index(op.f('ix_legal_holds_workspace_id'), table_name='legal_holds')
    op.drop_index('ix_legal_holds_active', table_name='legal_holds', postgresql_where=sa.text('released_at IS NULL'))
    op.drop_table('legal_holds')
    op.drop_index(op.f('ix_data_retention_policies_workspace_id'), table_name='data_retention_policies')
    op.drop_table('data_retention_policies')
