"""Phase 2 (docs/AGENTS_PLAN.md §2b (d)): every agent has its own knowledge base. Agents read only their own active
entries (recorded on the run and on each action), seeds are lazy and never overwrite, an agent changes its knowledge
only through an approved ``propose_kb_change``, and people edit it on ``/agents/{key}/knowledge``."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import registry, runner
from app.agents.base import Agent, AgentContext, ProposedAction
from app.agents.knowledge import (KB_TOOL, Knowledge, KnowledgeOwnershipError, ensure_seeded, for_agent, kb_proposal, new_version,
                                  seed_for)
from app.agents.registry import AGENTS
from app.core.tenancy import bind_workspace
from app.models import AgentAction, AgentKnowledge

from .conftest import DEV_WORKSPACE, api, make_settings


class KbProbe(Agent):
    key = "test_kb_probe"
    title = "KB probe"
    description = "Test only."
    tools = ("notify",)
    implemented = True
    default_schedule = "every 15m"
    default_limits = {"dedupe_hours": 24}
    proposals: list[ProposedAction] = []

    def knowledge_seed(self, saved_settings):
        return [{"kind": "template", "key": "template.greeting", "body": {"text": saved_settings.get("greeting") or "Namaste"}},
                {"kind": "rule", "key": "rule.no_numbers", "body": {"text": "Never promise an income figure."}}]

    def collect(self, ctx):
        return {"greeting": for_agent(ctx, self).body("template.greeting", {}).get("text")}

    def plan(self, ctx, snapshot):
        return list(self.proposals)


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def probe():
    agent = registry.register_agent(KbProbe())
    KbProbe.proposals = []
    yield agent
    registry.AGENTS.pop(agent.key, None)


def _rows(db, owner, key=None):
    q = select(AgentKnowledge).where(AgentKnowledge.owner_agent_key == owner)
    if key:
        q = q.where(AgentKnowledge.key == key)
    return list(db.scalars(q.order_by(AgentKnowledge.key, AgentKnowledge.version)))


def _run(ws, settings, key, level=2):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)[key]
    row.enabled, row.autonomy_level = True, level
    ws.flush()
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, key)
    assert run.status == "succeeded", run.error
    return run, list(ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id)))


# ------------------------------------------------------------------------------------------------- pure
def test_every_agent_has_its_own_seed():
    for key, agent in AGENTS.items():
        entries = seed_for(agent, {})
        assert entries, key
        assert len({e["key"] for e in entries}) == len(entries), key
        # Text knowledge that moved out of settings is not a default setting any more (one place each).
        assert not set(agent.knowledge_settings_keys) & set(agent.default_settings), key


def test_memory_fallback_reads_only_its_own_entries(probe):
    kb = for_agent(AgentContext(db=None, settings=None, workspace_id=DEV_WORKSPACE, now=None, agent=None), probe)
    assert kb.body("template.greeting") == {"text": "Namaste"}
    assert kb.used == [{"id": "seed:template.greeting", "key": "template.greeting", "version": 1}]
    with pytest.raises(KnowledgeOwnershipError):
        kb.entries(owner="engagement_responder")
    with pytest.raises(KnowledgeOwnershipError):
        kb.get("template.reply", owner="lead_catcher")
    # A context bound to another agent's knowledge is refused.
    other = AgentContext(db=None, settings=None, workspace_id=DEV_WORKSPACE, now=None, agent=None,
                         knowledge=Knowledge.from_seed(AGENTS["lead_catcher"]))
    with pytest.raises(KnowledgeOwnershipError):
        for_agent(other, probe)


# ------------------------------------------------------------------------------------------------- database
def test_seeding_is_lazy_idempotent_and_never_overwrites(ws, probe):
    assert ensure_seeded(ws, DEV_WORKSPACE, probe, {"greeting": "Hello"}) == 2
    assert ensure_seeded(ws, DEV_WORKSPACE, probe, {}) == 0
    rows = _rows(ws, probe.key)
    assert [(r.key, r.version, r.status, r.source) for r in rows] == [("rule.no_numbers", 1, "active", "seed"),
                                                                       ("template.greeting", 1, "active", "seed")]
    assert rows[1].body == {"text": "Hello"}  # the saved setting became the seed
    new_version(ws, DEV_WORKSPACE, probe.key, "template.greeting", body={"text": "Ram Ram"}, source="manual")
    rows[0].status = "retired"
    ws.flush()
    assert ensure_seeded(ws, DEV_WORKSPACE, probe, {}) == 0  # no overwrite, no re-adding a retired key
    kb = Knowledge.load(ws, DEV_WORKSPACE, probe)
    assert kb.keys == ["template.greeting"] and kb.body("template.greeting") == {"text": "Ram Ram"}


def test_only_one_active_version_per_key(ws, probe):
    ensure_seeded(ws, DEV_WORKSPACE, probe, {})
    ws.add(AgentKnowledge(id="akb_dup", workspace_id=DEV_WORKSPACE, owner_agent_key=probe.key, kind="rule", key="rule.no_numbers",
                          body={"text": "x"}, version=2, status="active", source="manual"))
    with pytest.raises(IntegrityError):
        ws.flush()
    ws.rollback()


def test_run_records_the_knowledge_it_used(ws, db_url, probe):
    KbProbe.proposals = [ProposedAction(kind="notify", payload={"title": "Hi", "body": "b", "severity": "standard"}, rationale="r",
                                        evidence=[], confidence=0.9, risk="low", fingerprint="kb:n1")]
    run, actions = _run(ws, make_settings(db_url), probe.key)
    greeting = _rows(ws, probe.key, "template.greeting")[0]
    assert run.context_snapshot["kb"] == [{"id": greeting.id, "key": "template.greeting", "version": 1}]
    used = [e for e in actions[0].evidence if e["label"] == "Knowledge used"]
    assert used and used[0]["kb"] == run.context_snapshot["kb"] and used[0]["value"] == "template.greeting v1"


def test_propose_approve_activates_and_undo_restores(ws, db_url, probe, client_as):
    ensure_seeded(ws, DEV_WORKSPACE, probe, {})
    kb = Knowledge.load(ws, DEV_WORKSPACE, probe)
    KbProbe.proposals = [kb_proposal(kb, "change", "template.greeting", body={"text": "Namaskar"}, reason="Leads reply more to it")]
    run, actions = _run(ws, make_settings(db_url), probe.key, level=3)
    (action,) = [a for a in actions if a.kind == KB_TOOL]
    assert action.status == "proposed" and action.requires_approval  # L3 still waits for a person
    assert action.payload["before"] == {"text": "Namaste"} and action.payload["after"] == {"text": "Namaskar"}
    ws.commit()
    assert client_as("usr-ananya").post(api(f"/agents/actions/{action.id}/approve")).status_code == 403  # Editors cannot
    admin = client_as("usr-rahul")
    res = admin.post(api(f"/agents/actions/{action.id}/approve"))
    assert res.status_code == 200 and res.json()["status"] == "done", res.text
    ws.expire_all()
    rows = _rows(ws, probe.key, "template.greeting")
    assert [(r.version, r.status, r.source) for r in rows] == [(1, "retired", "seed"), (2, "active", "learned")]
    assert rows[1].approved_by == "usr-rahul" and rows[1].action_id == action.id and rows[1].note == "Leads reply more to it"
    undone = admin.post(api(f"/agents/actions/{action.id}/undo"))
    assert undone.status_code == 200 and undone.json()["status"] == "undone", undone.text
    ws.expire_all()
    assert [(r.version, r.status) for r in _rows(ws, probe.key, "template.greeting")] == [(1, "active"), (2, "retired")]


def test_another_agents_knowledge_is_refused(ws, db_url, probe, client_as):
    ensure_seeded(ws, DEV_WORKSPACE, AGENTS["lead_catcher"], {})
    foreign = _rows(ws, "lead_catcher")[0]
    KbProbe.proposals = [
        ProposedAction(kind=KB_TOOL, payload={"owner": "lead_catcher", "op": "change", "key": foreign.key, "body": {"en": "x"}, "reason": "r"},
                       rationale="r", evidence=[], confidence=0.6, risk="medium", fingerprint="kb:foreign-owner"),
        ProposedAction(kind=KB_TOOL, payload={"op": "retire", "key": foreign.key, "entryId": foreign.id, "reason": "r"},
                       rationale="r", evidence=[], confidence=0.6, risk="medium", fingerprint="kb:foreign-entry"),
    ]
    run, actions = _run(ws, make_settings(db_url), probe.key)
    outcomes = {d["fingerprint"]: d["outcome"] for d in run.context_snapshot["harness"]["decisions"]}
    assert outcomes["kb:foreign-owner"] == "not_owner"
    (entry_action,) = actions
    ws.commit()
    res = client_as("usr-rahul").post(api(f"/agents/actions/{entry_action.id}/approve"))
    assert res.json()["status"] == "failed" and "belongs to lead_catcher" in res.json()["result"]["error"]
    ws.expire_all()
    assert ws.get(AgentKnowledge, foreign.id).status == "active"


# ------------------------------------------------------------------------------------------------- API
def test_knowledge_api_reads_edits_retires_and_restores(client_as, viewer_client):
    viewer = viewer_client
    listed = viewer.get(api("/agents/engagement_responder/knowledge"))
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["canEdit"] is False and body["pending"] == []
    assert {e["key"] for e in body["entries"]} >= {"template.application", "template.complaint"}
    assert all(e["source"] == "seed" and e["version"] == 1 and e["status"] == "active" for e in body["entries"])
    assert viewer.post(api("/agents/engagement_responder/knowledge"), json={"key": "template.application", "body": {"en": "x"}}).status_code == 403

    admin = client_as("usr-rahul")
    app_entry = next(e for e in body["entries"] if e["key"] == "template.application")
    edited = admin.post(api("/agents/engagement_responder/knowledge"),
                        json={"key": "template.application", "body": {**app_entry["body"], "en": "Apply at the link in our bio."}, "note": "Shorter"})
    assert edited.status_code == 200, edited.text
    now = next(e for e in edited.json()["entries"] if e["key"] == "template.application")
    assert (now["version"], now["source"], now["approvedBy"], now["approvedByName"]) == (2, "manual", "usr-rahul", now["approvedByName"])
    assert now["approvedByName"] and now["body"]["en"] == "Apply at the link in our bio."
    assert [h["status"] for h in edited.json()["history"] if h["key"] == "template.application"] == ["active", "retired"]

    retired = admin.post(api(f"/agents/engagement_responder/knowledge/{now['id']}/retire"))
    assert retired.status_code == 200 and "template.application" not in {e["key"] for e in retired.json()["entries"]}
    restored = admin.post(api(f"/agents/engagement_responder/knowledge/{app_entry['id']}/restore"))
    back = next(e for e in restored.json()["entries"] if e["key"] == "template.application")
    assert back["id"] == app_entry["id"] and back["version"] == 1

    # An entry is reachable only through the agent that owns it.
    assert admin.post(api(f"/agents/lead_catcher/knowledge/{app_entry['id']}/retire")).status_code == 404
    assert admin.post(api("/agents/engagement_responder/knowledge"), json={"key": "template.new", "body": {"en": "x"}}).status_code == 422
