"""Runs agents and executes their actions.

A run (``run_agent`` / ``execute_run``):

1. check the agent is enabled, not paused and implemented, and that its required sources are configured
   (otherwise the run ends ``cancelled`` or ``skipped_not_configured`` and nothing else happens);
2. take the context snapshot (``collect``) and store it on the run;
3. ``plan`` → proposed actions; drop duplicates (same fingerprint inside ``dedupe_hours``) and anything over the limits;
4. decide per action from the autonomy level (``decide``): L0 suggest only, L1 wait for approval, L2 auto-execute
   low-risk actions, L3 auto-execute everything except tools that always need approval;
5. audit every created / executed action in ``activity_events``.

Locks and idempotency:
* one queued/running run per agent and workspace (partial unique index ``uq_agent_runs_one_active``);
* an action runs only after the atomic ``approved|modified → executing`` claim (``execute_action``), so it can never
  run twice, whoever calls it and however often.
"""

from __future__ import annotations

import logging
import secrets
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.tenancy import active_workspace, bind_workspace
from app.ai.agent_ai import AgentAI
from app.models import ActivityActor, Agent as AgentRow, AgentAction, AgentRun, Workspace
from app.services.audit import record_activity
from app.services.common import IST, utcnow
from app.services.demo_policy import DemoProviderWriteRefused, IntegrationReadOnlyRefused, integration_read_only, provider_writes

from . import schedule as schedules
from .base import Agent, AgentContext, NotImplementedYet, ProposedAction
from .knowledge import KB_TOOL, Knowledge, ensure_seeded, used_evidence
from .registry import AGENTS, get_agent, owner_check
from .sources import check_sources
from .tools import Tool, ToolError, get_tool, has_tool

logger = logging.getLogger("nadia.agents")

RUN_PREFIX, ACTION_PREFIX, AGENT_PREFIX = "agr_", "aga_", "agt_"
STALE_RUN_MINUTES = 30
SUPPRESSING_STATUSES = ("proposed", "approved", "modified", "executing", "done", "rejected", "undone")
# One owner per target (docs/AGENTS_PLAN.md §2b): a comment or a lead that one agent already has a live or done action on
# is not touched by another agent for CLAIM_DAYS (the comment agents' own dedupe window).
CLAIMED_TARGET_TYPES = frozenset({"instagram_comment", "facebook_comment", "comment", "lead", "dm_thread"})
# A DM conversation ("<platform>:<other person's scoped id>"). Besides actions targeting the thread itself, an action of
# another agent claims it when its payload or result names it as ``threadKey``: Lead follow-up's DM to its lead, and
# Lead catcher's private reply (the reply that opened the conversation).
THREAD_TARGET = "dm_thread"
CLAIMING_STATUSES = ("proposed", "approved", "modified", "executing", "done")
CLAIM_DAYS = 30


def new_id(prefix: str) -> str:
    return f"{prefix}{secrets.token_hex(8)}"


# ------------------------------------------------------------------------------------------- agent rows
def ensure_agents(db: Session, workspace_id: str) -> dict[str, AgentRow]:
    """The workspace's agent rows, creating any missing one from the registry defaults (idempotent, race-safe)."""
    existing = {a.key: a for a in db.scalars(select(AgentRow).where(AgentRow.workspace_id == workspace_id))}
    missing = [a for key, a in AGENTS.items() if key not in existing]
    if missing:
        db.execute(pg_insert(AgentRow).values([{
            "id": new_id(AGENT_PREFIX), "workspace_id": workspace_id, "key": a.key,
            "enabled": bool(a.default_enabled and a.implemented), "autonomy_level": a.default_autonomy,
            "limits": {}, "schedule": a.default_schedule, "settings": dict(a.default_settings),
        } for a in missing]).on_conflict_do_nothing(index_elements=["workspace_id", "key"]))
        existing = {a.key: a for a in db.scalars(select(AgentRow).where(AgentRow.workspace_id == workspace_id))}
    return existing


def effective_limits(agent: Agent, row: AgentRow | None) -> dict[str, Any]:
    return {**agent.limits(), **((row.limits if row else None) or {})}


def ensure_actor(db: Session, agent: Agent) -> str:
    actor_id = f"agent-{agent.key}"
    db.execute(pg_insert(ActivityActor).values(id=actor_id, kind="ai" if "ai" in agent.required_sources else "system", name=f"{agent.title} agent",
                                               short_label=f"Agent: {agent.title}", icon="smart_toy", position=50)
               .on_conflict_do_nothing(index_elements=["id"]))
    return actor_id


def audit(db: Session, workspace_id: str, *, actor_id: str, title: str, summary: str, payload: dict[str, Any],
          to: str = "/agents/inbox", label: str = "Agents", outcome: str = "success", icon: str = "smart_toy") -> None:
    event = record_activity(
        db, channel="agents", workspace_id=workspace_id, category="ai", kind="Agent", kind_icon=icon, kind_tone="neutral", kind_icon_class="text-text-secondary",
        title=title, summary=summary, narrative=summary, target={"label": label, "to": to, "module": "Agents"}, actor_id=actor_id, payload=payload,
    )
    event.outcome = outcome


# ----------------------------------------------------------------------------------------------- decide
def decide(autonomy_level: int, tool: Tool, risk: str) -> str:
    """'suggest' (L0, never executable) | 'approval' (wait for a person) | 'auto' (execute now)."""
    if autonomy_level <= 0:
        return "suggest"
    if tool.requires_approval or autonomy_level == 1:
        return "approval"
    if autonomy_level == 2:
        return "auto" if risk == "low" and tool.risk == "low" else "approval"
    return "auto"


def _ist_day_start(now: datetime) -> datetime:
    return now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)


def _created_since(db: Session, workspace_id: str, key: str, since: datetime) -> int:
    return db.scalar(select(func.count()).select_from(AgentAction).where(
        AgentAction.workspace_id == workspace_id, AgentAction.agent_key == key, AgentAction.created_at >= since)) or 0


def _is_duplicate(db: Session, workspace_id: str, key: str, fingerprint: str, since: datetime) -> bool:
    return db.scalar(select(AgentAction.id).where(
        AgentAction.workspace_id == workspace_id, AgentAction.agent_key == key, AgentAction.fingerprint == fingerprint,
        AgentAction.created_at >= since, AgentAction.status.in_(SUPPRESSING_STATUSES)).limit(1)) is not None


def claimed_by(db: Session, workspace_id: str, key: str, target_type: str | None, target_id: str | None, now: datetime) -> str | None:
    """The other agent that already owns this comment / lead, or None."""
    if target_type not in CLAIMED_TARGET_TYPES or not target_id:
        return None
    same_target = and_(AgentAction.target_type == target_type, AgentAction.target_id == target_id)
    if target_type == THREAD_TARGET:
        same_target = or_(same_target, AgentAction.payload["threadKey"].astext == target_id,
                          AgentAction.result["threadKey"].astext == target_id)
    return db.scalar(select(AgentAction.agent_key).where(
        AgentAction.workspace_id == workspace_id, AgentAction.agent_key != key, same_target, AgentAction.status.in_(CLAIMING_STATUSES),
        AgentAction.created_at >= now - timedelta(days=CLAIM_DAYS)).order_by(AgentAction.created_at).limit(1))


# -------------------------------------------------------------------------------------------------- runs
def active_run(db: Session, workspace_id: str, key: str) -> AgentRun | None:
    return db.scalar(select(AgentRun).where(AgentRun.workspace_id == workspace_id, AgentRun.agent_key == key,
                                            AgentRun.status.in_(("queued", "running"))))


def enqueue_run(db: Session, workspace_id: str, key: str, *, trigger: str, event_ref: str | None = None,
                member_id: str | None = None) -> tuple[AgentRun, bool]:
    """(run, created). When the agent already has a queued/running run, that run is returned (the per-agent lock)."""
    if (current := active_run(db, workspace_id, key)) is not None:
        return current, False
    run = AgentRun(id=new_id(RUN_PREFIX), workspace_id=workspace_id, agent_key=key, trigger=trigger, event_ref=event_ref, status="queued",
                   requested_by=member_id, queued_at=utcnow(), counts={}, context_snapshot={})
    try:
        with db.begin_nested():
            db.add(run)
    except IntegrityError:  # another request/worker queued one in between
        current = active_run(db, workspace_id, key)
        if current is None:
            raise
        return current, False
    return run, True


def _finish(run: AgentRun, status: str, *, error: str | None = None, now: datetime | None = None) -> AgentRun:
    run.status, run.error, run.finished_at = status, error, now or utcnow()
    return run


def execute_run(db: Session, settings: Settings, run_id: str, *, now: datetime | None = None) -> AgentRun | None:
    """Claim a queued run and process it (the worker task and the inline fallback both call this)."""
    now = now or utcnow()
    claimed = db.execute(update(AgentRun).where(AgentRun.id == run_id, AgentRun.status == "queued")
                         .values(status="running", started_at=now).returning(AgentRun.workspace_id)).first()
    if claimed is None:
        return db.get(AgentRun, run_id)
    workspace_id = claimed[0]
    if active_workspace(db) is None:
        bind_workspace(db, workspace_id)
    run = db.get(AgentRun, run_id)
    db.refresh(run)
    try:
        with db.begin_nested():
            _process(db, settings, run, now)
    except Exception as exc:  # noqa: BLE001 — a broken agent must not take the worker down; the run records it
        logger.exception("Agent run %s failed", run_id)
        db.refresh(run)
        _finish(run, "failed", error=f"{exc.__class__.__name__}: {str(exc)[:400]}", now=utcnow())
    db.flush()
    return run


def run_agent(db: Session, settings: Settings, workspace_id: str, key: str, *, trigger: str = "manual", member_id: str | None = None,
              event_ref: str | None = None, now: datetime | None = None) -> AgentRun:
    """Queue and run synchronously (Run now without a broker, tests)."""
    run, created = enqueue_run(db, workspace_id, key, trigger=trigger, event_ref=event_ref, member_id=member_id)
    if not created:
        return run
    return execute_run(db, settings, run.id, now=now) or run


def _process(db: Session, settings: Settings, run: AgentRun, now: datetime) -> None:
    agent = get_agent(run.agent_key)
    if agent is None:
        _finish(run, "failed", error="unknown_agent", now=now)
        return
    row = ensure_agents(db, run.workspace_id)[agent.key]
    limits = effective_limits(agent, row)
    ctx = AgentContext(db=db, settings=settings, workspace_id=run.workspace_id, now=now, agent=row, run=run, member_id=run.requested_by,
                       limits=limits)
    if not row.enabled:
        _finish(run, "cancelled", error="agent_disabled", now=now)
        return
    if row.paused_reason:
        _finish(run, "cancelled", error="agent_paused", now=now)
        return
    if not agent.implemented:
        _finish(run, "skipped_not_configured", error="not_implemented_yet", now=now)
        return
    ctx.sources = check_sources(db, settings, (*agent.required_sources, *agent.optional_sources))
    missing = [k for k in agent.required_sources if not ctx.sources[k]["ok"]]
    harness: dict[str, Any] = {"agent": agent.key, "promptVersion": agent.prompt_version, "autonomyLevel": row.autonomy_level,
                               "limits": limits, "trigger": run.trigger, "eventRef": run.event_ref,
                               "sources": {k: {"ok": v["ok"], "detail": v["detail"], "freshAt": v["freshAt"]} for k, v in ctx.sources.items()}}
    if missing:
        run.context_snapshot = {"harness": {**harness, "missingSources": missing}}
        _finish(run, "skipped_not_configured", error="missing_sources: " + ", ".join(missing), now=now)
        return

    # The agent's OWN knowledge base (seeded lazily from its code defaults); every entry it reads is recorded.
    ensure_seeded(db, run.workspace_id, agent, row.settings)
    ctx.knowledge = Knowledge.load(db, run.workspace_id, agent)
    snapshot = agent.collect(ctx)
    try:
        proposals = agent.plan(ctx, snapshot)
    except NotImplementedYet:
        run.context_snapshot = {**snapshot, "kb": list(ctx.knowledge.used), "harness": harness}
        _finish(run, "skipped_not_configured", error="not_implemented_yet", now=now)
        return

    ai = AgentAI.for_run(ctx, agent) if agent.ai_capable else None
    try:
        decisions, counts = apply_proposals(db, settings, ctx, agent, row, proposals, limits, now, snapshot=snapshot, ai=ai)
    finally:
        if ai is not None:
            ai.close()
    notes = list(snapshot.get("notes") or [])
    if ai is not None:
        harness["ai"] = ai.summary()
        notes += [n for n in ai.notes if n not in notes]
        counts.update({k: v for k, v in ai.stats.items() if v})
    run.context_snapshot = {**snapshot, **({"notes": notes} if notes else {}), "kb": list(ctx.knowledge.used),
                            "harness": {**harness, "decisions": decisions}}
    run.counts = counts
    row.last_run_at = now
    _finish(run, "succeeded", now=now)
    for event in agent.after_run_events(run.context_snapshot):
        from . import events as agent_events

        agent_events.emit(event, run.id, workspace_id=run.workspace_id, db=db)
    if counts.get("proposed") or counts.get("autoExecuted") or counts.get("failed") or run.trigger == "manual":
        audit(db, run.workspace_id, actor_id=ensure_actor(db, agent), title=f"{agent.title} ran",
              summary=(f"{agent.title}: {counts.get('proposed', 0)} new action(s), {counts.get('autoExecuted', 0)} done automatically, "
                       f"{counts.get('deduplicated', 0)} already raised."),
              payload={"type": "AGENT_RUN", "run_id": run.id, "agent": agent.key, "counts": counts}, to="/agents/runs", label="Agent runs")


def apply_proposals(db: Session, settings: Settings, ctx: AgentContext, agent: Agent, row: AgentRow, proposals: list[ProposedAction],
                    limits: dict[str, Any], now: datetime, *, snapshot: dict[str, Any] | None = None,
                    ai: AgentAI | None = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    counts = {"planned": len(proposals), "proposed": 0, "autoExecuted": 0, "deduplicated": 0, "overLimit": 0, "failed": 0, "refused": 0}
    decisions: list[dict[str, Any]] = []
    dedupe_since = now - timedelta(hours=float(limits.get("dedupe_hours") or 0))
    day_used = _created_since(db, row.workspace_id, agent.key, _ist_day_start(now))
    month_used = _created_since(db, row.workspace_id, agent.key, _ist_day_start(now).replace(day=1))
    per_run, day_cap, month_cap = (int(limits.get(k) or 0) for k in ("max_actions_per_run", "daily_action_cap", "monthly_action_cap"))
    ttl = timedelta(hours=float(limits.get("action_ttl_hours") or 72))
    actor_id = ensure_actor(db, agent)
    created_this_run = 0
    for p in proposals:
        entry = {"kind": p.kind, "fingerprint": p.fingerprint, "title": (p.payload or {}).get("title"), "risk": p.risk}
        if not has_tool(p.kind):
            decisions.append({**entry, "outcome": "unknown_tool"})
            counts["failed"] += 1
            continue
        if (refused := _refusal(db, row, agent, p, now)) is not None:
            decisions.append({**entry, "outcome": refused})
            counts["refused"] += 1
            continue
        if p.fingerprint and limits.get("dedupe_hours") and _is_duplicate(db, row.workspace_id, agent.key, p.fingerprint, dedupe_since):
            decisions.append({**entry, "outcome": "deduplicated"})
            counts["deduplicated"] += 1
            continue
        if (per_run and created_this_run >= per_run) or (day_cap and day_used >= day_cap) or (month_cap and month_used >= month_cap):
            decisions.append({**entry, "outcome": "over_limit"})
            counts["overLimit"] += 1
            continue
        if ai is not None:
            _ai_step(ai, agent, p, snapshot or {})
            if not has_tool(p.kind):
                decisions.append({**entry, "outcome": "unknown_tool"})
                counts["failed"] += 1
                continue
            entry["kind"] = p.kind
            if (refused := _refusal(db, row, agent, p, now)) is not None:  # AI may have changed the kind
                decisions.append({**entry, "outcome": refused})
                counts["refused"] += 1
                continue
        if (kb_row := used_evidence(ctx.knowledge)) is not None:  # which of its own entries the agent decided from
            p.evidence = [*(p.evidence or []), kb_row]
        tool = get_tool(p.kind)
        if tool.content_fields:  # compliance_guard inline check: findings show as evidence on the Inbox card
            from .compliance_rules import proposal_evidence
            p.evidence = [*(p.evidence or []), *proposal_evidence(db, tool, p.payload)]
        mode = decide(row.autonomy_level, tool, p.risk)
        if mode == "auto" and tool.provider_mutation and integration_read_only():
            # Wave 0 B5: in read-only mode a Meta-changing action is never approved by the agent itself; it waits in the
            # inbox, and only a person's approval after the server is live can run it (never automatically after a switch).
            mode = "approval"
        action = AgentAction(
            id=new_id(ACTION_PREFIX), workspace_id=row.workspace_id, run_id=ctx.run.id if ctx.run else None, agent_key=agent.key, kind=p.kind,
            target_type=p.target_type, target_id=p.target_id, payload=p.payload, rationale=p.rationale, evidence=p.evidence,
            confidence=p.confidence, risk=p.risk, status="proposed", requires_approval=mode != "auto", autonomy_level=row.autonomy_level,
            fingerprint=p.fingerprint, expires_at=now + (p.expires_in or ttl),
        )
        db.add(action)
        db.flush()
        created_this_run += 1
        day_used += 1
        month_used += 1
        counts["proposed"] += 1
        audit(db, row.workspace_id, actor_id=actor_id, title=f"{agent.title} proposed: {entry['title'] or p.kind}",
              summary=p.rationale or f"{agent.title} proposed a {p.kind} action.",
              payload={"type": "AGENT_ACTION_PROPOSED", "action_id": action.id, "agent": agent.key, "kind": p.kind, "mode": mode})
        if mode == "auto":
            action.status, action.decided_at = "approved", now
            db.flush()
            done = execute_action(db, settings, action.id, now=now)
            outcome = "auto_executed" if done and done.status == "done" else "auto_failed"
            counts["autoExecuted" if outcome == "auto_executed" else "failed"] += 1
        else:
            outcome = "suggested" if mode == "suggest" else "awaiting_approval"
        decisions.append({**entry, "outcome": outcome, "actionId": action.id})
    return decisions, counts


def _refusal(db: Session, row: AgentRow, agent: Agent, p: ProposedAction, now: datetime) -> str | None:
    """``not_owner`` (the tool is not this agent's) or ``claimed_by:<agent>`` (another agent owns the target), else None."""
    if (reason := owner_check(agent, p.kind)) is not None:
        return reason
    if p.kind == KB_TOOL and (p.payload or {}).get("owner") not in (None, agent.key):
        return "not_owner"  # an agent proposes changes to its own knowledge base only
    if (other := claimed_by(db, row.workspace_id, agent.key, p.target_type, p.target_id, now)) is not None:
        return f"claimed_by:{other}"
    return None


def _ai_step(ai: AgentAI, agent: Agent, p: ProposedAction, snapshot: dict[str, Any]) -> None:
    """AI only for the cases the rules could not handle (``ai_request``); every action is marked AI-assisted or Template."""
    request = p.ai_request
    if request:
        try:
            agent.ai_assist(ai, p, snapshot)
        except Exception:  # noqa: BLE001 — a broken AI step must never cost the action: the template stays
            logger.exception("AI step of %s failed", agent.key)
            ai.note("AI step failed, used template")
        p.evidence = [*(p.evidence or []), {"label": "AI reason", "value": str(request.get("reason") or "rules could not decide"),
                                            "source": "agent ai", "aiReason": str(request.get("reason") or "")}]
    written = f"AI-assisted ({p.ai_model})" if p.ai_model else "Template"
    p.evidence = [*(p.evidence or []), {"label": "Written by", "value": written, "source": "agent ai"}]
    if request:
        p.payload = {**(p.payload or {}), "aiReason": str(request.get("reason") or ""), "writtenBy": "ai" if p.ai_model else "template",
                     **({"aiModel": p.ai_model} if p.ai_model else {})}


# ------------------------------------------------------------------------------------------------ actions
def tool_context(db: Session, settings: Settings, action: AgentAction, *, member_id: str | None, now: datetime) -> AgentContext:
    agent = get_agent(action.agent_key)
    row = db.scalar(select(AgentRow).where(AgentRow.workspace_id == action.workspace_id, AgentRow.key == action.agent_key))
    limits = effective_limits(agent, row) if agent else {}
    return AgentContext(db=db, settings=settings, workspace_id=action.workspace_id, now=now, agent=row, member_id=member_id, limits=limits,
                        action_id=action.id)


def _provider_scope(db: Session, action, tool):
    """DEMO-2: a Meta-changing tool runs only inside a live workspace's provider-write scope (refused for a demo one,
    whatever triggered it: approval, autonomous mode, a worker retry or a webhook-started run)."""
    if tool is not None and tool.provider_mutation:
        return provider_writes(db, action.workspace_id, f"agent.{action.kind}")
    return nullcontext()


def execute_action(db: Session, settings: Settings, action_id: str, *, member_id: str | None = None, now: datetime | None = None) -> AgentAction | None:
    """Idempotent: only an ``approved``/``modified`` action is claimed (→ ``executing``) and run, exactly once."""
    now = now or utcnow()
    claimed = db.execute(update(AgentAction).where(AgentAction.id == action_id, AgentAction.status.in_(("approved", "modified")))
                         .values(status="executing").returning(AgentAction.workspace_id)).first()
    if claimed is None:
        return db.get(AgentAction, action_id)
    if active_workspace(db) is None:
        bind_workspace(db, claimed[0])
    action = db.get(AgentAction, action_id)
    db.refresh(action)
    agent = get_agent(action.agent_key)
    payload = action.final_payload if action.final_payload is not None else action.payload
    # B4: a worker or scheduler run acts for the member who approved the action, so the send-time checks (still active,
    # still in the workspace, still allowed to change ads) apply to that person; nobody approved → no member.
    ctx = tool_context(db, settings, action, member_id=member_id or action.decided_by, now=now)
    try:
        from .compliance_rules import compliance_gate  # compliance_guard: a block finding stops the action here
        tool = get_tool(action.kind) if has_tool(action.kind) else None
        compliance_gate(db, action, tool, payload)
        with (nullcontext() if tool is not None and tool.manages_transaction else db.begin_nested()), _provider_scope(db, action, tool):
            result = agent.execute(ctx, action.kind, payload) if agent else get_tool(action.kind).run(ctx, payload)
        action.undo = result.pop("undo", None) if isinstance(result, dict) else None
        action.result, action.status, action.executed_at = result, "done", now
    except ToolError as exc:
        action.result, action.status = {"error": str(exc)}, "failed"
        if getattr(exc, "findings", None):
            action.result["compliance"] = exc.findings
    except DemoProviderWriteRefused as exc:  # DEMO-2: nothing was sent to Meta
        action.result, action.status = {"error": exc.message, "reason": "demo_workspace", "simulated": False}, "failed"
    except IntegrationReadOnlyRefused as exc:  # Wave 0 B5: read-only integration mode; nothing was sent to Meta
        action.result, action.status = {"error": exc.message, "reason": "integration_read_only", "simulated": False}, "failed"
    except Exception as exc:  # noqa: BLE001
        logger.exception("Agent action %s failed", action_id)
        action.result, action.status = {"error": f"{exc.__class__.__name__}"}, "failed"
    if agent:
        audit(db, action.workspace_id, actor_id=ensure_actor(db, agent),
              title=f"{agent.title}: {action.kind} {'done' if action.status == 'done' else 'failed'}",
              summary=f"{(payload or {}).get('title') or action.kind} — {action.status}.", outcome="success" if action.status == "done" else "failed",
              payload={"type": "AGENT_ACTION_EXECUTED", "action_id": action.id, "agent": action.agent_key, "kind": action.kind,
                       "status": action.status, "approved_by": action.decided_by})
    db.flush()
    return action


# ------------------------------------------------------------------------------------------ maintenance
def reap_stale_runs(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    result = db.execute(update(AgentRun).where(
        AgentRun.status.in_(("queued", "running")),
        func.coalesce(AgentRun.started_at, AgentRun.queued_at) < now - timedelta(minutes=STALE_RUN_MINUTES),
    ).values(status="failed", finished_at=now, error="stale: the worker stopped before the run finished"))
    return result.rowcount or 0


def expire_actions(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    result = db.execute(update(AgentAction).where(AgentAction.status == "proposed", AgentAction.expires_at.is_not(None),
                                                  AgentAction.expires_at < now)
                        .values(status="expired", result={"expired": True}))
    return result.rowcount or 0


RUN_RETENTION_DAYS = 30


def prune_runs(db: Session, now: datetime | None = None) -> int:
    """Old runs that produced no action (most scheduled health checks) are deleted after 30 days; runs that proposed
    something are kept with their actions as the audit trail."""
    now = now or utcnow()
    with_actions = select(AgentAction.run_id).where(AgentAction.run_id.is_not(None))
    result = db.execute(delete(AgentRun).where(
        AgentRun.status.in_(("succeeded", "cancelled", "skipped_not_configured")), AgentRun.queued_at < now - timedelta(days=RUN_RETENTION_DAYS),
        AgentRun.id.not_in(with_actions)))
    return result.rowcount or 0


DM_KEEP_DAYS = 30


def prune_direct_messages(db: Session, now: datetime | None = None) -> int:
    """DMs saved for the DM Responder are kept 30 days (its replies only ever look at the last 24 hours)."""
    from app.models import DirectMessage

    now = now or utcnow()
    return db.execute(delete(DirectMessage).where(DirectMessage.sent_at < now - timedelta(days=DM_KEEP_DAYS))).rowcount or 0


def due_runs(db: Session, now: datetime | None = None) -> list[AgentRun]:
    """Queue a scheduled run for every enabled, implemented, unpaused agent whose schedule is due (all workspaces)."""
    now = now or utcnow()
    queued: list[AgentRun] = []
    for workspace_id in db.scalars(select(Workspace.id)):
        for key, row in ensure_agents(db, workspace_id).items():
            agent = AGENTS.get(key)
            if not agent or not agent.implemented or not row.enabled or row.paused_reason:
                continue
            try:
                due = schedules.is_due(row.schedule, row.last_run_at, now)
            except schedules.ScheduleError:
                continue
            if due:
                run, created = enqueue_run(db, workspace_id, key, trigger="schedule")
                if created:
                    queued.append(run)
    return queued


def tick(session_factory, settings: Settings, dispatcher=None, *, now: datetime | None = None) -> dict[str, int]:
    """``nadia.agents.tick``: housekeeping + queue due agents; each run goes to the worker (or runs inline without one)."""
    now = now or utcnow()
    with session_factory() as db:
        reaped = reap_stale_runs(db, now)
        expired = expire_actions(db, now)
        pruned = prune_runs(db, now) + prune_direct_messages(db, now)
        runs = due_runs(db, now)
        run_ids = [r.id for r in runs]
        # Event runs queued by ``events.emit`` (a webhook's new comment or lead) wait here for the next tick.
        run_ids += [rid for rid in db.scalars(select(AgentRun.id).where(AgentRun.status == "queued", AgentRun.trigger == "event"))
                    if rid not in run_ids]
        db.commit()
    for run_id in run_ids:
        if dispatcher is not None:
            dispatcher(run_id, 0.0)
        else:
            run_job(session_factory, settings, run_id)
    return {"reaped": reaped, "expired": expired, "pruned": pruned, "queued": len(runs), "events": len(run_ids) - len(runs)}


def run_job(session_factory, settings: Settings, run_id: str) -> str:
    with session_factory() as db:
        run = execute_run(db, settings, run_id)
        db.commit()
        return run.status if run else "missing"


def execute_action_job(session_factory, settings: Settings, action_id: str) -> str:
    with session_factory() as db:
        action = execute_action(db, settings, action_id)
        db.commit()
        return action.status if action else "missing"
