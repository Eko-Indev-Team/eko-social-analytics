"""``lead_followup`` (Team A): real lead rows in → call tasks / DMs / hand-overs out; reminders at 24 h and 72 h then stop;
not-qualified stops; daily lead cap and quiet hours; dedupe; the four tools (dry_run, run, undo); isolation."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agents import runner, tools_leads
from app.agents.lead_followup import LeadFollowup
from app.agents.tools import ToolError, get_tool
from app.core.tenancy import bind_workspace
from app.models import AdsLead, AdsMetaAd, AgentAction, Conversation, InstagramConnection, Lead, Notification, TeamMember, Workspace
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api, make_settings

KEY = "lead_followup"


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    db_session.execute(delete(Lead))  # the seeded demo leads would add their own proposals (rolled back after the test)
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url)


def _noon(days: float = 0) -> datetime:
    """12:00 IST today (outside the default 21:00–09:00 quiet hours) plus ``days``."""
    today = utcnow().astimezone(timezone.utc).date()
    return datetime(today.year, today.month, today.day, 6, 30, tzinfo=timezone.utc) + timedelta(days=days)


def _members(ws) -> list[TeamMember]:
    return list(ws.scalars(select(TeamMember).where(TeamMember.status == "active").order_by(TeamMember.id)))


def _configure(ws, *, autonomy: int = 1, settings: dict | None = None, limits: dict | None = None):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)[KEY]
    row.enabled, row.autonomy_level = True, autonomy
    row.settings = {**(row.settings or {}), **(settings or {})}
    row.limits = limits or {}
    ws.flush()
    return row


def _run(ws, settings, now):
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, KEY, now=now)
    assert run.status == "succeeded", run.error
    return run, {a.fingerprint: a for a in ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id))}


def _approve(ws, settings, action, now):
    action.status = "approved"
    ws.flush()
    done = runner.execute_action(ws, settings, action.id, now=now)
    assert done.status == "done", done.result
    return done


def _ad(ws):
    ad = AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="ad_lf_1", campaign_id="c_lf", campaign_name="Bihar Kiosk Nov", status="ACTIVE",
                   channel="lead_form", metrics={"spend": 1000}, last_seen_at=utcnow())
    ws.add(ad)
    ws.flush()
    return ad


def _ad_lead(ws, meta_id="ml_lf_1", **values):
    values.setdefault("created_time", utcnow().strftime("%Y-%m-%dT%H:%M:%S+0000"))
    lead = AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id=meta_id, ad_id="ad_lf_1", name="Ramesh Kumar", phone="+91 98765 43210",
                   platform="facebook", answers={}, **values)
    ws.add(lead)
    ws.flush()
    return lead


def _ig_lead(ws, lead_id="lead_lf_1", **values):
    values.setdefault("qualification_status", "needs_info")
    values.setdefault("status", "new")
    lead = Lead(id=lead_id, workspace_id=DEV_WORKSPACE, campaign_id="sbi-csp-october", name="Sunita Devi", handle=f"{lead_id}_h",
                location="Patna", score=50, source="comment", last_contact_label="—", first_message="मुझे कियोस्क चाहिए",
                **values)
    ws.add(lead)
    ws.flush()
    return lead


# ------------------------------------------------------------------------------------------------ plan / run
def test_no_leads_no_actions(ws, settings):
    _configure(ws)
    run, actions = _run(ws, settings, _noon())
    assert actions == {} and run.counts["proposed"] == 0
    assert any("No leads" in n for n in run.context_snapshot["notes"])
    assert any("not configured" in n for n in run.context_snapshot["notes"])  # DMs


def test_missing_info_becomes_a_call_task_in_the_leads_language_with_evidence(ws, settings):
    _configure(ws)
    _ig_lead(ws, pincode_match=True, can_invest=None, education_ok=None)
    _run_, actions = _run(ws, settings, _noon())
    action = actions["lf:ig:lead_lf_1:ask:education+investment:first"]
    assert action.kind == "create_call_task" and action.status == "proposed" and action.requires_approval  # L1 waits
    assert action.payload["language"] == "hi" and "पढ़ाई" in action.payload["body"] and "पिन" not in action.payload["body"]
    assert action.payload["href"] == "/leads?lead=ig:lead_lf_1" and action.payload["channel"] == "call_task"
    labels = {e["label"]: e["value"] for e in action.evidence}
    assert labels["Missing"] == "education, investment" and labels["Last contact"] == "—"
    assert "Qualification" in labels and "Reasons" in labels and "Lead" in labels
    assert "98765" not in str(action.payload) and "98765" not in str(action.evidence)  # no phone in clear


def test_waits_24h_after_the_lead_catchers_private_reply(ws, settings):
    """One contact owner at a time: the Comment lead catcher just wrote to this person, so no call task for 24 h."""
    _configure(ws)
    _ig_lead(ws, pincode_match=True, can_invest=None, education_ok=None)  # handle "lead_lf_1_h"
    now = _noon()
    ws.add(AgentAction(id="aga_lc_pr1", workspace_id=DEV_WORKSPACE, agent_key="lead_catcher", kind="send_private_reply",
                       payload={"commentId": "igcm_x", "originalComment": {"platform": "instagram", "author": "@Lead_LF_1_h"}},
                       rationale="t", evidence=[], risk="medium", status="done", requires_approval=True, autonomy_level=1,
                       target_type="instagram_comment", target_id="igcm_x", executed_at=now - timedelta(hours=3)))
    ws.flush()
    run, actions = _run(ws, settings, now)
    assert actions == {}
    assert run.context_snapshot["leads"][0]["privateReplyAt"] is not None
    _later, later = _run(ws, settings, now + timedelta(hours=22))  # 25 h after the private reply
    assert "lf:ig:lead_lf_1:ask:education+investment:first" in later


def test_esaf_pitch_and_english_default_for_ad_leads(ws, settings):
    _configure(ws, settings={"defaultLanguage": "en"})
    _ad(ws)
    _ad_lead(ws, qualification_status="esaf_pitch", pincode_match=False, education_ok=True, can_invest=True)
    _run_, actions = _run(ws, settings, _noon())
    action = actions["lf:ad:ml_lf_1:esaf:first"]
    assert action.kind == "create_call_task" and "ESAF" in action.payload["body"] and action.payload["language"] == "en"
    assert "Ramesh" not in action.payload["body"]  # ad-lead names are PII behind ads:leads


def test_qualified_lead_is_assigned_round_robin_and_marked_export_ready(ws, settings):
    callers = [m.id for m in _members(ws)][:2]
    _configure(ws, settings={"callers": callers})
    _ig_lead(ws, "lead_lf_q1", qualification_status="sbi_strong", pincode_match=True, education_ok=True, can_invest=True)
    _ig_lead(ws, "lead_lf_q2", qualification_status="esaf_strong", pincode_match=False, education_ok=True, esaf_response="yes", can_invest=False)
    now = _noon()
    _run_, actions = _run(ws, settings, now)
    a1, a2 = actions["lf:ig:lead_lf_q1:assign"], actions["lf:ig:lead_lf_q2:assign"]
    assert {a1.payload["assigneeId"], a2.payload["assigneeId"]} == set(callers)  # round-robin
    handover = actions["lf:ig:lead_lf_q1:handover"]
    done = _approve(ws, settings, a1, now)
    assert done.result["assigneeId"] == a1.payload["assigneeId"] and ws.get(Notification, done.result["notificationId"]) is not None
    assert "Assigned to" in ws.get(Lead, "lead_lf_q1").notes
    _approve(ws, settings, handover, now)
    assert ws.get(Lead, "lead_lf_q1").status == "qualified"
    _run2, again = _run(ws, settings, now + timedelta(hours=1))
    assert not any(fp.startswith("lf:ig:lead_lf_q1") for fp in again)  # already assigned and handed over


def test_no_callers_still_marks_handover(ws, settings):
    _configure(ws, settings={"callers": []})
    _ig_lead(ws, qualification_status="sbi_strong", pincode_match=True, education_ok=True, can_invest=True)
    run, actions = _run(ws, settings, _noon())
    assert set(actions) == {"lf:ig:lead_lf_1:handover"}
    assert any("No callers configured" in n for n in run.context_snapshot["notes"])


def test_reminders_at_24h_and_72h_then_stop(ws, settings):
    _configure(ws)
    _ad(ws)
    _ad_lead(ws, qualification_status="needs_info", pincode_match=None, education_ok=True, can_invest=True)
    t0 = _noon()
    _r, a = _run(ws, settings, t0)
    _approve(ws, settings, a["lf:ad:ml_lf_1:ask:pincode:first"], t0)
    _r, a = _run(ws, settings, t0 + timedelta(hours=12))
    assert a == {}  # too early
    _r, a = _run(ws, settings, t0 + timedelta(hours=25))
    r24 = a["lf:ad:ml_lf_1:ask:pincode:reminder_24h"]
    assert r24.payload["body"].startswith("याद") or r24.payload["body"].startswith("Reminder")
    _approve(ws, settings, r24, t0 + timedelta(hours=25))
    _r, a = _run(ws, settings, t0 + timedelta(hours=50))
    assert a == {}
    _r, a = _run(ws, settings, t0 + timedelta(hours=73))
    _approve(ws, settings, a["lf:ad:ml_lf_1:ask:pincode:reminder_72h"], t0 + timedelta(hours=73))
    _r, a = _run(ws, settings, t0 + timedelta(hours=120))
    assert a == {}  # three contacts: stop


def test_a_reply_that_fills_a_field_starts_a_new_request(ws, settings):
    _configure(ws)
    _ad(ws)
    lead = _ad_lead(ws, qualification_status="needs_info", pincode_match=None, education_ok=None, can_invest=True)
    t0 = _noon()
    _r, a = _run(ws, settings, t0)
    _approve(ws, settings, a["lf:ad:ml_lf_1:ask:pincode+education:first"], t0)
    lead.education_ok = True  # staff recorded the answer
    ws.flush()
    _r, a = _run(ws, settings, t0 + timedelta(hours=2))
    assert "lf:ad:ml_lf_1:ask:pincode:first" in a


def test_stops_on_not_qualified_lost_and_not_interested(ws, settings):
    _configure(ws)
    _ig_lead(ws, "lead_lf_nq", qualification_status="not_qualified", education_ok=False)
    _ig_lead(ws, "lead_lf_lost", status="lost", pincode_match=None)
    _ig_lead(ws, "lead_lf_ni", pincode_match=None, education_ok=True, can_invest=True)
    t0 = _noon()
    _r, a = _run(ws, settings, t0)
    assert set(a) == {"lf:ig:lead_lf_ni:ask:pincode:first"}
    action = a["lf:ig:lead_lf_ni:ask:pincode:first"]
    action.status, action.result = "rejected", {"reason": "Lead said not interested"}
    ws.flush()
    _r, a = _run(ws, settings, t0 + timedelta(days=3))
    assert a == {}


def test_quiet_hours_and_daily_lead_cap(ws, settings):
    _configure(ws, limits={"max_leads_per_day": 1})
    _ig_lead(ws, "lead_lf_c1", pincode_match=None, education_ok=True, can_invest=True)
    _ig_lead(ws, "lead_lf_c2", pincode_match=None, education_ok=True, can_invest=True)
    night = _noon() + timedelta(hours=11)  # 23:00 IST
    run, a = _run(ws, settings, night)
    assert a == {} and run.context_snapshot["quietNow"] is True
    run, a = _run(ws, settings, _noon())
    assert len(a) == 1 and run.context_snapshot["maxLeadsPerDay"] == 1


def test_one_open_proposal_per_lead_and_kind(ws, settings):
    _configure(ws, limits={"dedupe_hours": 0})  # even without the fingerprint window
    _ig_lead(ws, pincode_match=None, education_ok=True, can_invest=True)
    _r, a = _run(ws, settings, _noon())
    assert len(a) == 1
    _r, again = _run(ws, settings, _noon() + timedelta(hours=1))
    assert again == {}


def test_dm_is_planned_only_with_permission_and_a_recipient_and_always_needs_approval():
    agent = LeadFollowup()
    lead = {"key": "ig:x1", "platform": "instagram", "name": "Asha", "handle": "asha", "qualification": "needs_info", "pincodeMatch": None,
            "educationOk": True, "canInvest": True, "language": "en", "history": [], "recipientId": "17841400000"}
    base = {"observedAt": _noon().isoformat(), "callers": [], "settings": {"templates": {}}, "leadsTouchedToday": [], "maxLeadsPerDay": 5}
    planned = agent.plan(None, {**base, "dmReady": True, "leads": [lead]})
    assert [p.kind for p in planned] == ["send_instagram_dm"] and planned[0].payload["body"].startswith("Hi Asha")
    assert [p.kind for p in agent.plan(None, {**base, "dmReady": False, "leads": [lead]})] == ["create_call_task"]
    assert [p.kind for p in agent.plan(None, {**base, "dmReady": True, "leads": [{**lead, "recipientId": None}]})] == ["create_call_task"]
    tool = get_tool("send_instagram_dm")
    assert tool.requires_approval and runner.decide(3, tool, "low") == "approval"


def test_edited_templates_are_used():
    agent = LeadFollowup()
    lead = {"key": "ad:t1", "qualification": "esaf_pitch", "pincodeMatch": False, "educationOk": True, "canInvest": True, "language": "en", "history": []}
    snap = {"observedAt": _noon().isoformat(), "callers": [], "dmReady": False, "leadsTouchedToday": [], "maxLeadsPerDay": 5, "leads": [lead],
            "settings": {"templates": {"esaf_pitch": {"en": "Hello {name}, ESAF works with zero investment. {unknown}"}}}}
    body = agent.plan(None, snap)[0].payload["body"]
    assert body == "Hello there, ESAF works with zero investment. {unknown}"


def test_golden_cases_pass():
    agent = LeadFollowup()
    for case in agent.golden_cases():
        planned = agent.plan(None, case["input"])
        fps = [p.fingerprint for p in planned]
        expected = case["expected"]
        if "maxActions" in expected:
            assert len(fps) <= expected["maxActions"], case["name"]
        for fp in expected.get("fingerprints", []):
            assert fp in fps, case["name"]
        for kind in expected.get("kinds", []):
            assert kind in [p.kind for p in planned], case["name"]


# ------------------------------------------------------------------------------------------------- tools
def _ctx(ws, settings, now=None, limits=None):
    from app.agents.base import AgentContext

    return AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=now or _noon(), limits=limits or {})


def test_call_task_dry_run_run_undo(ws, settings):
    _ig_lead(ws)
    member = _members(ws)[0]
    ctx = _ctx(ws, settings)
    tool = get_tool("create_call_task")
    payload = {"leadKey": "ig:lead_lf_1", "title": "Ask for PIN", "body": "Call and ask for the PIN code", "assigneeId": member.id}
    assert tool.dry_run(ctx, payload) == {"leadKey": "ig:lead_lf_1", "note": True, "inApp": True, "assignee": member.name}
    result = tool.run(ctx, payload)
    assert result["noted"] and "Call task: Ask for PIN" in ws.get(Lead, "lead_lf_1").notes
    assert result["emailSkipped"] == "disabled"  # NOTIFICATIONS_EMAIL_ENABLED is off
    undone = tool.undo(ctx, payload, result["undo"])
    assert undone["notificationRemoved"] and undone["noteRemoved"] and not (ws.get(Lead, "lead_lf_1").notes or "")
    with pytest.raises(ToolError):
        tool.run(ctx, {**payload, "leadKey": "ig:missing"})


def test_assign_and_handover_tools(ws, settings):
    _ad(ws)
    _ad_lead(ws)
    ctx = _ctx(ws, settings)
    member = _members(ws)[0]
    assign = get_tool("assign_lead")
    assert assign.dry_run(ctx, {"leadKey": "ad:ml_lf_1", "assigneeId": member.id})["ok"]
    with pytest.raises(ToolError):
        assign.run(ctx, {"leadKey": "ad:ml_lf_1", "assigneeId": "nobody"})
    result = assign.run(ctx, {"leadKey": "ad:ml_lf_1", "assigneeId": member.id})
    assert result["assigneeName"] == member.name and result["noted"] is False  # ad leads have no notes column
    assert assign.undo(ctx, {}, result["undo"])["notificationRemoved"]
    _ig_lead(ws)
    handover = get_tool("mark_handover")
    res = handover.run(ctx, {"leadKey": "ig:lead_lf_1", "qualification": "sbi_strong"})
    assert res["exportReady"] and ws.get(Lead, "lead_lf_1").status == "qualified"
    assert handover.undo(ctx, {}, res["undo"])["statusRestored"] and ws.get(Lead, "lead_lf_1").status == "new"


def test_dm_tool_not_configured_quiet_hours_and_send(ws, settings, db_url, monkeypatch):
    _ig_lead(ws)
    tool = get_tool("send_instagram_dm")
    payload = {"leadKey": "ig:lead_lf_1", "body": "Hi Sunita, please share your PIN code.", "recipientId": "1784"}
    ctx = _ctx(ws, settings)
    with pytest.raises(ToolError, match="not_configured"):
        tool.run(ctx, payload)
    assert tool.dry_run(ctx, payload)["wouldSend"] is False
    ws.add(InstagramConnection(id="igc_lf_dm", workspace_id=DEV_WORKSPACE, ig_user_id="ig-lf", username="eko", status="connected",
                               granted_scopes=["instagram_business_basic", "instagram_business_manage_messages"], connected_at=utcnow()))
    ws.flush()
    with pytest.raises(ToolError, match="recipient"):
        tool.run(ctx, {**payload, "recipientId": None})
    quiet = _ctx(ws, settings, now=_noon() + timedelta(hours=11), limits={"quiet_hours": {"start": "21:00", "end": "09:00"}})
    with pytest.raises(ToolError, match="Quiet hours"):
        tool.run(quiet, payload)
    sent = []
    monkeypatch.setattr(tools_leads, "_send_dm", lambda c, conn, rid, text: sent.append((conn.id, rid, text)) or "mid_1")
    # Batch 8: the messaging flag and Meta's reply window apply to approved agent DMs too.
    with pytest.raises(ToolError, match="messaging_disabled"):
        tool.run(ctx, payload)
    ctx = _ctx(ws, make_settings(db_url, messaging_enabled=True))
    with pytest.raises(ToolError, match="no_customer_message"):
        tool.run(ctx, payload)
    conv = Conversation(id="mcv_lfdm0001", workspace_id=DEV_WORKSPACE, platform="instagram", account_ref="igc_lf_dm",
                        account_external_id="ig-lf", participant_id="1784", last_inbound_at=ctx.now - timedelta(hours=30),
                        last_message_at=ctx.now - timedelta(hours=30))
    ws.add(conv)
    ws.flush()
    with pytest.raises(ToolError, match="outside_window"):
        tool.run(ctx, payload)
    assert tool.dry_run(ctx, payload)["wouldSend"] is False and sent == []
    conv.last_inbound_at = ctx.now - timedelta(hours=2)
    ws.flush()
    result = tool.run(ctx, payload)
    assert result["sent"] and result["messageId"] == "mid_1" and sent == [("igc_lf_dm", "1784", payload["body"])]
    assert tool.undo is None


# --------------------------------------------------------------------------------------------- API + isolation
def test_enable_via_api_and_settings_patch(client_as):
    admin = client_as("usr-rahul")
    res = admin.patch(api("/agents/lead_followup"), json={"enabled": True, "limits": {"max_leads_per_day": 20},
                                                           "settings": {"callers": [], "defaultLanguage": "en"}})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["enabled"] and body["limits"]["max_leads_per_day"] == 20 and body["settings"]["defaultLanguage"] == "en"
    # Since phase 2 the message templates live in the agent's own knowledge base, not in settings.
    assert "templates" not in body["settings"]
    kb = admin.get(api("/agents/lead_followup/knowledge"))
    assert kb.status_code == 200, kb.text
    assert "template.ask_missing" in {e["key"] for e in kb.json()["entries"]}
    refused = admin.patch(api("/agents/lead_followup"), json={"settings": {"templates": {"ask_missing": "x"}}})
    assert refused.status_code == 422, refused.text


def test_other_workspace_leads_are_not_seen(connection, ws, settings):
    other = "ws-lf-other"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=other, name="Other", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 11, 1),
                        reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1),
                        baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        s.commit()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, other)
        s.add(AdsMetaAd(workspace_id=other, ad_id="ad_other", campaign_id="c", status="ACTIVE", channel="lead_form", metrics={}, last_seen_at=utcnow()))
        s.add(AdsLead(workspace_id=other, meta_lead_id="ml_other", ad_id="ad_other", qualification_status="needs_info", answers={},
                      created_time=utcnow().strftime("%Y-%m-%dT%H:%M:%S+0000")))
        s.commit()
    _configure(ws)
    run, actions = _run(ws, settings, _noon())
    assert not any("ml_other" in fp for fp in actions)
    assert all(not lead["key"].endswith("ml_other") for lead in run.context_snapshot["leads"])
