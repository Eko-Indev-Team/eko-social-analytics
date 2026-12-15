"""grant_revocation

Revision ID: c6e301ae482d
Revises: b5d2f8a4c6e1
Create Date: 2026-12-15 14:34:33.821253

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c6e301ae482d'
down_revision: Union[str, None] = 'b5d2f8a4c6e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(HOLD):
        op.rename_table(HOLD, TABLE)
        for col, target, action in LINKS:
            op.create_foreign_key(None, TABLE, target, [col], ["id"], ondelete=action)
        return
    op.create_table('credential_revocations',
    sa.Column('id', sa.String(length=40), nullable=False),
    sa.Column('connection_kind', sa.String(length=24), nullable=False),
    sa.Column('connection_id', sa.String(length=64), nullable=False),
    sa.Column('connection_label', sa.String(length=200), nullable=False),
    sa.Column('contract', sa.String(length=40), nullable=False),
    sa.Column('grant_hash', sa.String(length=64), nullable=True),
    sa.Column('subject', sa.String(length=64), nullable=True),
    sa.Column('state', sa.String(length=24), nullable=False),
    sa.Column('reason', sa.String(length=64), nullable=True),
    sa.Column('requested', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('credential_generation', sa.Integer(), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('error_class', sa.String(length=40), nullable=True),
    sa.Column('error_message', sa.String(length=400), nullable=True),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('resolution', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('requested_by_member_id', sa.String(length=80), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('attempt_started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempt_finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.CheckConstraint("connection_kind IN ('facebook_page', 'facebook_business', 'instagram')", name=op.f('ck_credential_revocations_connection_kind_values')),
    sa.CheckConstraint("state IN ('pending', 'in_progress', 'unknown', 'confirmed', 'failed', 'not_sent', 'not_supported', 'skipped_shared', 'skipped_unverified', 'local_only', 'manually_resolved')", name=op.f('ck_credential_revocations_state_values')),
    sa.ForeignKeyConstraint(['requested_by_member_id'], ['team_members.id'], name=op.f('fk_credential_revocations_requested_by_member_id_team_members'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_credential_revocations_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_credential_revocations'))
    )
    op.create_index(op.f('ix_credential_revocations_grant_hash'), 'credential_revocations', ['grant_hash'], unique=False)
    op.create_index('ix_credential_revocations_workspace_created', 'credential_revocations', ['workspace_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_credential_revocations_workspace_id'), 'credential_revocations', ['workspace_id'], unique=False)
    op.create_index('uq_credential_revocations_one_open_per_grant', 'credential_revocations', ['grant_hash'], unique=True, postgresql_where=sa.text("state IN ('pending', 'in_progress', 'unknown') AND grant_hash IS NOT NULL"))



TABLE = "credential_revocations"
HOLD = "_held_credential_revocations"
LINKS = (("workspace_id", "workspaces", "CASCADE"), ("requested_by_member_id", "team_members", "SET NULL"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE credential_revocations IN ACCESS EXCLUSIVE MODE"))
    if bind.scalar(sa.text("SELECT EXISTS (SELECT FROM credential_revocations WHERE state IN ('pending','in_progress','unknown'))")):
        raise RuntimeError("Resolve open Meta grant removals before downgrading")
    if not bind.scalar(sa.text("SELECT EXISTS (SELECT FROM credential_revocations)")):
        op.drop_table(TABLE)
        return
    op.rename_table(TABLE, HOLD)
    for col, target, _ in LINKS:
        op.drop_constraint(f"fk_{TABLE}_{col}_{target}", HOLD, type_="foreignkey")
