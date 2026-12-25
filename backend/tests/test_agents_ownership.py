"""One owner for every job (owner decision 2026-12-25, docs/AGENTS_PLAN.md §2b): every tool belongs to one agent (or to
the small shared set), the runner refuses a proposal that uses another agent's tool or touches a comment / lead another
agent already acted on, and every notification says which agent sent it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import registry, runner, tools
from app.agents.base import Agent, ProposedAction
from app.agents.registry import AGENTS, SHARED_TOOLS, ToolOwnershipError, owner_check, tool_owners
from app.core.tenancy import bind_workspace
from app.models import AgentAction, Notification
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, make_settings


class OwnerProbe(Agent):
    key = "test_owner_probe"
    title = "Owner probe"
    description = "Test only."
    tools = ("notify", "create_task", "reply_instagram_comment")  # the last one is the engagement responder's
    implemented = True
    default_schedule = "every 15m"
    default_limits = {"dedupe_hours": 24}
    proposals: list[ProposedAction] = []

    def plan(self, ctx, snapshot):
        return list(self.proposals)


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def probe():
    agent = registry.register_agent(OwnerProbe())
    OwnerProbe.proposals = []
    yield agent
    registry.AGENTS.pop(agent.key, None)


def _run(ws, settings, key):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)[key]
    row.enabled, row.autonomy_level = True, 2
    ws.flush()
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, key)
    assert run.status == "succeeded", run.error
    return run, list(ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id)))


def _note(fp: str, **kw) -> ProposedAction:
    return ProposedAction(kind="notify", payload={"title": f"Note {fp}", "body": "b", "severity": "standard"}, rationale="r",
                          evidence=[], confidence=0.9, risk="low", fingerprint=fp, **kw)


# ------------------------------------------------------------------------------------------------- pure
def test_every_tool_of_the_real_agents_has_exactly_one_owner():
    owners = tool_owners()  # raises ToolOwnershipError on an overlap
    for key, agent in AGENTS.items():
        for kind in agent.tools:
            assert kind in SHARED_TOOLS or owners[kind] == key, (key, kind)
            assert owner_check(agent, kind) is None, (key, kind)
    # Team messages, plus (phase 2) propose_kb_change, which changes only the proposing agent's OWN knowledge base and
    # always waits for a person: none of them acts on a Meta object, lead or post.
    assert SHARED_TOOLS == {"notify", "create_task", "propose_kb_change"}
    for agent in AGENTS.values():
        assert owner_check(agent, "propose_kb_change") is None, agent.key


def test_two_agents_declaring_one_tool_is_an_error():
    class A(Agent):
        key, tools = "a", ("pause_ad", "notify")

    class B(Agent):
        key, tools = "b", ("pause_ad", "notify")

    with pytest.raises(ToolOwnershipError, match="pause_ad"):
        tool_owners({"a": A(), "b": B()})
    assert tool_owners({"a": A()}) == {"pause_ad": "a"}  # shared tools have no single owner


# ------------------------------------------------------------------------------------------------- runner
def test_runner_refuses_a_tool_the_agent_does_not_own(ws, db_url, probe):
    OwnerProbe.proposals = [
        ProposedAction(kind="reply_instagram_comment", payload={"commentId": "igcm_x", "message": "hi"}, rationale="r", evidence=[],
                       confidence=0.9, risk="low", fingerprint="probe:reply", target_type="instagram_comment", target_id="igcm_x"),
        ProposedAction(kind="pause_ad", payload={"adId": "ad1"}, rationale="r", evidence=[], confidence=0.9, risk="medium",
                       fingerprint="probe:pause"),  # not declared at all
    ]
    run, actions = _run(ws, make_settings(db_url), probe.key)
    assert actions == [] and run.counts["refused"] == 2
    outcomes = {d["fingerprint"]: d["outcome"] for d in run.context_snapshot["harness"]["decisions"]}
    assert outcomes == {"probe:reply": "not_owner", "probe:pause": "not_owner"}


def test_runner_refuses_a_comment_another_agent_already_acted_on(ws, db_url, probe):
    ws.add(AgentAction(id="aga_claim_1", workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", kind="reply_instagram_comment",
                       payload={}, rationale="t", evidence=[], risk="low", status="done", requires_approval=True, autonomy_level=1,
                       target_type="instagram_comment", target_id="igcm_claimed"))
    old = AgentAction(id="aga_claim_old", workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", kind="reply_instagram_comment",
                      payload={}, rationale="t", evidence=[], risk="low", status="done", requires_approval=True, autonomy_level=1,
                      target_type="instagram_comment", target_id="igcm_old")
    ws.add(old)
    ws.flush()
    old.created_at = utcnow() - timedelta(days=runner.CLAIM_DAYS + 1)  # outside the claim window
    ws.flush()
    OwnerProbe.proposals = [_note("probe:claimed", target_type="instagram_comment", target_id="igcm_claimed"),
                            _note("probe:old", target_type="instagram_comment", target_id="igcm_old"),
                            _note("probe:free", target_type="instagram_comment", target_id="igcm_free"),
                            _note("probe:post", target_type="instagram_post", target_id="igcm_claimed")]  # posts are not claimed
    run, actions = _run(ws, make_settings(db_url), probe.key)
    outcomes = {d["fingerprint"]: d["outcome"] for d in run.context_snapshot["harness"]["decisions"]}
    assert outcomes["probe:claimed"] == "claimed_by:engagement_responder"
    assert {a.fingerprint for a in actions} == {"probe:old", "probe:free", "probe:post"} and run.counts["refused"] == 1


def test_an_agent_may_act_again_on_its_own_target(ws, db_url, probe):
    ws.add(AgentAction(id="aga_claim_own", workspace_id=DEV_WORKSPACE, agent_key=probe.key, kind="notify", payload={}, rationale="t",
                       evidence=[], risk="low", status="done", requires_approval=False, autonomy_level=2, target_type="lead", target_id="ig:l1"))
    ws.flush()
    OwnerProbe.proposals = [_note("probe:own", target_type="lead", target_id="ig:l1")]
    _run_, actions = _run(ws, make_settings(db_url), probe.key)
    assert [a.fingerprint for a in actions] == ["probe:own"]


# ------------------------------------------------------------------------------------------------- notifications
def test_notifications_name_the_agent_that_sent_them(ws, db_url, probe):
    OwnerProbe.proposals = [
        _note("probe:n1"),
        ProposedAction(kind="create_task", payload={"title": "Call back", "body": "b"}, rationale="r", evidence=[], confidence=0.9,
                       risk="low", fingerprint="probe:t1"),
    ]
    _run_, actions = _run(ws, make_settings(db_url), probe.key)
    done = {a.kind: a for a in actions if a.status == "done"}
    assert set(done) == {"notify", "create_task"}, [(a.kind, a.status, a.result) for a in actions]
    for action in done.values():
        note = ws.get(Notification, action.result["notificationId"])
        assert note is not None and note.agent_key == probe.key


def test_tools_registry_is_untouched_by_the_probe(probe):
    assert tools.has_tool("reply_instagram_comment") and tools.has_tool("notify")
