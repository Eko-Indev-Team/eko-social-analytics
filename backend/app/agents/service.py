"""What the ``/agents`` API reads and writes. Every function runs on a request session already bound to the caller's
workspace (tenant filter active); responses are camelCase dicts in the shape of ``frontend/src/types/agents.ts``."""

from __future__ import annotations

from contextlib import nullcontext

import re
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.ai.limits import AGENT_TASK_PREFIX, CACHE_HIT, CallCounter, ist_day_start, ist_hour_start
from app.models import AgentAction, AgentEvalCase, AgentEvalRun, AgentFeedback, AgentRun, AIUsageRecord, TeamMember
from app.services.auth import AuthContext, ForbiddenError
from app.services.common import utcnow

from . import runner, schedule as schedules
from .base import Agent
from .registry import AGENTS, get_agent
from .sources import check_sources
from .tools import get_tool, has_tool


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _agent_or_404(key: str) -> Agent:
    agent = get_agent(key)
    if agent is None:
        raise NotFoundError("Agent", key)
    return agent


# ------------------------------------------------------------------------------------------ edit distance
def levenshtein(a: str, b: str) -> int:
    """Character edit distance (insert / delete / substitute = 1), two-row dynamic programming."""
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def payload_text(payload: dict[str, Any] | None, fields: tuple[str, ...]) -> str:
    payload = payload or {}
    keys = fields or tuple(sorted(k for k, v in payload.items() if isinstance(v, str)))
    return "\n".join(str(payload.get(k) or "") for k in keys)


# ----------------------------------------------------------------------------------------------- reading
def _run_out(run: AgentRun, *, snapshot: bool = False) -> dict[str, Any]:
    out = {"id": run.id, "agentKey": run.agent_key, "trigger": run.trigger, "eventRef": run.event_ref, "status": run.status,
           "queuedAt": _iso(run.queued_at), "startedAt": _iso(run.started_at), "finishedAt": _iso(run.finished_at), "counts": run.counts or {},
           "error": run.error, "aiInputTokens": run.ai_input_tokens, "aiOutputTokens": run.ai_output_tokens,
           "aiCostUsd": float(run.ai_cost_usd) if run.ai_cost_usd is not None else None, "requestedBy": run.requested_by}
    if snapshot:
        out["contextSnapshot"] = run.context_snapshot or {}
    return out


def action_out(a: AgentAction) -> dict[str, Any]:
    agent = get_agent(a.agent_key)
    tool = get_tool(a.kind) if has_tool(a.kind) else None
    return {
        "id": a.id, "runId": a.run_id, "agentKey": a.agent_key, "agentTitle": agent.title if agent else a.agent_key, "kind": a.kind,
        "target": {"type": a.target_type, "id": a.target_id} if a.target_type else None,
        "payload": a.payload or {}, "finalPayload": a.final_payload, "rationale": a.rationale, "evidence": a.evidence or [],
        "confidence": a.confidence, "risk": a.risk, "status": a.status, "requiresApproval": a.requires_approval,
        "autonomyLevel": a.autonomy_level, "suggestionOnly": a.autonomy_level == 0, "fingerprint": a.fingerprint,
        "decidedBy": a.decided_by, "decidedAt": _iso(a.decided_at), "result": a.result, "canUndo": bool(a.status == "done" and tool and tool.undo),
        "editableFields": list(tool.editable_fields) if tool else [], "permission": tool.permission if tool else "write",
        "createdAt": _iso(a.created_at), "executedAt": _iso(a.executed_at), "expiresAt": _iso(a.expires_at),
    }


def _metrics(db: Session, since: datetime, key: str | None = None) -> dict[str, dict[str, Any]]:
    """Per agent: counts by status, decisions, acceptance, edit distance and time to approve since ``since``."""
    q = select(AgentAction.agent_key, AgentAction.status, func.count()).where(AgentAction.created_at >= since)
    if key:
        q = q.where(AgentAction.agent_key == key)
    out: dict[str, dict[str, Any]] = {}
    for agent_key, status, n in db.execute(q.group_by(AgentAction.agent_key, AgentAction.status)):
        out.setdefault(agent_key, {"byStatus": {}})["byStatus"][status] = n
    fq = select(AgentFeedback.agent_key, AgentFeedback.signal, func.count(), func.avg(AgentFeedback.edit_distance)).where(AgentFeedback.created_at >= since)
    if key:
        fq = fq.where(AgentFeedback.agent_key == key)
    for agent_key, signal, n, avg in db.execute(fq.group_by(AgentFeedback.agent_key, AgentFeedback.signal)):
        m = out.setdefault(agent_key, {"byStatus": {}})
        m.setdefault("signals", {})[signal] = n
        if signal == "modify":
            m["avgEditDistance"] = round(float(avg), 1) if avg is not None else None
    tq = select(AgentAction.agent_key, AgentAction.created_at, AgentAction.decided_at).where(
        AgentAction.created_at >= since, AgentAction.decided_at.is_not(None), AgentAction.decided_by.is_not(None))
    if key:
        tq = tq.where(AgentAction.agent_key == key)
    waits: dict[str, list[float]] = {}
    for agent_key, created, decided in db.execute(tq):
        waits.setdefault(agent_key, []).append((decided - created).total_seconds() / 60)
    for agent_key, m in out.items():
        s, sig = m["byStatus"], m.get("signals", {})
        accepted, modified, rejected = sig.get("accept", 0), sig.get("modify", 0), sig.get("reject", 0)
        decided = accepted + modified + rejected
        executed = s.get("done", 0) + s.get("failed", 0) + s.get("undone", 0)
        m.update({
            "proposed": sum(s.values()), "accepted": accepted, "modified": modified, "rejected": rejected, "undone": sig.get("undo", 0),
            "done": s.get("done", 0), "failed": s.get("failed", 0), "pending": s.get("proposed", 0),
            "acceptanceRate": round((accepted + modified) / decided, 3) if decided else None,
            "completionRate": round(s.get("done", 0) / executed, 3) if executed else None,
            "medianMinutesToDecide": round(median(waits[agent_key]), 1) if waits.get(agent_key) else None,
            "avgEditDistance": m.get("avgEditDistance"),
        })
        m.pop("signals", None)
    return out


def _ai_calls_today(db: Session, now: datetime) -> dict[str, dict[str, int]]:
    """Per agent key: provider calls and cache hits this IST day (from ai_usage_records)."""
    out: dict[str, dict[str, int]] = {}
    rows = db.execute(select(AIUsageRecord.task, AIUsageRecord.outcome, func.count()).where(
        AIUsageRecord.created_at >= ist_day_start(now), AIUsageRecord.task.like(f"{AGENT_TASK_PREFIX}%"))
        .group_by(AIUsageRecord.task, AIUsageRecord.outcome))
    for task, outcome, n in rows:
        entry = out.setdefault(task[len(AGENT_TASK_PREFIX):], {"calls": 0, "cacheHits": 0})
        entry["cacheHits" if outcome == CACHE_HIT else "calls"] += int(n)
    return out


def ai_info(agent: Agent, row: Any, settings: Settings, today: dict[str, dict[str, int]]) -> dict[str, Any]:
    raw = (row.settings if row is not None else None) or {}
    limits = runner.effective_limits(agent, row)
    used = today.get(agent.key) or {}
    return {"capable": agent.ai_capable, "enabled": bool(agent.ai_capable and raw.get("ai", agent.default_settings.get("ai", False)) is True),
            "configured": settings.ai_enabled, "model": (str(raw.get("aiModel") or "").strip() or settings.ai_model) if agent.ai_capable else None,
            "callsToday": used.get("calls", 0), "cacheHitsToday": used.get("cacheHits", 0),
            "dailyLimit": int(limits.get("aiDailyLimit") or 0) if agent.ai_capable else 0}


def list_agents(db: Session, settings: Settings, workspace_id: str) -> list[dict[str, Any]]:
    rows = runner.ensure_agents(db, workspace_id)
    week = _metrics(db, utcnow() - timedelta(days=7))
    last_runs = {r.agent_key: r for r in db.scalars(
        select(AgentRun).distinct(AgentRun.agent_key).order_by(AgentRun.agent_key, AgentRun.queued_at.desc()))}
    runs7 = dict(db.execute(select(AgentRun.agent_key, func.count()).where(AgentRun.queued_at >= utcnow() - timedelta(days=7))
                            .group_by(AgentRun.agent_key)).all())
    all_sources = {k for a in AGENTS.values() for k in (*a.required_sources, *a.optional_sources)}
    sources = check_sources(db, settings, sorted(all_sources))
    ai_today = _ai_calls_today(db, utcnow())
    # "Waiting for Meta permission …" (DM Responder, Ad Launcher): published in the agent's latest succeeded run.
    waiting = {k: v for k, v in db.execute(
        select(AgentRun.agent_key, AgentRun.context_snapshot["waitingForPermission"]).distinct(AgentRun.agent_key)
        .where(AgentRun.status == "succeeded").order_by(AgentRun.agent_key, AgentRun.finished_at.desc().nulls_last())).all() if v}
    out = []
    for key, agent in AGENTS.items():
        row = rows[key]
        required = [sources[k] for k in agent.required_sources]
        if not agent.implemented:
            status = "not_implemented"
        elif not row.enabled:
            status = "disabled"
        elif row.paused_reason:
            status = "paused"
        elif any(not s["ok"] for s in required):
            status = "not_configured"
        else:
            status = "active"
        last = last_runs.get(key)
        out.append({
            "key": key, "title": agent.title, "description": agent.description, "implemented": agent.implemented, "status": status,
            "enabled": row.enabled, "autonomyLevel": row.autonomy_level, "limits": runner.effective_limits(agent, row),
            "limitOverrides": row.limits or {}, "schedule": row.schedule, "triggerLabel": agent.trigger_label, "settings": visible_settings(agent, row.settings),
            "pausedReason": row.paused_reason, "lastRunAt": _iso(row.last_run_at), "updatedBy": row.updated_by, "tools": list(agent.tools),
            "requiredSources": [{**s, "required": True} for s in required],
            "optionalSources": [{**sources[k], "required": False} for k in agent.optional_sources],
            "lastRun": _run_out(last) if last else None,
            "metrics7d": {"runs": runs7.get(key, 0), **{k: v for k, v in (week.get(key) or {}).items() if k != "byStatus"}},
            "ai": ai_info(agent, row, settings, ai_today),
            "waitingFor": waiting.get(key) if row.enabled else None,
        })
    return out


def list_runs(db: Session, key: str, *, limit: int = 50) -> list[dict[str, Any]]:
    _agent_or_404(key)
    return [_run_out(r) for r in db.scalars(select(AgentRun).where(AgentRun.agent_key == key).order_by(AgentRun.queued_at.desc()).limit(limit))]


def all_runs(db: Session, *, limit: int = 50) -> list[dict[str, Any]]:
    return [_run_out(r) for r in db.scalars(select(AgentRun).order_by(AgentRun.queued_at.desc()).limit(limit))]


def get_run(db: Session, run_id: str) -> dict[str, Any]:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise NotFoundError("Agent run", run_id)
    out = _run_out(run, snapshot=True)
    out["actions"] = [action_out(a) for a in db.scalars(select(AgentAction).where(AgentAction.run_id == run.id).order_by(AgentAction.created_at))]
    return out


def list_actions(db: Session, *, status: str | None = "proposed", agent: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    q = select(AgentAction)
    if status and status != "all":
        q = q.where(AgentAction.status.in_(status.split(",")))
    if agent:
        q = q.where(AgentAction.agent_key == agent)
    return [action_out(a) for a in db.scalars(q.order_by(AgentAction.created_at.desc()).limit(limit))]


# -------------------------------------------------------------------------------------------- settings
def visible_settings(agent: Agent, saved: dict[str, Any] | None) -> dict[str, Any]:
    """Settings as the panel shows them: text knowledge (templates, rules) lives in the knowledge base, not here."""
    moved = set(agent.knowledge_settings_keys) | set(agent.moved_settings_keys)
    return {k: v for k, v in {**dict(agent.default_settings), **(saved or {})}.items() if k not in moved}


def _member_name(db: Session, member_id: str | None) -> str:
    member = db.get(TeamMember, member_id) if member_id else None
    return member.name if member else "A team member"


def update_agent(db: Session, settings: Settings, ctx: AuthContext, key: str, patch: dict[str, Any]) -> dict[str, Any]:
    agent = _agent_or_404(key)
    row = runner.ensure_agents(db, ctx.workspace_id)[key]
    changed: dict[str, Any] = {}
    if "enabled" in patch and patch["enabled"] is not None:
        if patch["enabled"] and not agent.implemented:
            raise ConflictError(f"{agent.title} is not built yet and cannot be enabled.", details={"reason": "not_implemented_yet"})
        row.enabled = bool(patch["enabled"])
        if row.enabled:
            row.paused_reason = None
        changed["enabled"] = row.enabled
    if patch.get("autonomyLevel") is not None:
        row.autonomy_level = int(patch["autonomyLevel"])
        changed["autonomyLevel"] = row.autonomy_level
    if patch.get("limits") is not None:
        allowed = set(agent.limits())
        unknown = sorted(set(patch["limits"]) - allowed)
        if unknown:
            raise UnprocessableError("Unknown limit(s): " + ", ".join(unknown), details={"allowed": sorted(allowed)})
        for name, value in patch["limits"].items():
            if name == "quiet_hours":
                if value is not None and not (isinstance(value, dict) and value.get("start") and value.get("end")):
                    raise UnprocessableError("quiet_hours needs a start and an end (HH:MM, IST), or null.")
                if value:
                    for edge in ("start", "end"):
                        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", str(value[edge])):
                            raise UnprocessableError("Quiet hours are HH:MM (24-hour, IST).")
            elif value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0):
                raise UnprocessableError(f"{name} must be a number ≥ 0.")
        row.limits = {**(row.limits or {}), **patch["limits"]}
        changed["limits"] = patch["limits"]
    if "schedule" in patch:
        try:
            row.schedule = schedules.validate(patch["schedule"])
        except schedules.ScheduleError as exc:
            raise UnprocessableError(str(exc)) from None
        changed["schedule"] = row.schedule
    if patch.get("settings") is not None:
        moved = sorted(set(patch["settings"]) & set(agent.knowledge_settings_keys))
        if moved:
            raise UnprocessableError(f"{', '.join(moved)} now lives in the {agent.title} agent's knowledge base: edit it there.",
                                     details={"fields": moved})
        handed_over = sorted(set(patch["settings"]) & set(agent.moved_settings_keys))
        if handed_over:
            owners = sorted({AGENTS[agent.moved_settings_keys[k]].title for k in handed_over if agent.moved_settings_keys[k] in AGENTS})
            raise UnprocessableError(f"{', '.join(handed_over)} now belongs to the {' / '.join(owners)} agent: change it there.",
                                     details={"fields": handed_over, "owner": [agent.moved_settings_keys[k] for k in handed_over]})
        if "ai" in patch["settings"]:
            if not agent.ai_capable:
                raise UnprocessableError(f"{agent.title} does not use AI.")
            if not isinstance(patch["settings"]["ai"], bool):
                raise UnprocessableError("settings.ai must be true or false.")
        if "aiModel" in patch["settings"]:
            model = patch["settings"]["aiModel"]
            if model is not None and not (isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9._:-]{0,80}", model)):
                raise UnprocessableError("settings.aiModel must be a model id like claude-haiku-5-5 (or empty for the server default).")
        row.settings = {**(row.settings or {}), **patch["settings"]}
        changed["settings"] = patch["settings"]
    if patch.get("paused") is not None:
        row.paused_reason = (patch.get("pausedReason") or f"Paused by {_member_name(db, ctx.member_id)}") if patch["paused"] else None
        changed["paused"] = bool(patch["paused"])
    row.updated_by = ctx.member_id
    db.flush()
    runner.audit(db, ctx.workspace_id, actor_id=ctx.member_id, title=f"{agent.title} settings changed",
                 summary=f"{_member_name(db, ctx.member_id)} changed {', '.join(changed) or 'nothing'} for the {agent.title} agent.",
                 payload={"type": "AGENT_SETTINGS_UPDATED", "agent": key, "changes": changed}, to="/agents", icon="tune")
    return next(a for a in list_agents(db, settings, ctx.workspace_id) if a["key"] == key)


def kill(db: Session, settings: Settings, ctx: AuthContext, key: str) -> dict[str, Any]:
    """Kill switch: disable, cancel queued runs and open actions, audit."""
    agent = _agent_or_404(key)
    row = runner.ensure_agents(db, ctx.workspace_id)[key]
    now = utcnow()
    row.enabled = False
    row.paused_reason = f"Stopped with the kill switch by {_member_name(db, ctx.member_id)}"
    row.updated_by = ctx.member_id
    runs = db.execute(update(AgentRun).where(AgentRun.agent_key == key, AgentRun.status == "queued")
                      .values(status="cancelled", finished_at=now, error="kill_switch")).rowcount or 0
    actions = db.execute(update(AgentAction).where(AgentAction.agent_key == key, AgentAction.status.in_(("proposed", "approved", "modified")))
                         .values(status="expired", result={"cancelled": "kill_switch"}, decided_by=ctx.member_id, decided_at=now)).rowcount or 0
    db.flush()
    runner.audit(db, ctx.workspace_id, actor_id=ctx.member_id, title=f"{agent.title} stopped (kill switch)",
                 summary=f"{_member_name(db, ctx.member_id)} stopped the {agent.title} agent: {runs} queued run(s) and {actions} open action(s) cancelled.",
                 payload={"type": "AGENT_KILLED", "agent": key, "cancelled_runs": runs, "cancelled_actions": actions},
                 to="/agents", outcome="warning", icon="power_settings_new")
    return {"agent": next(a for a in list_agents(db, settings, ctx.workspace_id) if a["key"] == key),
            "cancelledRuns": runs, "cancelledActions": actions}


def run_now(db: Session, settings: Settings, ctx: AuthContext, key: str, dispatcher=None) -> dict[str, Any]:
    agent = _agent_or_404(key)
    run, created = runner.enqueue_run(db, ctx.workspace_id, key, trigger="manual", member_id=ctx.member_id)
    if created:
        if dispatcher is not None:
            db.commit()
            dispatcher(run.id, 0.0)
        else:
            run = runner.execute_run(db, settings, run.id) or run
    result = _run_out(run)
    result["alreadyRunning"] = not created
    result["agentTitle"] = agent.title
    return result


# ------------------------------------------------------------------------------------------- decisions
def _action_for_decision(db: Session, ctx: AuthContext, action_id: str) -> tuple[AgentAction, Any]:
    action = db.get(AgentAction, action_id)
    if action is None:
        raise NotFoundError("Agent action", action_id)
    tool = get_tool(action.kind) if has_tool(action.kind) else None
    needed = tool.permission if tool else "write"
    if not ctx.can(needed):
        raise ForbiddenError(f"Your role ({ctx.role}) cannot decide on {action.kind} actions.", details={"required": needed})
    return action, tool


def _require_open(db: Session, action: AgentAction) -> None:
    if action.status == "proposed" and action.expires_at and action.expires_at < utcnow():
        action.status, action.result = "expired", {"expired": True}
        db.flush()
    if action.status != "proposed":
        raise ConflictError(f"This action is already {action.status}.", details={"status": action.status})


def _feedback(db: Session, ctx: AuthContext, action: AgentAction, signal: str, *, distance: int | None = None,
              length: int | None = None, reason: str | None = None) -> None:
    db.add(AgentFeedback(workspace_id=ctx.workspace_id, action_id=action.id, agent_key=action.agent_key, member_id=ctx.member_id,
                         signal=signal, edit_distance=distance, proposed_length=length, reason=reason))


def _execute_after_decision(db: Session, settings: Settings, action: AgentAction, ctx: AuthContext, dispatcher) -> AgentAction:
    if dispatcher is not None:
        db.commit()
        dispatcher(action.id, 0.0)
        return action
    return runner.execute_action(db, settings, action.id, member_id=ctx.member_id) or action


def _refuse_in_read_only(tool) -> None:
    """Wave 0 B5: approving a Meta-changing action in read-only mode is refused, so the action stays proposed and a person
    must approve it again once the server is live; an approval is never stored to run later, after a mode switch."""
    from app.services.demo_policy import IntegrationReadOnlyRefused, integration_read_only

    if tool is not None and tool.provider_mutation and integration_read_only():
        raise IntegrationReadOnlyRefused(f"agents.approve.{tool.name}")


def approve(db: Session, settings: Settings, ctx: AuthContext, action_id: str, dispatcher=None) -> dict[str, Any]:
    action, tool = _action_for_decision(db, ctx, action_id)
    _require_open(db, action)
    _refuse_in_read_only(tool)
    if action.autonomy_level == 0:
        raise ConflictError("This agent is at L0 (suggestions only): its actions cannot be executed.", details={"reason": "suggestion_only"})
    action.status, action.decided_by, action.decided_at = "approved", ctx.member_id, utcnow()
    text = payload_text(action.payload, tool.editable_fields if tool else ())
    _feedback(db, ctx, action, "accept", distance=0, length=len(text))
    db.flush()
    _decision_audit(db, ctx, action, "approved")
    return action_out(_execute_after_decision(db, settings, action, ctx, dispatcher))


def modify(db: Session, settings: Settings, ctx: AuthContext, action_id: str, payload: dict[str, Any], dispatcher=None) -> dict[str, Any]:
    action, tool = _action_for_decision(db, ctx, action_id)
    _require_open(db, action)
    _refuse_in_read_only(tool)
    if action.autonomy_level == 0:
        raise ConflictError("This agent is at L0 (suggestions only): its actions cannot be executed.", details={"reason": "suggestion_only"})
    editable = tool.editable_fields if tool else ()
    if not editable:
        raise ConflictError(f"{action.kind} actions cannot be edited.")
    unknown = sorted(set(payload) - set(editable))
    if unknown:
        raise UnprocessableError("Only these fields can be edited: " + ", ".join(editable), details={"notEditable": unknown})
    final = {**(action.payload or {}), **{k: payload[k] for k in editable if k in payload}}
    before, after = payload_text(action.payload, editable), payload_text(final, editable)
    distance = levenshtein(before, after)
    action.final_payload = final
    action.status, action.decided_by, action.decided_at = "modified", ctx.member_id, utcnow()
    _feedback(db, ctx, action, "modify" if distance else "accept", distance=distance, length=len(before))
    db.flush()
    _decision_audit(db, ctx, action, "edited and approved", extra={"edit_distance": distance})
    return action_out(_execute_after_decision(db, settings, action, ctx, dispatcher))


def reject(db: Session, ctx: AuthContext, action_id: str, reason: str | None) -> dict[str, Any]:
    action, _tool = _action_for_decision(db, ctx, action_id)
    _require_open(db, action)
    action.status, action.decided_by, action.decided_at = "rejected", ctx.member_id, utcnow()
    action.result = {"reason": reason} if reason else None
    _feedback(db, ctx, action, "reject", reason=reason)
    db.flush()
    _decision_audit(db, ctx, action, "rejected", extra={"reason": reason})
    return action_out(action)


def undo(db: Session, settings: Settings, ctx: AuthContext, action_id: str) -> dict[str, Any]:
    action, tool = _action_for_decision(db, ctx, action_id)
    if action.status != "done":
        raise ConflictError(f"Only done actions can be undone (this one is {action.status}).", details={"status": action.status})
    if tool is None or tool.undo is None:
        raise ConflictError(f"{action.kind} actions cannot be undone.", details={"reason": "no_undo"})
    tctx = runner.tool_context(db, settings, action, member_id=ctx.member_id, now=utcnow())
    with (nullcontext() if tool.manages_transaction else db.begin_nested()), runner._provider_scope(db, action, tool):  # DEMO-2: an undo that changes Meta is guarded too
        outcome = tool.undo(tctx, action.final_payload or action.payload, action.undo or {})
    action.status = "undone"
    action.result = {**(action.result or {}), "undo": outcome}
    _feedback(db, ctx, action, "undo")
    db.flush()
    _decision_audit(db, ctx, action, "undone", extra={"undo": outcome})
    return action_out(action)


def record_copy(db: Session, ctx: AuthContext, action_id: str) -> None:
    action = db.get(AgentAction, action_id)
    if action is None:
        raise NotFoundError("Agent action", action_id)
    _feedback(db, ctx, action, "copy")


def _decision_audit(db: Session, ctx: AuthContext, action: AgentAction, verb: str, extra: dict[str, Any] | None = None) -> None:
    agent = get_agent(action.agent_key)
    title = (action.final_payload or action.payload or {}).get("title") or action.kind
    runner.audit(db, ctx.workspace_id, actor_id=ctx.member_id, title=f"Agent action {verb}",
                 summary=f"{_member_name(db, ctx.member_id)} {verb} \"{title}\" from {agent.title if agent else action.agent_key}.",
                 payload={"type": "AGENT_ACTION_DECIDED", "action_id": action.id, "agent": action.agent_key, "decision": verb, **(extra or {})},
                 outcome="warning" if verb in ("rejected", "undone") else "success")


# --------------------------------------------------------------------------------------------- metrics
def ai_metrics(db: Session, settings: Settings | None, workspace_id: str | None, since: datetime, now: datetime) -> dict[str, Any]:
    """Shared-subscription AI usage: calls today / this hour, cache hits, tokens, equivalent cost, how often AI was needed."""
    base = select(func.count()).select_from(AIUsageRecord)
    calls_today = db.scalar(base.where(AIUsageRecord.created_at >= ist_day_start(now), AIUsageRecord.outcome != CACHE_HIT)) or 0
    calls_hour = db.scalar(base.where(AIUsageRecord.created_at >= ist_hour_start(now), AIUsageRecord.outcome != CACHE_HIT)) or 0
    hits_today = db.scalar(base.where(AIUsageRecord.created_at >= ist_day_start(now), AIUsageRecord.outcome == CACHE_HIT)) or 0
    tokens = db.execute(select(func.coalesce(func.sum(AIUsageRecord.input_tokens), 0), func.coalesce(func.sum(AIUsageRecord.output_tokens), 0))
                        .where(AIUsageRecord.created_at >= ist_day_start(now))).one()
    cost = db.scalar(select(func.coalesce(func.sum(AgentRun.ai_cost_usd), 0)).where(AgentRun.queued_at >= ist_day_start(now))) or 0
    per_agent: dict[str, dict[str, int]] = {}
    for key, counts in db.execute(select(AgentRun.agent_key, AgentRun.counts).where(AgentRun.queued_at >= since)):
        if not isinstance(counts, dict) or not counts.get("aiNeeded"):
            continue
        m = per_agent.setdefault(key, {"aiNeeded": 0, "aiUsed": 0, "aiCacheHits": 0, "aiFallback": 0})
        for k in m:
            m[k] += int(counts.get(k) or 0)
    if settings is not None and workspace_id and settings.redis_url:
        live = CallCounter(settings, db, workspace_id).counts()  # the counters the limits are enforced on
        calls_today, calls_hour = max(calls_today, live["day"]), max(calls_hour, live["hour"])
    return {"provider": settings.ai_provider if settings else None, "model": settings.ai_model if settings else None,
            "configured": settings.ai_enabled if settings else None, "callsToday": int(calls_today), "callsThisHour": int(calls_hour),
            "cacheHitsToday": int(hits_today), "dailyLimit": settings.ai_daily_call_limit if settings else None,
            "hourlyLimit": settings.ai_hourly_call_limit if settings else None, "inputTokensToday": int(tokens[0]),
            "outputTokensToday": int(tokens[1]), "equivalentCostUsdToday": round(float(cost), 4),
            "agents": [{"key": k, "title": AGENTS[k].title if k in AGENTS else k, **v} for k, v in sorted(per_agent.items())]}


def metrics(db: Session, *, days: int = 30, settings: Settings | None = None, workspace_id: str | None = None) -> dict[str, Any]:
    now = utcnow()
    since = now - timedelta(days=days)
    per_agent = _metrics(db, since)
    trend_rows = db.execute(select(func.date_trunc("day", AgentFeedback.created_at).label("day"), func.avg(AgentFeedback.edit_distance),
                                   func.count()).where(AgentFeedback.created_at >= since, AgentFeedback.signal.in_(("accept", "modify")))
                            .group_by("day").order_by("day"))
    trend = [{"date": day.date().isoformat(), "avgEditDistance": round(float(avg), 1) if avg is not None else 0.0, "decisions": n}
             for day, avg, n in trend_rows]
    totals = {k: sum((m.get(k) or 0) for m in per_agent.values()) for k in ("proposed", "accepted", "modified", "rejected", "done", "failed", "undone", "pending")}
    decided = totals["accepted"] + totals["modified"] + totals["rejected"]
    executed = totals["done"] + totals["failed"] + totals["undone"]
    edit_rows = db.execute(select(AgentFeedback.edit_distance).where(AgentFeedback.created_at >= since, AgentFeedback.signal.in_(("accept", "modify")),
                                                                     AgentFeedback.edit_distance.is_not(None))).scalars().all()
    waits = [m["medianMinutesToDecide"] for m in per_agent.values() if m.get("medianMinutesToDecide") is not None]
    saved = sum((per_agent.get(k, {}).get("done") or 0) * a.minutes_saved_per_action for k, a in AGENTS.items())
    last_eval = db.scalars(select(AgentEvalRun).order_by(AgentEvalRun.started_at.desc()).limit(1)).first()
    return {
        "days": days, "generatedAt": now.isoformat(),
        "totals": {**totals,
                   "acceptanceRate": round((totals["accepted"] + totals["modified"]) / decided, 3) if decided else None,
                   "completionRate": round(totals["done"] / executed, 3) if executed else None,
                   "avgEditDistance": round(sum(edit_rows) / len(edit_rows), 1) if edit_rows else None,
                   "medianMinutesToDecide": round(median(waits), 1) if waits else None,
                   "timeSavedMinutesEstimate": round(saved, 1)},
        "editDistanceTrend": trend,
        "agents": [{"key": k, "title": AGENTS[k].title if k in AGENTS else k, **{x: y for x, y in m.items() if x != "byStatus"}}
                   for k, m in sorted(per_agent.items())],
        "lastEval": _eval_run_out(last_eval) if last_eval else None,
        "ai": ai_metrics(db, settings, workspace_id, since, now),
    }


# ------------------------------------------------------------------------------------------ evaluation
def _eval_run_out(r: AgentEvalRun) -> dict[str, Any]:
    return {"id": r.id, "agentKey": r.agent_key, "status": r.status, "provider": r.provider, "startedAt": _iso(r.started_at),
            "finishedAt": _iso(r.finished_at), "total": r.total, "passed": r.passed, "failed": r.failed, "results": r.results or []}


def _check(agent: Agent, case_input: dict[str, Any], expected: dict[str, Any]) -> tuple[bool, list[str], list[str]]:
    actions = agent.plan(None, case_input)  # type: ignore[arg-type]
    fps = [a.fingerprint or "" for a in actions]
    problems: list[str] = []
    if "maxActions" in expected and len(actions) > int(expected["maxActions"]):
        problems.append(f"expected at most {expected['maxActions']} action(s), got {len(actions)}")
    for fp in expected.get("fingerprints") or []:
        if fp not in fps:
            problems.append(f"missing {fp}")
    for kind in expected.get("kinds") or []:
        if kind not in {a.kind for a in actions}:
            problems.append(f"no {kind} action")
    for fp in expected.get("absentFingerprints") or []:
        if fp in fps:
            problems.append(f"unexpected {fp}")
    return not problems, problems, fps


def list_eval(db: Session) -> dict[str, Any]:
    cases = [{"id": c.id, "agentKey": c.agent_key, "name": c.name, "expected": c.expected, "active": c.active, "builtIn": False}
             for c in db.scalars(select(AgentEvalCase).order_by(AgentEvalCase.agent_key, AgentEvalCase.name))]
    builtin = [{"id": f"builtin:{a.key}:{i}", "agentKey": a.key, "name": c["name"], "expected": c["expected"], "active": True, "builtIn": True}
               for a in AGENTS.values() if a.implemented for i, c in enumerate(a.golden_cases())]
    runs = [_eval_run_out(r) for r in db.scalars(select(AgentEvalRun).order_by(AgentEvalRun.started_at.desc()).limit(20))]
    return {"cases": builtin + cases, "runs": runs}


def run_eval(db: Session, settings: Settings, ctx: AuthContext, agent_key: str | None = None) -> dict[str, Any]:
    """Runs the built-in golden cases and this workspace's cases against each implemented agent's ``plan``. Deterministic
    agents need no AI provider; agents that need AI will run against the fake provider here (Phase 1+)."""
    if agent_key:
        _agent_or_404(agent_key)
    run = AgentEvalRun(id=runner.new_id("agev_"), workspace_id=ctx.workspace_id, agent_key=agent_key, status="running",
                       provider="none", triggered_by=ctx.member_id, started_at=utcnow(), results=[])
    db.add(run)
    results: list[dict[str, Any]] = []
    for key, agent in AGENTS.items():
        if (agent_key and key != agent_key) or not agent.implemented:
            continue
        cases = [(c["name"], c["input"], c["expected"], True) for c in agent.golden_cases()]
        cases += [(c.name, c.input, c.expected, False) for c in db.scalars(
            select(AgentEvalCase).where(AgentEvalCase.agent_key == key, AgentEvalCase.active.is_(True)))]
        for name, case_input, expected, builtin in cases:
            try:
                ok, problems, fps = _check(agent, case_input, expected)
            except Exception as exc:  # noqa: BLE001 — a broken case is a failed case, not a 500
                ok, problems, fps = False, [f"{exc.__class__.__name__}: {exc}"[:300]], []
            results.append({"agentKey": key, "name": name, "builtIn": builtin, "passed": ok, "problems": problems, "fingerprints": fps})
    run.results = results
    run.total, run.passed = len(results), sum(1 for r in results if r["passed"])
    run.failed = run.total - run.passed
    run.status, run.finished_at = "succeeded", utcnow()
    db.flush()
    runner.audit(db, ctx.workspace_id, actor_id=ctx.member_id, title="Agent evaluation run",
                 summary=f"{_member_name(db, ctx.member_id)} ran the agent evaluation: {run.passed}/{run.total} passed.",
                 payload={"type": "AGENT_EVAL_RUN", "eval_run_id": run.id, "passed": run.passed, "total": run.total}, to="/agents/metrics",
                 icon="fact_check", outcome="success" if not run.failed else "warning")
    return _eval_run_out(run)


# ------------------------------------------------------------------------------------------ knowledge base
def _kb_names(db: Session, rows: list[Any]) -> dict[str, str]:
    ids = {i for r in rows for i in (r.created_by, r.approved_by) if i}
    return {m.id: m.name for m in db.scalars(select(TeamMember).where(TeamMember.id.in_(ids)))} if ids else {}


def knowledge(db: Session, ctx: AuthContext, key: str) -> dict[str, Any]:
    """``GET /agents/{key}/knowledge``: the agent's active entries, every version, and its pending KB proposals."""
    from app.models import AgentKnowledge

    from .knowledge import KB_TOOL, ensure_seeded, entry_out

    agent = _agent_or_404(key)
    row = runner.ensure_agents(db, ctx.workspace_id)[key]
    ensure_seeded(db, ctx.workspace_id, agent, row.settings)
    rows = list(db.scalars(select(AgentKnowledge).where(AgentKnowledge.workspace_id == ctx.workspace_id, AgentKnowledge.owner_agent_key == key)
                           .order_by(AgentKnowledge.key, AgentKnowledge.version.desc())))
    names = _kb_names(db, rows)
    order = {e["key"]: i for i, e in enumerate(agent.knowledge_seed(dict(row.settings or {})))}
    active = sorted((entry_out(r, names) for r in rows if r.status == "active"), key=lambda e: (order.get(e["key"], len(order)), e["key"]))
    pending = [action_out(a) for a in db.scalars(select(AgentAction).where(AgentAction.agent_key == key, AgentAction.kind == KB_TOOL,
                                                                           AgentAction.status == "proposed").order_by(AgentAction.created_at.desc()))]
    return {"agentKey": key, "entries": active, "history": [entry_out(r, names) for r in rows], "pending": pending,
            "canEdit": ctx.can("settings:manage")}


def _kb_audit(db: Session, ctx: AuthContext, agent: Agent, verb: str, row: Any, event: str) -> None:
    runner.audit(db, ctx.workspace_id, actor_id=ctx.member_id, title=f"{agent.title} knowledge {verb}",
                 summary=f"{_member_name(db, ctx.member_id)} {verb} {row.key} (v{row.version}) in the {agent.title} agent's knowledge base.",
                 payload={"type": event, "agent": agent.key, "entry": row.id, "key": row.key, "version": row.version}, to="/agents", icon="menu_book")


def edit_knowledge(db: Session, ctx: AuthContext, key: str, entry_key: str, body: dict[str, Any], kind: str | None, note: str | None) -> dict[str, Any]:
    """A person's edit: a new active version (source manual, approved by that person); the old version is retired."""
    from .knowledge import new_version

    agent = _agent_or_404(key)
    try:
        row, _previous = new_version(db, ctx.workspace_id, key, entry_key, body=body, source="manual", kind=kind,
                                     created_by=ctx.member_id, approved_by=ctx.member_id, note=note)
    except ValueError as exc:
        raise UnprocessableError(str(exc)) from None
    _kb_audit(db, ctx, agent, "edited", row, "AGENT_KNOWLEDGE_EDITED")
    return knowledge(db, ctx, key)


def _owned_or_404(db: Session, ctx: AuthContext, key: str, entry_id: str) -> Any:
    from .knowledge import KnowledgeOwnershipError, owned_row

    try:
        row = owned_row(db, ctx.workspace_id, key, entry_id)
    except KnowledgeOwnershipError:
        row = None  # another agent's entry: not visible through this agent
    if row is None:
        raise NotFoundError("Knowledge entry", entry_id)
    return row


def retire_knowledge(db: Session, ctx: AuthContext, key: str, entry_id: str) -> dict[str, Any]:
    """Retire the active entry: the agent falls back to its code default for that key."""
    agent = _agent_or_404(key)
    row = _owned_or_404(db, ctx, key, entry_id)
    if row.status != "active":
        raise ConflictError("Only the active version can be retired.")
    row.status = "retired"
    db.flush()
    _kb_audit(db, ctx, agent, "retired", row, "AGENT_KNOWLEDGE_RETIRED")
    return knowledge(db, ctx, key)


def restore_knowledge(db: Session, ctx: AuthContext, key: str, entry_id: str) -> dict[str, Any]:
    """Make an older (or retired) version the active one again; the current active version is retired."""
    from .knowledge import activate

    agent = _agent_or_404(key)
    row = _owned_or_404(db, ctx, key, entry_id)
    if row.status == "active":
        raise ConflictError("This version is already active.")
    row, _current = activate(db, ctx.workspace_id, key, entry_id, approved_by=ctx.member_id)
    _kb_audit(db, ctx, agent, "restored", row, "AGENT_KNOWLEDGE_RESTORED")
    return knowledge(db, ctx, key)
