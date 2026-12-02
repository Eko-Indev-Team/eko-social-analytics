"""agents harness: agents, agent_runs, agent_actions, agent_feedback, agent_eval_cases, agent_eval_runs

Revision ID: e5b8c1d4a2f6
Revises: d2a7f5c3e9b1
Create Date: 2026-12-02 12:00:00

Phase 0 of docs/AGENTS_PLAN.md. Every table is workspace-scoped (CASCADE with the workspace).
* ``agent_runs``: at most one queued/running run per workspace + agent (partial unique index = the per-agent lock).
* ``agent_actions``: the approval inbox is read with (workspace_id, status, created_at); ``fingerprint`` dedupes
  the same issue across runs.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "e5b8c1d4a2f6"
down_revision: Union[str, None] = "d2a7f5c3e9b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, nullable: bool = True, default: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()") if default else None, nullable=nullable)


def _ws(table: str) -> list:
    return [
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f(f"fk_{table}_workspace_id_workspaces"), ondelete="CASCADE"),
    ]


def _member_fk(table: str, column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["team_members.id"], name=op.f(f"fk_{table}_{column}_team_members"), ondelete="SET NULL")


def upgrade() -> None:
    op.create_table(
        "agents",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("key", sa.String(length=48), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("autonomy_level", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("limits", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("schedule", sa.String(length=64), nullable=True),
        sa.Column("settings", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("paused_reason", sa.Text(), nullable=True),
        _ts("last_run_at"),
        sa.Column("updated_by", sa.String(length=80), nullable=True),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
        *_ws("agents"),
        _member_fk("agents", "updated_by"),
        sa.CheckConstraint("autonomy_level BETWEEN 0 AND 3", name=op.f("ck_agents_autonomy_range")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agents")),
        sa.UniqueConstraint("workspace_id", "key", name=op.f("uq_agents_workspace_id_key")),
    )
    op.create_index(op.f("ix_agents_workspace_id"), "agents", ["workspace_id"], unique=False)

    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("agent_key", sa.String(length=48), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("event_ref", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("requested_by", sa.String(length=80), nullable=True),
        _ts("queued_at", nullable=False, default=True),
        _ts("started_at"),
        _ts("finished_at"),
        sa.Column("counts", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("ai_input_tokens", sa.Integer(), nullable=True),
        sa.Column("ai_output_tokens", sa.Integer(), nullable=True),
        sa.Column("ai_cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("context_snapshot", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        *_ws("agent_runs"),
        _member_fk("agent_runs", "requested_by"),
        sa.CheckConstraint("trigger IN ('schedule', 'event', 'manual')", name=op.f("ck_agent_runs_trigger_values")),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'skipped_not_configured', 'cancelled')",
                           name=op.f("ck_agent_runs_status_values")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_runs")),
    )
    op.create_index(op.f("ix_agent_runs_workspace_id"), "agent_runs", ["workspace_id"], unique=False)
    op.create_index("ix_agent_runs_workspace_agent_queued", "agent_runs", ["workspace_id", "agent_key", "queued_at"], unique=False)
    op.create_index("uq_agent_runs_one_active", "agent_runs", ["workspace_id", "agent_key"], unique=True,
                    postgresql_where=sa.text("status IN ('queued', 'running')"))

    op.create_table(
        "agent_actions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("agent_key", sa.String(length=48), nullable=False),
        sa.Column("kind", sa.String(length=48), nullable=False),
        sa.Column("target_type", sa.String(length=48), nullable=True),
        sa.Column("target_id", sa.String(length=128), nullable=True),
        sa.Column("payload", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("rationale", sa.Text(), server_default="", nullable=False),
        sa.Column("evidence", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("risk", sa.String(length=8), server_default="low", nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("requires_approval", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("autonomy_level", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("fingerprint", sa.String(length=200), nullable=True),
        sa.Column("decided_by", sa.String(length=80), nullable=True),
        _ts("decided_at"),
        sa.Column("final_payload", JSONB, nullable=True),
        sa.Column("result", JSONB, nullable=True),
        sa.Column("undo", JSONB, nullable=True),
        _ts("executed_at"),
        _ts("expires_at"),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
        *_ws("agent_actions"),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], name=op.f("fk_agent_actions_run_id_agent_runs"), ondelete="SET NULL"),
        _member_fk("agent_actions", "decided_by"),
        sa.CheckConstraint("status IN ('proposed', 'approved', 'modified', 'rejected', 'executing', 'done', 'failed', 'undone', 'expired')",
                           name=op.f("ck_agent_actions_status_values")),
        sa.CheckConstraint("risk IN ('low', 'medium', 'high')", name=op.f("ck_agent_actions_risk_values")),
        sa.CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name=op.f("ck_agent_actions_confidence_range")),
        sa.CheckConstraint("autonomy_level BETWEEN 0 AND 3", name=op.f("ck_agent_actions_autonomy_range")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_actions")),
    )
    op.create_index(op.f("ix_agent_actions_workspace_id"), "agent_actions", ["workspace_id"], unique=False)
    op.create_index(op.f("ix_agent_actions_run_id"), "agent_actions", ["run_id"], unique=False)
    op.create_index("ix_agent_actions_inbox", "agent_actions", ["workspace_id", "status", "created_at"], unique=False)
    op.create_index("ix_agent_actions_agent_fingerprint", "agent_actions", ["workspace_id", "agent_key", "fingerprint"], unique=False)

    op.create_table(
        "agent_feedback",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("action_id", sa.String(length=64), nullable=False),
        sa.Column("agent_key", sa.String(length=48), nullable=False),
        sa.Column("member_id", sa.String(length=80), nullable=True),
        sa.Column("signal", sa.String(length=16), nullable=False),
        sa.Column("edit_distance", sa.Integer(), nullable=True),
        sa.Column("proposed_length", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _ts("created_at", nullable=False, default=True),
        *_ws("agent_feedback"),
        sa.ForeignKeyConstraint(["action_id"], ["agent_actions.id"], name=op.f("fk_agent_feedback_action_id_agent_actions"), ondelete="CASCADE"),
        _member_fk("agent_feedback", "member_id"),
        sa.CheckConstraint("signal IN ('accept', 'modify', 'reject', 'undo', 'copy')", name=op.f("ck_agent_feedback_signal_values")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_feedback")),
    )
    op.create_index(op.f("ix_agent_feedback_workspace_id"), "agent_feedback", ["workspace_id"], unique=False)
    op.create_index(op.f("ix_agent_feedback_action_id"), "agent_feedback", ["action_id"], unique=False)
    op.create_index("ix_agent_feedback_workspace_agent_created", "agent_feedback", ["workspace_id", "agent_key", "created_at"], unique=False)

    op.create_table(
        "agent_eval_cases",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("agent_key", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("input", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("expected", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
        *_ws("agent_eval_cases"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_eval_cases")),
        sa.UniqueConstraint("workspace_id", "agent_key", "name", name=op.f("uq_agent_eval_cases_workspace_id_agent_key_name")),
    )
    op.create_index(op.f("ix_agent_eval_cases_workspace_id"), "agent_eval_cases", ["workspace_id"], unique=False)

    op.create_table(
        "agent_eval_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("agent_key", sa.String(length=48), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=32), server_default="none", nullable=False),
        sa.Column("triggered_by", sa.String(length=80), nullable=True),
        _ts("started_at", nullable=False, default=True),
        _ts("finished_at"),
        sa.Column("total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("passed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("results", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        *_ws("agent_eval_runs"),
        _member_fk("agent_eval_runs", "triggered_by"),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed')", name=op.f("ck_agent_eval_runs_status_values")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_eval_runs")),
    )
    op.create_index(op.f("ix_agent_eval_runs_workspace_id"), "agent_eval_runs", ["workspace_id"], unique=False)
    op.create_index("ix_agent_eval_runs_workspace_started", "agent_eval_runs", ["workspace_id", "started_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_agent_eval_runs_workspace_started", table_name="agent_eval_runs")
    op.drop_index(op.f("ix_agent_eval_runs_workspace_id"), table_name="agent_eval_runs")
    op.drop_table("agent_eval_runs")
    op.drop_index(op.f("ix_agent_eval_cases_workspace_id"), table_name="agent_eval_cases")
    op.drop_table("agent_eval_cases")
    op.drop_index("ix_agent_feedback_workspace_agent_created", table_name="agent_feedback")
    op.drop_index(op.f("ix_agent_feedback_action_id"), table_name="agent_feedback")
    op.drop_index(op.f("ix_agent_feedback_workspace_id"), table_name="agent_feedback")
    op.drop_table("agent_feedback")
    op.drop_index("ix_agent_actions_agent_fingerprint", table_name="agent_actions")
    op.drop_index("ix_agent_actions_inbox", table_name="agent_actions")
    op.drop_index(op.f("ix_agent_actions_run_id"), table_name="agent_actions")
    op.drop_index(op.f("ix_agent_actions_workspace_id"), table_name="agent_actions")
    op.drop_table("agent_actions")
    op.drop_index("uq_agent_runs_one_active", table_name="agent_runs", postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.drop_index("ix_agent_runs_workspace_agent_queued", table_name="agent_runs")
    op.drop_index(op.f("ix_agent_runs_workspace_id"), table_name="agent_runs")
    op.drop_table("agent_runs")
    op.drop_index(op.f("ix_agents_workspace_id"), table_name="agents")
    op.drop_table("agents")
