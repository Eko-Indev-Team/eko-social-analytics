"""Read another agent's PUBLISHED output: the context snapshot of its latest succeeded run.

One owner per job (docs/AGENTS_PLAN.md §2b): an agent never reads another agent's knowledge base or settings at run
time. What it may read is what the other agent published: its data rows, and this snapshot. The query runs in the
caller's session, so the workspace binding of the run (``app.core.tenancy``) limits it to the run's workspace; pass
``workspace_id`` when calling from a request without a bound workspace.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AgentRun


def latest_output(db: Session, agent_key: str, *, workspace_id: str | None = None) -> tuple[dict[str, Any], datetime | None]:
    """(snapshot, finished_at) of the agent's latest succeeded run; ({}, None) when it never ran."""
    stmt = select(AgentRun.context_snapshot, AgentRun.finished_at).where(AgentRun.agent_key == agent_key, AgentRun.status == "succeeded")
    if workspace_id:
        stmt = stmt.where(AgentRun.workspace_id == workspace_id)
    row = db.execute(stmt.order_by(AgentRun.finished_at.desc().nulls_last()).limit(1)).first()
    if row is None or not isinstance(row[0], dict):
        return {}, None
    return row[0], row[1]
