"""NADIA agents (Phase 0 of ``docs/AGENTS_PLAN.md``): per-workspace agent settings, runs, proposed/executed actions,
human feedback and the evaluation set.

Every table is workspace-owned, so the tenant filter in ``app.core.tenancy`` applies. Nothing here holds secrets or
provider payloads: ``context_snapshot`` is the exact *inputs* an agent saw (ids, numbers, prompt version), ``payload``
is the exact thing an action sends or does, and ``evidence`` is the data rows it used.

Concurrency:
* at most one queued/running run per agent and workspace (partial unique index) — the per-agent lock;
* an action is executed only after an atomic ``approved|modified → executing`` claim, so a double click, a retried
  task or two workers can never run it twice.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, Numeric, SmallInteger, String, Text,
    UniqueConstraint, func, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, WorkspaceOwned

RUN_TRIGGERS = ("schedule", "event", "manual")
RUN_STATUSES = ("queued", "running", "succeeded", "failed", "skipped_not_configured", "cancelled")
ACTIVE_RUN_STATUSES = ("queued", "running")
ACTION_STATUSES = ("proposed", "approved", "modified", "rejected", "executing", "done", "failed", "undone", "expired")
OPEN_ACTION_STATUSES = ("proposed", "approved", "modified")
RISK_LEVELS = ("low", "medium", "high")
FEEDBACK_SIGNALS = ("accept", "modify", "reject", "undo", "copy")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class Agent(WorkspaceOwned, TimestampMixin, Base):
    """One row per agent per workspace (created from the registry defaults the first time the workspace lists agents)."""

    __tablename__ = "agents"
    __table_args__ = (
        UniqueConstraint("workspace_id", "key"),
        CheckConstraint("autonomy_level BETWEEN 0 AND 3", name="autonomy_range"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[str] = mapped_column(String(48))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    autonomy_level: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    # Daily/monthly caps, max budget change %, max messages/day, quiet hours, dedupe window …
    limits: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # "every 15m" | "every 1h" | "daily 08:00" | "weekly mon 08:00" (IST wall clock) | NULL = events/manual only.
    schedule: Mapped[str | None] = mapped_column(String(64))
    settings: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    paused_reason: Mapped[str | None] = mapped_column(Text)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))


class AgentRun(WorkspaceOwned, Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("uq_agent_runs_one_active", "workspace_id", "agent_key", unique=True,
              postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_agent_runs_workspace_agent_queued", "workspace_id", "agent_key", "queued_at"),
        CheckConstraint(_in("trigger", RUN_TRIGGERS), name="trigger_values"),
        CheckConstraint(_in("status", RUN_STATUSES), name="status_values"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_key: Mapped[str] = mapped_column(String(48))
    trigger: Mapped[str] = mapped_column(String(16))
    event_ref: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(32))
    requested_by: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # {"proposed", "autoExecuted", "deduplicated", "overLimit", "failed"}
    counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
    ai_input_tokens: Mapped[int | None] = mapped_column(Integer)
    ai_output_tokens: Mapped[int | None] = mapped_column(Integer)
    ai_cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6))
    # Immutable record of what the agent saw: ids, numbers, prompt version, limits and autonomy at the time.
    context_snapshot: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class AgentAction(WorkspaceOwned, TimestampMixin, Base):
    __tablename__ = "agent_actions"
    __table_args__ = (
        Index("ix_agent_actions_inbox", "workspace_id", "status", "created_at"),
        Index("ix_agent_actions_agent_fingerprint", "workspace_id", "agent_key", "fingerprint"),
        CheckConstraint(_in("status", ACTION_STATUSES), name="status_values"),
        CheckConstraint(_in("risk", RISK_LEVELS), name="risk_values"),
        CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"),
        CheckConstraint("autonomy_level BETWEEN 0 AND 3", name="autonomy_range"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"), index=True)
    agent_key: Mapped[str] = mapped_column(String(48))
    kind: Mapped[str] = mapped_column(String(48))  # the tool name, e.g. notify, send_whatsapp, pause_ad
    target_type: Mapped[str | None] = mapped_column(String(48))
    target_id: Mapped[str | None] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    rationale: Mapped[str] = mapped_column(Text, server_default="")
    evidence: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    confidence: Mapped[float | None] = mapped_column(Float)
    risk: Mapped[str] = mapped_column(String(8), server_default="low")
    status: Mapped[str] = mapped_column(String(16))
    requires_approval: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # Autonomy level of the agent when it proposed this action (L0 = suggestion only, never executable).
    autonomy_level: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    # Same issue → same fingerprint, so an unresolved problem is not raised again on every run.
    fingerprint: Mapped[str | None] = mapped_column(String(200))
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    final_payload: Mapped[dict[str, Any] | None] = mapped_column()
    result: Mapped[dict[str, Any] | None] = mapped_column()
    undo: Mapped[dict[str, Any] | None] = mapped_column()
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentFeedback(WorkspaceOwned, Base):
    """Human decisions and implicit signals. A human edit (``modify`` + edit distance) is the learning signal."""

    __tablename__ = "agent_feedback"
    __table_args__ = (
        Index("ix_agent_feedback_workspace_agent_created", "workspace_id", "agent_key", "created_at"),
        CheckConstraint(_in("signal", FEEDBACK_SIGNALS), name="signal_values"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    action_id: Mapped[str] = mapped_column(ForeignKey("agent_actions.id", ondelete="CASCADE"), index=True)
    agent_key: Mapped[str] = mapped_column(String(48))
    member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    signal: Mapped[str] = mapped_column(String(16))
    # Levenshtein distance between the proposed and the final text (0 for a plain approve).
    edit_distance: Mapped[int | None] = mapped_column(Integer)
    proposed_length: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentEvalCase(WorkspaceOwned, TimestampMixin, Base):
    """Golden case: an input (a context snapshot) and the assertions the agent's plan must satisfy."""

    __tablename__ = "agent_eval_cases"
    __table_args__ = (UniqueConstraint("workspace_id", "agent_key", "name"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_key: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(200))
    input: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # e.g. {"kinds": ["notify"], "fingerprints": ["ig_token_expired:igc_1"], "maxActions": 0}
    expected: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class AgentEvalRun(WorkspaceOwned, Base):
    __tablename__ = "agent_eval_runs"
    __table_args__ = (
        Index("ix_agent_eval_runs_workspace_started", "workspace_id", "started_at"),
        CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="status_values"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_key: Mapped[str | None] = mapped_column(String(48))  # NULL = every agent with cases
    status: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32), server_default="none")
    triggered_by: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    total: Mapped[int] = mapped_column(Integer, server_default="0")
    passed: Mapped[int] = mapped_column(Integer, server_default="0")
    failed: Mapped[int] = mapped_column(Integer, server_default="0")
    results: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
