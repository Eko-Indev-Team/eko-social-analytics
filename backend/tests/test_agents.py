"""Agents harness (docs/AGENTS_PLAN.md Phase 0): autonomy levels, approval-required tools, limits, dedupe, idempotent
execution, the per-agent lock, the kill switch, edit-distance feedback, the /agents API with RBAC, and workspace isolation.

A fake agent and two fake tools are registered for these tests only (removed afterwards)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import registry, runner, schedule, service, tools
from app.agents.base import Agent, ProposedAction
from app.agents.tools import Tool, in_quiet_hours
from app.core.tenancy import bind_workspace
from app.models import Agent as AgentRow, AgentAction, AgentFeedback, AgentRun, TeamMember, User, Workspace
from app.services.auth import hash_password

from .conftest import DEV_WORKSPACE, TEST_PASSWORD, api, make_settings

CALLS: dict[str, list[Any]] = {"echo": [], "send": [], "undo": []}


def _echo_run(ctx, payload):
    CALLS["echo"].append(payload)
    return {"echoed": payload.get("title"), "undo": {"token": "t1"}}


def _send_run(ctx, payload):
    CALLS["send"].append(payload)
    return {"sent": True}


def _undo(ctx, payload, undo):
    CALLS["undo"].append(undo)
    return {"reverted": True}


ECHO = Tool(name="test_echo", risk="low", permission="write", requires_approval=False, description="test", run=_echo_run,
            dry_run=lambda c, p: {}, undo=_undo, editable_fields=("title", "body"))
SEND = Tool(name="test_send", risk="high", permission="write", requires_approval=True, description="test", run=_send_run,
            dry_run=lambda c, p: {})
ADMIN_TOOL = Tool(name="test_admin_only", risk="medium", permission="settings:manage", requires_approval=True, description="test",
                  run=_send_run, dry_run=lambda c, p: {})


class FakeAgent(Agent):
    key = "test_fake"
    title = "Fake agent"
    description = "Test only."
    tools = ("test_echo", "test_send", "test_admin_only")
    implemented = True
    default_schedule = "every 15m"
    default_limits = {"dedupe_hours": 24}
    proposals: list[ProposedAction] = []

    def plan(self, ctx, snapshot):
        return list(self.proposals)


def _p(fp: str, *, kind: str = "test_echo", risk: str = "low", title: str = "Hello world") -> ProposedAction:
    return ProposedAction(kind=kind, payload={"title": title, "body": "Body text"}, rationale=f"because {fp}",
                          evidence=[{"label": "x", "value": 1, "source": "test"}], confidence=0.9, risk=risk, fingerprint=fp)


@pytest.fixture
def fake_agent():
    for tool in (ECHO, SEND, ADMIN_TOOL):
        tools.register(tool)
    agent = registry.register_agent(FakeAgent())
    FakeAgent.proposals = []
    for calls in CALLS.values():
        calls.clear()
    yield agent
    registry.AGENTS.pop(agent.key, None)
    for tool in (ECHO, SEND, ADMIN_TOOL):
        tools.unregister(tool.name)


@pytest.fixture
def settings(db_url):
    return make_settings(db_url)


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


def _configure(db: Session, key: str, **values) -> AgentRow:
    row = runner.ensure_agents(db, DEV_WORKSPACE)[key]
    for name, value in values.items():
        setattr(row, name, value)
    db.flush()
    return row


def _actions(db: Session, run_id: str) -> list[AgentAction]:
    return list(db.scalars(select(AgentAction).where(AgentAction.run_id == run_id).order_by(AgentAction.fingerprint)))


# ------------------------------------------------------------------------------------------------- pure
@pytest.mark.parametrize(("level", "tool", "risk", "expected"), [
    (0, ECHO, "low", "suggest"), (0, SEND, "high", "suggest"),
    (1, ECHO, "low", "approval"),
    (2, ECHO, "low", "auto"), (2, ECHO, "medium", "approval"), (2, SEND, "low", "approval"),
    (3, ECHO, "high", "auto"), (3, SEND, "low", "approval"), (3, ADMIN_TOOL, "low", "approval"),
])
def test_decide_per_autonomy_level(level, tool, risk, expected):
    assert runner.decide(level, tool, risk) == expected


def test_levenshtein():
    assert service.levenshtein("kitten", "sitting") == 3
    assert service.levenshtein("", "abc") == 3
    assert service.levenshtein("same", "same") == 0


def test_schedule_parsing_and_due():
    now = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)  # 08:30 IST, a Wednesday
    assert schedule.validate(" Every 15M ") == "every 15m"
    with pytest.raises(schedule.ScheduleError):
        schedule.validate("every 1m")
    with pytest.raises(schedule.ScheduleError):
        schedule.validate("sometimes")
    assert schedule.is_due("every 15m", None, now)
    assert not schedule.is_due("every 15m", now - timedelta(minutes=5), now)
    assert schedule.is_due("every 15m", now - timedelta(minutes=14), now)  # 10% slack
    assert schedule.is_due("daily 08:00", now - timedelta(hours=2), now)
    assert not schedule.is_due("daily 08:00", now - timedelta(minutes=10), now)
    assert schedule.is_due("weekly wed 08:00", now - timedelta(days=1), now)
    assert not schedule.is_due("weekly mon 08:00", now - timedelta(days=1), now)
    assert not schedule.is_due(None, None, now)


def test_quiet_hours_wrap_midnight():
    quiet = {"quiet_hours": {"start": "22:00", "end": "07:00"}}
    assert in_quiet_hours(quiet, datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc))      # 22:30 IST
    assert in_quiet_hours(quiet, datetime(2026, 12, 2, 0, 30, tzinfo=timezone.utc))      # 06:00 IST
    assert not in_quiet_hours(quiet, datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc))   # 11:30 IST
    assert not in_quiet_hours({}, datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc))


# ---------------------------------------------------------------------------------------- autonomy (DB)


def test_l1_waits_for_approval(ws, settings, fake_agent):
    _configure(ws, "test_fake", enabled=True, autonomy_level=1)
    FakeAgent.proposals = [_p("a"), _p("b", kind="test_send")]
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    assert run.status == "succeeded" and run.counts["proposed"] == 2 and run.counts["autoExecuted"] == 0
    assert {a.status for a in _actions(ws, run.id)} == {"proposed"}
    assert CALLS["echo"] == [] and CALLS["send"] == []
    assert run.context_snapshot["harness"]["autonomyLevel"] == 1
    assert {d["outcome"] for d in run.context_snapshot["harness"]["decisions"]} == {"awaiting_approval"}


def test_l2_auto_executes_low_risk_only_and_never_approval_tools(ws, settings, fake_agent):
    _configure(ws, "test_fake", enabled=True, autonomy_level=2)
    FakeAgent.proposals = [_p("a"), _p("b", risk="medium"), _p("c", kind="test_send", risk="low")]
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    by_fp = {a.fingerprint: a for a in _actions(ws, run.id)}
    assert by_fp["a"].status == "done" and by_fp["a"].result == {"echoed": "Hello world"} and by_fp["a"].undo == {"token": "t1"}
    assert by_fp["b"].status == "proposed" and by_fp["c"].status == "proposed"
    assert len(CALLS["echo"]) == 1 and CALLS["send"] == []


def test_l3_auto_executes_everything_except_approval_required_tools(ws, settings, fake_agent):
    _configure(ws, "test_fake", enabled=True, autonomy_level=3)
    FakeAgent.proposals = [_p("a", risk="high"), _p("b", kind="test_send", risk="low")]
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    by_fp = {a.fingerprint: a for a in _actions(ws, run.id)}
    assert by_fp["a"].status == "done"
    assert by_fp["b"].status == "proposed" and by_fp["b"].requires_approval
    assert CALLS["send"] == []


def test_l0_only_suggests_and_cannot_be_approved(ws, settings, fake_agent, client):
    _configure(ws, "test_fake", enabled=True, autonomy_level=0)
    FakeAgent.proposals = [_p("a")]
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    action = _actions(ws, run.id)[0]
    assert action.status == "proposed" and action.autonomy_level == 0
    ws.commit()
    listed = client.get(api("/agents/actions")).json()
    assert next(a for a in listed if a["id"] == action.id)["suggestionOnly"] is True
    res = client.post(api(f"/agents/actions/{action.id}/approve"))
    assert res.status_code == 409 and CALLS["echo"] == []
    assert client.post(api(f"/agents/actions/{action.id}/reject"), json={"reason": "not useful"}).status_code == 200


# --------------------------------------------------------------------------------- limits, dedupe, locks
def test_limits_cap_actions_per_run_and_per_day(ws, settings, fake_agent):
    _configure(ws, "test_fake", enabled=True, autonomy_level=1, limits={"max_actions_per_run": 2})
    FakeAgent.proposals = [_p("a"), _p("b"), _p("c")]
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    assert run.counts["proposed"] == 2 and run.counts["overLimit"] == 1
    _configure(ws, "test_fake", limits={"max_actions_per_run": 10, "daily_action_cap": 3})
    FakeAgent.proposals = [_p("d"), _p("e")]
    run2 = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    assert run2.counts["proposed"] == 1 and run2.counts["overLimit"] == 1


def test_same_issue_is_not_raised_twice(ws, settings, fake_agent):
    _configure(ws, "test_fake", enabled=True, autonomy_level=2)
    FakeAgent.proposals = [_p("same-issue")]
    first = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    second = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    assert first.counts["proposed"] == 1 and second.counts["proposed"] == 0 and second.counts["deduplicated"] == 1
    assert len(CALLS["echo"]) == 1


def test_execution_is_idempotent(ws, settings, fake_agent):
    _configure(ws, "test_fake", enabled=True, autonomy_level=1)
    FakeAgent.proposals = [_p("a")]
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    action = _actions(ws, run.id)[0]
    action.status = "approved"
    ws.flush()
    assert runner.execute_action(ws, settings, action.id).status == "done"
    assert runner.execute_action(ws, settings, action.id).status == "done"
    assert len(CALLS["echo"]) == 1


def test_per_agent_lock_returns_the_active_run(ws, fake_agent):
    _configure(ws, "test_fake", enabled=True)
    run, created = runner.enqueue_run(ws, DEV_WORKSPACE, "test_fake", trigger="manual")
    again, created_again = runner.enqueue_run(ws, DEV_WORKSPACE, "test_fake", trigger="schedule")
    assert created and not created_again and again.id == run.id


def test_disabled_paused_not_implemented_and_missing_sources_do_nothing(ws, settings, fake_agent):
    FakeAgent.proposals = [_p("a")]
    _configure(ws, "test_fake", enabled=False)
    assert runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake").status == "cancelled"
    _configure(ws, "test_fake", enabled=True, paused_reason="Paused by test")
    assert runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake").status == "cancelled"
    _configure(ws, "test_fake", paused_reason=None)
    FakeAgent.required_sources = ("whatsapp",)
    try:
        run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
        assert run.status == "skipped_not_configured" and "whatsapp" in run.error
    finally:
        FakeAgent.required_sources = ()
    stub_key = _a_stub()
    if stub_key is None:  # every agent is built
        return
    stub = runner.run_agent(ws, settings, DEV_WORKSPACE, stub_key)
    assert stub.status == "cancelled"  # stubs stay disabled
    _configure(ws, stub_key, enabled=True)
    stub = runner.run_agent(ws, settings, DEV_WORKSPACE, stub_key)
    assert stub.status == "skipped_not_configured" and stub.error == "not_implemented_yet"
    assert not ws.scalars(select(AgentAction).where(AgentAction.agent_key == stub_key)).all()


def _a_stub() -> str | None:
    """Any agent that is still a Phase 0 stub (others are being built in Phase 1)."""
    return next((k for k, a in registry.AGENTS.items() if not a.implemented and k != "test_fake"), None)


def test_tick_queues_due_agents_and_expires_old_proposals(ws, settings, fake_agent, connection):
    _configure(ws, "test_fake", enabled=True, autonomy_level=1, last_run_at=None)
    FakeAgent.proposals = [_p("tick")]
    old = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    stale = _actions(ws, old.id)[0]
    stale.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    _configure(ws, "test_fake", last_run_at=datetime.now(timezone.utc) - timedelta(hours=1))
    ws.commit()
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    result = runner.tick(factory, settings)
    assert result["expired"] >= 1 and result["queued"] >= 1
    ws.expire_all()
    assert ws.get(AgentAction, stale.id).status == "expired"


# ------------------------------------------------------------------------------------ API: decisions
def _proposed(ws, settings, *proposals, level: int = 1) -> list[AgentAction]:
    _configure(ws, "test_fake", enabled=True, autonomy_level=level)
    FakeAgent.proposals = list(proposals)
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake")
    ws.commit()
    return _actions(ws, run.id)


def test_approve_executes_once_and_records_feedback(ws, settings, fake_agent, client_as):
    action = _proposed(ws, settings, _p("a"))[0]
    editor = client_as("usr-ananya")
    res = editor.post(api(f"/agents/actions/{action.id}/approve"))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "done" and body["decidedBy"] == "usr-ananya" and body["canUndo"] is True
    assert editor.post(api(f"/agents/actions/{action.id}/approve")).status_code == 409
    assert len(CALLS["echo"]) == 1
    fb = ws.scalars(select(AgentFeedback).where(AgentFeedback.action_id == action.id)).all()
    assert [(f.signal, f.edit_distance) for f in fb] == [("accept", 0)]


def test_modify_stores_final_payload_and_edit_distance(ws, settings, fake_agent, client_as):
    action = _proposed(ws, settings, _p("a", title="Hello world"))[0]
    editor = client_as("usr-ananya")
    res = editor.post(api(f"/agents/actions/{action.id}/modify"), json={"payload": {"title": "Hello there"}})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["finalPayload"]["title"] == "Hello there" and body["finalPayload"]["body"] == "Body text" and body["status"] == "done"
    assert CALLS["echo"][-1]["title"] == "Hello there"
    fb = ws.scalars(select(AgentFeedback).where(AgentFeedback.action_id == action.id)).one()
    assert fb.signal == "modify" and fb.edit_distance == service.levenshtein("Hello world", "Hello there") == 5
    # Only the tool's editable fields can change.
    other = _proposed(ws, settings, _p("b"))[0]
    assert editor.post(api(f"/agents/actions/{other.id}/modify"), json={"payload": {"severity": "urgent"}}).status_code == 422


def test_reject_with_reason_and_undo(ws, settings, fake_agent, client_as):
    first, second = _proposed(ws, settings, _p("a"), _p("b"))
    editor = client_as("usr-ananya")
    rejected = editor.post(api(f"/agents/actions/{first.id}/reject"), json={"reason": "Wrong account"}).json()
    assert rejected["status"] == "rejected" and rejected["result"] == {"reason": "Wrong account"}
    assert editor.post(api(f"/agents/actions/{first.id}/undo")).status_code == 409
    editor.post(api(f"/agents/actions/{second.id}/approve"))
    undone = editor.post(api(f"/agents/actions/{second.id}/undo"))
    assert undone.status_code == 200 and undone.json()["status"] == "undone"
    assert CALLS["undo"] == [{"token": "t1"}]
    signals = ws.scalars(select(AgentFeedback.signal).where(AgentFeedback.agent_key == "test_fake")).all()
    assert sorted(signals) == ["accept", "reject", "undo"]


def test_kill_switch_disables_and_cancels(ws, settings, fake_agent, client_as):
    actions = _proposed(ws, settings, _p("a"), _p("b"))
    queued, _ = runner.enqueue_run(ws, DEV_WORKSPACE, "test_fake", trigger="schedule")
    ws.commit()
    admin = client_as("usr-rahul")
    res = admin.post(api("/agents/test_fake/kill"))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["cancelledRuns"] == 1 and body["cancelledActions"] == 2
    assert body["agent"]["enabled"] is False and "kill switch" in body["agent"]["pausedReason"]
    ws.expire_all()
    assert {ws.get(AgentAction, a.id).status for a in actions} == {"expired"}
    assert ws.get(AgentRun, queued.id).status == "cancelled"
    assert runner.run_agent(ws, settings, DEV_WORKSPACE, "test_fake").status == "cancelled"


# --------------------------------------------------------------------------------------------- API: RBAC
def test_rbac_members_read_editors_decide_admins_manage(ws, settings, fake_agent, viewer_client, client_as):
    action, admin_only = _proposed(ws, settings, _p("a"), _p("b", kind="test_admin_only"))
    viewer, editor, admin = viewer_client, client_as("usr-ananya"), client_as("usr-rahul")
    for path in ("/agents", "/agents/actions", "/agents/runs", "/agents/metrics", "/agents/eval", "/agents/test_fake/runs"):
        assert viewer.get(api(path)).status_code == 200, path
    assert viewer.post(api(f"/agents/actions/{action.id}/approve")).status_code == 403
    assert viewer.post(api(f"/agents/actions/{action.id}/reject"), json={}).status_code == 403
    for method, path, body in (("patch", "/agents/test_fake", {"autonomyLevel": 2}), ("post", "/agents/test_fake/run", None),
                               ("post", "/agents/test_fake/kill", None), ("post", "/agents/eval/run", {})):
        assert getattr(editor, method)(api(path), json=body).status_code == 403, path
    # A tool whose permission is higher than Editor needs that permission to approve.
    denied = editor.post(api(f"/agents/actions/{admin_only.id}/approve"))
    assert denied.status_code == 403 and denied.json()["error"]["details"] == {"required": "settings:manage"}
    assert admin.post(api(f"/agents/actions/{admin_only.id}/approve")).json()["status"] == "done"
    assert admin.patch(api("/agents/test_fake"), json={"autonomyLevel": 2, "schedule": "every 30m"}).status_code == 200
    assert admin.post(api("/agents/eval/run"), json={}).status_code == 200


def test_settings_validation(ws, fake_agent, client_as):
    admin = client_as("usr-rahul")
    if (stub_key := _a_stub()) is not None:
        assert admin.patch(api(f"/agents/{stub_key}"), json={"enabled": True}).status_code == 409  # not built yet
    assert admin.patch(api("/agents/ops_watchdog"), json={"autonomyLevel": 5}).status_code == 422
    assert admin.patch(api("/agents/ops_watchdog"), json={"schedule": "whenever"}).status_code == 422
    assert admin.patch(api("/agents/ops_watchdog"), json={"limits": {"made_up": 1}}).status_code == 422
    assert admin.patch(api("/agents/ops_watchdog"), json={"limits": {"quiet_hours": {"start": "25:00", "end": "07:00"}}}).status_code == 422
    ok = admin.patch(api("/agents/ops_watchdog"), json={"limits": {"daily_action_cap": 10}, "paused": True})
    assert ok.status_code == 200 and ok.json()["limits"]["daily_action_cap"] == 10 and ok.json()["status"] == "paused"
    assert admin.patch(api("/agents/nope"), json={"enabled": False}).status_code == 404


def test_list_agents_reports_all_ten_with_sources(client):
    agents = client.get(api("/agents")).json()
    assert [a["key"] for a in agents][:9] == ["lead_followup", "engagement_responder", "ads_watchdog", "campaign_planner", "creative_studio",
                                              "compliance_guard", "content_scheduler", "reporter", "funnel_roi"]
    by_key = {a["key"]: a for a in agents}
    ops = by_key["ops_watchdog"]
    assert ops["implemented"] and ops["enabled"] and ops["autonomyLevel"] == 2 and ops["schedule"] == "every 15m" and ops["status"] == "active"
    assert all(not a["enabled"] for k, a in by_key.items() if k != "ops_watchdog")  # every other agent starts disabled
    stubs = [a for a in agents if not a["implemented"]]
    assert all(a["status"] == "not_implemented" for a in stubs)
    assert all(a["status"] == "disabled" for a in agents if a["implemented"] and a["key"] != "ops_watchdog")
    assert by_key["reporter"]["autonomyLevel"] == 2


def test_run_now_and_eval_via_api(client):
    res = client.post(api("/agents/ops_watchdog/run"))
    assert res.status_code == 200 and res.json()["status"] == "succeeded", res.text
    run = client.get(api(f"/agents/runs/{res.json()['id']}")).json()
    assert "harness" in run["contextSnapshot"] and "notes" in run["contextSnapshot"]
    ev = client.post(api("/agents/eval/run"), json={"agentKey": "ops_watchdog"}).json()
    assert ev["total"] >= 5 and ev["passed"] == ev["total"], ev["results"]
    metrics = client.get(api("/agents/metrics")).json()
    assert set(metrics["totals"]) >= {"acceptanceRate", "completionRate", "avgEditDistance", "medianMinutesToDecide", "timeSavedMinutesEstimate"}
    assert metrics["lastEval"]["id"] == ev["id"]


# ----------------------------------------------------------------------------------------- isolation
def test_other_workspace_actions_are_invisible(connection, ws, settings, fake_agent, client):
    other = "ws-agents-other"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=other, name="Other", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 11, 1),
                        reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1),
                        baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        s.flush()
        s.add(User(id="usr_agents_other", email="o@other.example", name="O", password_hash=hash_password(TEST_PASSWORD)))
        s.flush()
        s.add(TeamMember(id="mem-agents-other", workspace_id=other, user_id="usr_agents_other", name="O", email="o@other.example", role="Owner",
                         access="Owner", status="active", last_active_label="now"))
        s.commit()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, other)
        row = runner.ensure_agents(s, other)["test_fake"]
        row.enabled, row.autonomy_level = True, 1
        FakeAgent.proposals = [_p("secret", title="Other workspace secret")]
        run = runner.run_agent(s, settings, other, "test_fake")
        foreign = s.scalars(select(AgentAction).where(AgentAction.run_id == run.id)).one()
        foreign_id, run_id = foreign.id, run.id
        s.commit()
    assert all(a["id"] != foreign_id for a in client.get(api("/agents/actions?status=all")).json())
    assert client.post(api(f"/agents/actions/{foreign_id}/approve")).status_code == 404
    assert client.get(api(f"/agents/runs/{run_id}")).status_code == 404
    assert all(r["id"] != run_id for r in client.get(api("/agents/runs")).json())
    assert CALLS["echo"] == []
