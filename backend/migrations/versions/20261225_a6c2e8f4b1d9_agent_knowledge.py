"""agent_knowledge: every agent's own knowledge base (rules, templates, FAQ, playbooks, thresholds, examples)

Revision ID: a6c2e8f4b1d9
Revises: f3b9d1e5a7c4
Create Date: 2026-12-25 18:00:00

Phase 2 of docs/AGENTS_PLAN.md §2b. Additive only: one new workspace-scoped table. Rows are versions of one entry
of ONE agent (``owner_agent_key``); at most one active version per (workspace, owner, key) (partial unique index).
Nothing is written here by the migration: the code defaults are added lazily, per workspace, the first time an
agent runs or its knowledge is listed (source = seed, version 1).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a6c2e8f4b1d9"
down_revision: Union[str, None] = "f3b9d1e5a7c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
T = "agent_knowledge"


def _member_fk(column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["team_members.id"], name=op.f(f"fk_{T}_{column}_team_members"), ondelete="SET NULL")


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("owner_agent_key", sa.String(length=48), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("body", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("action_id", sa.String(length=64), nullable=True),
        sa.Column("created_by", sa.String(length=80), nullable=True),
        sa.Column("approved_by", sa.String(length=80), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f(f"fk_{T}_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["action_id"], ["agent_actions.id"], name=op.f(f"fk_{T}_action_id_agent_actions"), ondelete="SET NULL"),
        _member_fk("created_by"),
        _member_fk("approved_by"),
        sa.CheckConstraint("kind IN ('rule', 'template', 'faq', 'playbook', 'threshold', 'example')", name=op.f(f"ck_{T}_kind_values")),
        sa.CheckConstraint("status IN ('draft', 'active', 'retired')", name=op.f(f"ck_{T}_status_values")),
        sa.CheckConstraint("source IN ('seed', 'manual', 'learned')", name=op.f(f"ck_{T}_source_values")),
        sa.CheckConstraint("version >= 1", name=op.f(f"ck_{T}_version_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{T}")),
        sa.UniqueConstraint("workspace_id", "owner_agent_key", "key", "version", name=op.f(f"uq_{T}_workspace_id_owner_agent_key_key_version")),
    )
    op.create_index(op.f(f"ix_{T}_workspace_id"), T, ["workspace_id"], unique=False)
    op.create_index("ix_agent_knowledge_workspace_owner_status", T, ["workspace_id", "owner_agent_key", "status"], unique=False)
    op.create_index("uq_agent_knowledge_one_active", T, ["workspace_id", "owner_agent_key", "key"], unique=True,
                    postgresql_where=sa.text("status = 'active'"))


def downgrade() -> None:
    op.drop_index("uq_agent_knowledge_one_active", table_name=T)
    op.drop_index("ix_agent_knowledge_workspace_owner_status", table_name=T)
    op.drop_index(op.f(f"ix_{T}_workspace_id"), table_name=T)
    op.drop_table(T)
