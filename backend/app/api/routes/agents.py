"""``/agents`` — the agents harness API (docs/AGENTS_PLAN.md section 1).

Reading (Members, ``read``):    GET /agents, /agents/metrics, /agents/actions, /agents/runs, /agents/runs/{id},
                                /agents/{key}/runs, /agents/eval, /agents/campaign_planner/lead-target
Deciding (Editors, ``write`` — or the tool's own permission when it is higher):
                                POST /agents/actions/{id}/approve | /modify | /reject | /undo | /copy
Settings (Admins, ``settings:manage``): PATCH /agents/{key}, POST /agents/{key}/run, POST /agents/{key}/kill,
                                POST /agents/eval/run
Knowledge base (phase 2): GET /agents/{key}/knowledge (``read``); POST /agents/{key}/knowledge (a new version),
                                POST /agents/{key}/knowledge/{entry_id}/retire | /restore (``settings:manage``)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import Field

from app.agents import service as svc
from app.api.deps import DB, Ctx, commit, require
from app.schemas.inputs import StrictInput

router = APIRouter(prefix="/agents", tags=["agents"])


class AgentPatchIn(StrictInput):
    enabled: bool | None = None
    autonomy_level: int | None = Field(default=None, ge=0, le=3)
    limits: dict[str, Any] | None = None
    schedule: str | None = Field(default=None, max_length=64)
    settings: dict[str, Any] | None = None
    paused: bool | None = None
    paused_reason: str | None = Field(default=None, max_length=300)


class ModifyIn(StrictInput):
    payload: dict[str, Any]


class RejectIn(StrictInput):
    reason: str | None = Field(default=None, max_length=1000)


class KnowledgeEditIn(StrictInput):
    key: str = Field(min_length=1, max_length=120, pattern=r"^[a-z0-9_.\-]+$")
    kind: str | None = Field(default=None, pattern="^(rule|template|faq|playbook|threshold|example)$")
    body: dict[str, Any]
    note: str | None = Field(default=None, max_length=1000)


class EvalRunIn(StrictInput):
    agent_key: str | None = Field(default=None, max_length=48)


def _dispatcher(request: Request):
    return getattr(request.app.state, "job_dispatcher", None)


# --------------------------------------------------------------------------------------------- reading
@router.get("", summary="Agents with status, autonomy, limits, sources, last run and 7-day metrics")
def list_agents(request: Request, db: DB, ctx: Ctx, _perm=require("read")):
    return commit(db, svc.list_agents(db, request.app.state.settings, ctx.workspace_id))


@router.get("/metrics", summary="Acceptance rate, edit distance trend, time to decide, completion rate, actions per agent")
def agent_metrics(request: Request, db: DB, ctx: Ctx, _perm=require("read"), days: int = Query(30, ge=1, le=365)):
    return svc.metrics(db, days=days, settings=request.app.state.settings, workspace_id=ctx.workspace_id)


@router.get("/actions", summary="The approval inbox (status=proposed by default; status=all or a comma list)")
def list_actions(db: DB, _perm=require("read"), status: str = Query("proposed", max_length=120), agent: str | None = Query(None, max_length=48),
                 limit: int = Query(100, ge=1, le=500)):
    return svc.list_actions(db, status=status, agent=agent, limit=limit)


@router.get("/runs", summary="Recent runs of every agent (the Activity timeline)")
def all_runs(db: DB, _perm=require("read"), limit: int = Query(50, ge=1, le=200)):
    return svc.all_runs(db, limit=limit)


@router.get("/runs/{run_id}", summary="One run with its context snapshot and actions")
def get_run(run_id: str, db: DB, _perm=require("read")):
    return svc.get_run(db, run_id)


@router.get("/eval", summary="Evaluation cases (built-in golden set + workspace cases) and recent evaluation runs")
def list_eval(db: DB, _perm=require("read")):
    return svc.list_eval(db)


@router.get("/reporter/preview", summary="Render the reporter's daily or weekly report without sending it (Team D)")
def reporter_preview(request: Request, db: DB, ctx: Ctx, _perm=require("read"),
                     kind: str = Query("daily", pattern="^(daily|weekly)$")):
    from app.agents.reporter import preview
    from app.services.common import utcnow

    return commit(db, preview(db, request.app.state.settings, ctx.workspace_id, kind, utcnow()))


@router.get("/campaign_planner/lead-target", summary="The weekly lead target Campaign planner plans towards, and where it comes from")
def campaign_planner_lead_target(db: DB, ctx: Ctx, _perm=require("read")):
    from app.agents.campaign_planner import LEAD_TARGET_SOURCE_LABELS, lead_target
    from app.agents import runner

    row = runner.ensure_agents(db, ctx.workspace_id)["campaign_planner"]
    target = lead_target(db, row.settings, workspace_id=ctx.workspace_id)
    return commit(db, {**target, "sourceLabel": LEAD_TARGET_SOURCE_LABELS[target["source"]]})


class ComplianceCheckIn(StrictInput):  # Team B (compliance_guard)
    text: str = Field(max_length=20_000)
    channel: str | None = Field(default=None, pattern="^(public_reply|post|ad|message|email)$")
    audience_language: str | None = Field(default=None, pattern="^(hi|en|hinglish|hindi|english)$")


@router.get("/compliance/rules", summary="The compliance rules in effect for this workspace (defaults + the workspace's edits) (Team B)")
def compliance_rules(db: DB, _perm=require("read")):
    from app.agents.compliance_rules import DEFAULT_RULES, effective_rules, workspace_rules

    return {"rules": workspace_rules(db), "defaults": effective_rules([]), "defaultIds": [r["id"] for r in DEFAULT_RULES]}


@router.post("/compliance/check", summary="Check a text against the compliance rules: block / warn findings (Team B)")
def compliance_check(body: ComplianceCheckIn, db: DB, _perm=require("read")):
    from app.agents.compliance_rules import check_content, summarize, workspace_rules

    context = {"channel": body.channel or "post", "audienceLanguage": body.audience_language}
    return summarize(check_content(body.text, context, workspace_rules(db)))


@router.get("/{key}/runs", summary="Runs of one agent")
def agent_runs(key: str, db: DB, _perm=require("read"), limit: int = Query(50, ge=1, le=200)):
    return svc.list_runs(db, key, limit=limit)


@router.get("/{key}/knowledge", summary="The agent's own knowledge base: active entries, version history, pending proposals")
def agent_knowledge(key: str, db: DB, ctx: Ctx, _perm=require("read")):
    return commit(db, svc.knowledge(db, ctx, key))


# ------------------------------------------------------------------------------------------- decisions
@router.post("/actions/{action_id}/approve", summary="Approve a proposed action (it is executed once)")
def approve(action_id: str, request: Request, db: DB, ctx: Ctx, _perm=require("write")):
    return commit(db, svc.approve(db, request.app.state.settings, ctx, action_id, dispatcher=_dispatcher(request)))


@router.post("/actions/{action_id}/modify", summary="Edit the payload, then approve (the edit distance is recorded)")
def modify(action_id: str, body: ModifyIn, request: Request, db: DB, ctx: Ctx, _perm=require("write")):
    return commit(db, svc.modify(db, request.app.state.settings, ctx, action_id, body.payload, dispatcher=_dispatcher(request)))


@router.post("/actions/{action_id}/reject", summary="Reject a proposed action, with an optional reason")
def reject(action_id: str, body: RejectIn, db: DB, ctx: Ctx, _perm=require("write")):
    return commit(db, svc.reject(db, ctx, action_id, (body.reason or "").strip() or None))


@router.post("/actions/{action_id}/undo", summary="Undo a done action through its tool, when the tool supports it")
def undo(action_id: str, request: Request, db: DB, ctx: Ctx, _perm=require("write")):
    return commit(db, svc.undo(db, request.app.state.settings, ctx, action_id))


@router.post("/actions/{action_id}/copy", status_code=204, summary="Implicit signal: a person copied the proposed text")
def copy_signal(action_id: str, db: DB, ctx: Ctx, _perm=require("read")):
    svc.record_copy(db, ctx, action_id)
    db.commit()


# --------------------------------------------------------------------------------------------- settings
@router.post("/eval/run", summary="Run the evaluation set (Admins)")
def run_eval(body: EvalRunIn, request: Request, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    return commit(db, svc.run_eval(db, request.app.state.settings, ctx, body.agent_key))


@router.patch("/{key}", summary="Enable/disable, autonomy, limits, schedule, settings, pause (Admins)")
def update_agent(key: str, body: AgentPatchIn, request: Request, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    patch = body.model_dump(exclude_unset=True)
    patch = {{"autonomy_level": "autonomyLevel", "paused_reason": "pausedReason"}.get(k, k): v for k, v in patch.items()}
    return commit(db, svc.update_agent(db, request.app.state.settings, ctx, key, patch))


@router.post("/{key}/run", summary="Run now (Admins)")
def run_now(key: str, request: Request, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    return commit(db, svc.run_now(db, request.app.state.settings, ctx, key, dispatcher=_dispatcher(request)))


@router.post("/{key}/knowledge", summary="Edit one knowledge entry: a new active version approved by you (Admins)")
def edit_knowledge(key: str, body: KnowledgeEditIn, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    return commit(db, svc.edit_knowledge(db, ctx, key, body.key, body.body, body.kind, body.note))


@router.post("/{key}/knowledge/{entry_id}/retire", summary="Retire the active version: the agent uses its built-in default (Admins)")
def retire_knowledge(key: str, entry_id: str, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    return commit(db, svc.retire_knowledge(db, ctx, key, entry_id))


@router.post("/{key}/knowledge/{entry_id}/restore", summary="Make an earlier version the active one again (Admins)")
def restore_knowledge(key: str, entry_id: str, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    return commit(db, svc.restore_knowledge(db, ctx, key, entry_id))


@router.post("/{key}/kill", summary="Kill switch: disable and cancel queued runs and open actions (Admins)")
def kill(key: str, request: Request, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    return commit(db, svc.kill(db, request.app.state.settings, ctx, key))
