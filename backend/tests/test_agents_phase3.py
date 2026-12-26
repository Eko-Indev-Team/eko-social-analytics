"""Phase 3 of docs/AGENTS_PLAN.md §2b (2026-12-25): Goal Keeper, Link Keeper, Ad Launcher, DM Responder, and the post
captions moving from the Content scheduler to the Creative studio. Real rows in → actions out; Meta and HTTP are always
mocked (never a live call)."""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import link_keeper, runner, tools_ads, tools_dm
from app.agents.base import AgentContext
from app.agents.knowledge import Knowledge, ensure_seeded
from app.agents.registry import AGENTS, tool_owners
from app.agents.tools import ToolError, get_tool
from app.core.tenancy import bind_workspace
from app.models import (
    AdsStudioDraft, Agent as AgentRow, AgentAction, AgentKnowledge, AgentRun, DirectMessage, FacebookPage, InstagramConnection,
)
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api, make_settings
from .test_ads_studio_rules import TOKEN
from .test_agents_ads import AdsMeta, _reference

NEW = ("goal_keeper", "link_keeper", "ad_launcher", "dm_responder")
IG_ID = "17841400000000077"


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url)


def _enable(db: Session, key: str, autonomy: int = 1, **values):
    row = runner.ensure_agents(db, DEV_WORKSPACE)[key]
    row.enabled, row.autonomy_level = True, autonomy
    if values:
        row.settings = {**(row.settings or {}), **values}
    db.flush()
    return row


def _run(db: Session, settings, key: str):
    run = runner.run_agent(db, settings, DEV_WORKSPACE, key)
    assert run.status == "succeeded", run.error
    return run, list(db.scalars(select(AgentAction).where(AgentAction.run_id == run.id).order_by(AgentAction.created_at, AgentAction.id)))


def _published(db: Session, key: str, snapshot: dict, rid: str):
    """A succeeded run of another agent: its published output."""
    now = utcnow()
    db.add(AgentRun(id=rid, workspace_id=DEV_WORKSPACE, agent_key=key, trigger="manual", status="succeeded", queued_at=now,
                    started_at=now, finished_at=now, counts={}, context_snapshot=snapshot))
    db.flush()


def _ctx(db: Session, settings, **kw) -> AgentContext:
    return AgentContext(db=db, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi", **kw)


# ============================================================================================ registry
def test_new_agents_are_registered_off_at_l1_with_their_own_knowledge_and_golden_cases():
    owners = tool_owners()
    for key in NEW:
        agent = AGENTS[key]
        assert agent.implemented and not agent.default_enabled and agent.default_autonomy == 1, key
        assert agent.knowledge_seed({}), key
        assert agent.golden_cases(), key
        for kind in agent.tools:
            assert owners.get(kind, key) == key or kind in ("notify", "create_task")
    assert owners["send_dm_reply"] == "dm_responder" and owners["launch_campaign_draft"] == "ad_launcher"
    assert owners["write_post_caption"] == "creative_studio"
    assert "write_post_caption" not in AGENTS["content_scheduler"].tools


@pytest.mark.parametrize("kind", ["send_dm_reply", "launch_campaign_draft", "write_post_caption"])
def test_messages_spend_and_captions_always_wait_for_a_person_even_at_l3(kind):
    tool = get_tool(kind)
    assert tool.requires_approval
    assert runner.decide(3, tool, "low") == "approval"


def test_golden_cases_of_the_new_agents_pass():
    from app.agents.service import _check

    for key in (*NEW, "creative_studio", "content_scheduler", "ops_watchdog"):
        agent = AGENTS[key]
        for case in agent.golden_cases():
            ok, failures, _ = _check(agent, case["input"], case["expected"])
            assert ok, (key, case["name"], failures)


# ========================================================================================= goal keeper
def test_goal_moves_to_goal_keeper_seeded_from_funnel_roi_and_funnel_roi_falls_back(ws, settings):
    from app.agents.funnel_roi import goal_settings

    funnel = _enable(ws, "funnel_roi")
    funnel.settings = {**(funnel.settings or {}), "goalAmount": 7_500_000, "goalStart": "2026-10-01", "goalEnd": "2026-12-31"}
    ws.flush()
    # Before the Goal Keeper ever ran: Funnel ROI's old saved values, said in goalSource.
    cfg, targets = goal_settings(ws, funnel.settings, workspace_id=DEV_WORKSPACE)
    assert cfg["goalAmount"] == 7_500_000 and cfg["goalSource"] == "funnel_roi_saved" and targets is None

    _enable(ws, "goal_keeper")
    run, actions = _run(ws, settings, "goal_keeper")
    assert actions == []  # it publishes numbers, never sends
    snap = run.context_snapshot
    assert snap["goal"]["amount"] == 7_500_000  # seeded once from Funnel ROI's saved goal
    assert "weeksLeft" in snap["targets"] and snap["notes"]
    kb = ws.scalar(select(AgentKnowledge).where(AgentKnowledge.owner_agent_key == "goal_keeper", AgentKnowledge.key == "goal.revenue",
                                                AgentKnowledge.status == "active"))
    assert kb is not None and kb.body["amount"] == 7_500_000

    cfg, targets = goal_settings(ws, funnel.settings, workspace_id=DEV_WORKSPACE)
    assert cfg["goalSource"] == "goal_keeper" and cfg["goalAmount"] == 7_500_000 and targets == snap["targets"]


def test_funnel_roi_default_goal_without_any_saved_value(ws):
    from app.agents.funnel_roi import goal_settings

    cfg, _targets = goal_settings(ws, {}, workspace_id=DEV_WORKSPACE)
    assert cfg["goalSource"] == "default" and cfg["goalAmount"] == 10_000_000


def test_api_refuses_a_moved_setting_and_names_its_new_owner(client):
    r = client.patch(api("/agents/funnel_roi"), json={"settings": {"goalAmount": 1}})
    assert r.status_code == 422 and "Goal Keeper" in r.text
    r = client.patch(api("/agents/content_scheduler"), json={"settings": {"captionTemplates": []}})
    assert r.status_code == 422 and "Creative studio" in r.text


# ============================================================================================= captions
def test_caption_templates_seed_into_creative_studio_once(ws):
    scheduler = runner.ensure_agents(ws, DEV_WORKSPACE)["content_scheduler"]
    scheduler.settings = {"captionTemplates": [{"key": "mine", "language": "en", "text": "My own caption {day_name} #EkoIndia"}],
                          "repostTemplate": "{caption} — see {permalink}"}
    ws.flush()
    agent = AGENTS["creative_studio"]
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["creative_studio"]
    ensure_seeded(ws, DEV_WORKSPACE, agent, row.settings)
    kb = Knowledge.load(ws, DEV_WORKSPACE, agent)
    assert kb.bodies("caption.") == {"mine": {"language": "en", "text": "My own caption {day_name} #EkoIndia"}}
    assert kb.body("repost.template")["text"] == "{caption} — see {permalink}"


def test_creative_studio_writes_captions_for_waiting_posts_and_scheduler_uses_the_approved_one(ws, settings):
    waiting = [{"platform": "instagram", "slotKey": "ig:igc_cap:2099-01-02T19", "scheduledAt": "2099-01-02T13:30:00+00:00",
                "dayName": "Friday", "connectionId": "igc_cap", "account": "@eko"}]
    _published(ws, "content_scheduler", {"waitingForCaption": waiting}, "agr_cs_wait")
    _enable(ws, "creative_studio", autonomy=3)
    _run_, actions = _run(ws, settings, "creative_studio")
    captions = [a for a in actions if a.kind == "write_post_caption"]
    assert len(captions) == 1 and captions[0].status == "proposed" and captions[0].requires_approval  # L3 still waits
    caption = captions[0]
    assert caption.payload["slotKey"] == waiting[0]["slotKey"] and caption.payload["caption"]
    # Second run: no duplicate while the first is open.
    _run2, again = _run(ws, settings, "creative_studio")
    assert [a for a in again if a.kind == "write_post_caption"] == []
    # A person approves → the tool records the approved caption (nothing is posted).
    caption.status, caption.decided_by = "approved", "usr-mansi"
    ws.flush()
    done = runner.execute_action(ws, settings, caption.id, member_id="usr-mansi")
    assert done.status == "done" and done.result["approvedCaption"] is True and done.result["caption"] == caption.payload["caption"] and done.result["posted"] is False


def test_write_post_caption_refuses_bad_input(ws, settings):
    tool = get_tool("write_post_caption")
    with pytest.raises(ToolError):
        tool.run(_ctx(ws, settings), {"platform": "tiktok", "caption": "x"})
    with pytest.raises(ToolError):
        tool.run(_ctx(ws, settings), {"platform": "instagram", "caption": "x" * 2300})


# ========================================================================================== DM responder
def _ig_dm(db: Session, scopes=("instagram_business_basic", "instagram_business_manage_messages")):
    db.add(InstagramConnection(id="igc_dm1", workspace_id=DEV_WORKSPACE, ig_user_id=IG_ID, username="eko_dm", status="connected",
                               granted_scopes=list(scopes), connected_at=utcnow()))
    db.flush()


def _dm(db: Session, mid: str, text: str, *, thread="555", direction="in", ago=timedelta(hours=1)):
    db.add(DirectMessage(id=f"dm_{mid}", workspace_id=DEV_WORKSPACE, platform="instagram", account_id=IG_ID, thread_id=thread, mid=mid,
                         direction=direction, text=text, sent_at=utcnow() - ago))
    db.flush()


def test_dm_responder_answers_in_the_senders_language_and_always_waits_for_approval(ws, settings):
    _ig_dm(ws)
    _dm(ws, "m_1", "Mujhe CSP apply karna hai, kaise karein?")
    _dm(ws, "m_old", "hello", thread="777", ago=timedelta(hours=30))  # outside the 24 h window
    _dm(ws, "m_2", "Is this available in my area?", thread="888")
    _dm(ws, "m_3", "Thanks, we will check", thread="888", direction="out", ago=timedelta(minutes=10))  # already answered
    _enable(ws, "dm_responder", autonomy=3)
    run, actions = _run(ws, settings, "dm_responder")
    assert [a.kind for a in actions] == ["send_dm_reply"]
    reply = actions[0]
    assert reply.status == "proposed" and reply.requires_approval and reply.target_type == "dm_thread" and reply.target_id == "instagram:555"
    assert reply.payload["language"] == "hinglish" and "kiosk.eko.in" in reply.payload["text"]
    assert reply.expires_at is not None and reply.expires_at <= utcnow() + timedelta(hours=24)
    assert run.context_snapshot["waitingForPermission"] == []


def test_dm_thread_of_a_lead_follow_up_lead_is_left_alone(ws, settings):
    _ig_dm(ws)
    _dm(ws, "m_lead", "Maine form bhar diya")
    ws.add(AgentAction(id="aga_lf_dm", workspace_id=DEV_WORKSPACE, agent_key="lead_followup", kind="send_instagram_dm", target_type="lead",
                       target_id="ig:lead_x", payload={"threadKey": "instagram:555", "body": "Hi"}, status="proposed", requires_approval=True))
    ws.flush()
    _enable(ws, "dm_responder")
    _run_, actions = _run(ws, settings, "dm_responder")
    assert actions == []


def test_dm_responder_waits_for_meta_permission(ws, settings):
    _ig_dm(ws, scopes=("instagram_business_basic",))
    _dm(ws, "m_np", "apply kaise karein")
    _enable(ws, "dm_responder")
    run, actions = _run(ws, settings, "dm_responder")
    assert actions == [] and run.context_snapshot["waitingForPermission"] == ["instagram_manage_messages"]
    assert run.context_snapshot["unansweredWithoutPermission"] == 1
    from app.agents.service import list_agents

    row = next(a for a in list_agents(ws, settings, DEV_WORKSPACE) if a["key"] == "dm_responder")
    assert row["waitingFor"] == ["instagram_manage_messages"]


def test_send_dm_reply_checks_permission_and_window_then_stores_the_reply(ws, settings, monkeypatch):
    sent: list[tuple] = []
    monkeypatch.setitem(tools_dm.SENDER, "send", lambda ctx, platform, account, thread, text: sent.append((platform, thread, text)) or "mid_out_1")
    tool = get_tool("send_dm_reply")
    payload = {"platform": "instagram", "accountId": IG_ID, "threadId": "555", "text": "Namaste! Yeh form bharein."}
    _ig_dm(ws, scopes=("instagram_business_basic",))
    _dm(ws, "m_w", "hi")
    with pytest.raises(ToolError, match="waiting for Meta permission"):
        tool.run(_ctx(ws, settings), payload)
    ws.get(InstagramConnection, "igc_dm1").granted_scopes = ["instagram_business_manage_messages"]
    ws.flush()
    with pytest.raises(ToolError, match="24-hour"):
        tool.run(_ctx(ws, settings), {**payload, "threadId": "999"})
    out = tool.run(_ctx(ws, settings), payload)
    assert out == {"sent": True, "messageId": "mid_out_1", "platform": "instagram", "threadKey": "instagram:555"}
    assert sent == [("instagram", "555", "Namaste! Yeh form bharein.")]
    stored = ws.scalar(select(DirectMessage).where(DirectMessage.mid == "mid_out_1"))
    assert stored.direction == "out" and stored.thread_id == "555"


def test_messenger_permission_is_pages_messaging(ws):
    ws.add(FacebookPage(id="fbp_dm1", workspace_id=DEV_WORKSPACE, page_id="1049000000000077", name="Eko", status="connected", connected_at=utcnow(),
                        granted_scopes=["pages_show_list"]))
    ws.flush()
    assert tools_dm.missing_permission(ws, "facebook", "1049000000000077") == "pages_messaging"
    ws.get(FacebookPage, "fbp_dm1").granted_scopes = ["pages_messaging"]
    ws.flush()
    assert tools_dm.missing_permission(ws, "facebook", "1049000000000077") is None


# ========================================================================================== Ad Launcher
def _approved_draft(db: Session, settings, *, approved=True) -> AdsStudioDraft:
    _reference(db)
    start = date.today() + timedelta(days=1)
    ctx = _ctx(db, settings)
    result = get_tool("create_campaign_draft").run(ctx, {
        "name": "Launch pilot", "platform": "facebook", "districts": "Testpur", "dailyBudget": "500",
        "startDate": start.isoformat(), "endDate": (start + timedelta(days=6)).isoformat(), "leadGoal": 20})
    db.add(AgentAction(id=f"aga_plan_{result['draftId'][-6:]}", workspace_id=DEV_WORKSPACE, agent_key="campaign_planner",
                       kind="create_campaign_draft", payload={"name": "Launch pilot"}, status="done", requires_approval=False,
                       decided_by="usr-mansi" if approved else None, result=result))
    draft = db.get(AdsStudioDraft, result["draftId"])
    draft.image_content_type = "image/png"
    db.flush()
    return draft


def test_ad_launcher_waits_for_ads_management_and_never_calls_meta(ws, db_url, monkeypatch):
    calls: list = []
    monkeypatch.setattr(tools_ads, "META_TRANSPORT", httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(500)))
    settings = make_settings(db_url)  # no ad account, no token
    _approved_draft(ws, settings)
    _enable(ws, "ad_launcher")
    run, actions = _run(ws, settings, "ad_launcher")
    assert actions == [] and run.context_snapshot["waitingForPermission"] == ["ads_management"] and calls == []


def test_ad_launcher_proposes_an_approved_draft_and_launch_is_paused_and_needs_approval(ws, db_url, monkeypatch):
    settings = make_settings(db_url, meta_ads_access_token=TOKEN)
    draft = _approved_draft(ws, settings)
    _enable(ws, "ad_launcher", autonomy=3)
    run, actions = _run(ws, settings, "ad_launcher")
    launches = [a for a in actions if a.kind == "launch_campaign_draft"]
    assert len(launches) == 1 and launches[0].status == "proposed" and launches[0].payload["draftId"] == draft.id, [a.rationale for a in actions]

    published: list[str] = []

    def fake_publish(db, s, draft_id, *, instagram_account_id=None, transport=None):
        published.append(draft_id)
        d = db.get(AdsStudioDraft, draft_id)
        d.mode, d.meta_ids = "live", {"campaign_id": "c1", "ad_id": "a1"}
        return d

    from app.services.ads.studio import service as studio

    monkeypatch.setattr(studio, "publish_live", fake_publish)
    no_perm = AdsMeta(granted=("ads_read",))
    monkeypatch.setattr(tools_ads, "META_TRANSPORT", no_perm.transport)
    with pytest.raises(ToolError, match="ads_management"):
        get_tool("launch_campaign_draft").run(_ctx(ws, settings), {"draftId": draft.id})
    assert published == []
    monkeypatch.setattr(tools_ads, "META_TRANSPORT", AdsMeta().transport)
    out = get_tool("launch_campaign_draft").run(_ctx(ws, settings), {"draftId": draft.id})
    assert out["status"] == "PAUSED" and out["spends"] is False and published == [draft.id]
    assert get_tool("launch_campaign_draft").undo is None


def test_ad_launcher_checklist_failure_becomes_a_task(ws, db_url):
    settings = make_settings(db_url, meta_ads_access_token=TOKEN)
    draft = _approved_draft(ws, settings)
    draft.image_content_type = None
    ws.flush()
    _enable(ws, "ad_launcher")
    _run_, actions = _run(ws, settings, "ad_launcher")
    assert [a.kind for a in actions] == ["create_task"] and "no picture" in actions[0].rationale


def test_unapproved_planner_draft_is_not_launched(ws, db_url):
    settings = make_settings(db_url, meta_ads_access_token=TOKEN)
    _approved_draft(ws, settings, approved=False)
    _enable(ws, "ad_launcher")
    run, actions = _run(ws, settings, "ad_launcher")
    assert actions == [] and run.context_snapshot["drafts"] == []


# =========================================================================================== Link Keeper
def test_link_keeper_names_the_agent_and_only_requests_apply_hosts(ws, settings, monkeypatch):
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(404 if "broken" in str(request.url) else 200)

    monkeypatch.setattr(link_keeper, "HTTP_TRANSPORT", httpx.MockTransport(handler))
    ws.add_all([
        AgentAction(id="aga_lk_1", workspace_id=DEV_WORKSPACE, agent_key="lead_catcher", kind="send_private_reply",
                    payload={"text": "Apply here: https://kiosk.eko.in"}, status="done", requires_approval=True),
        AgentAction(id="aga_lk_2", workspace_id=DEV_WORKSPACE, agent_key="dm_responder", kind="send_dm_reply",
                    payload={"text": "Form: https://kiosk.eko.in/broken?utm_source=ig&utm_medium=dm&utm_campaign=x"}, status="proposed",
                    requires_approval=True),
        AgentAction(id="aga_lk_3", workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", kind="reply_instagram_comment",
                    payload={"text": "See https://example.org/page"}, status="done", requires_approval=True),
    ])
    ws.flush()
    _enable(ws, "link_keeper")
    _run_, actions = _run(ws, settings, "link_keeper")
    by_kind = {a.kind: a for a in actions}
    assert set(by_kind) == {"notify", "create_task"}
    assert "Lead catcher" in by_kind["notify"].payload["title"] or "lead" in by_kind["notify"].payload["title"].lower()
    assert "DM Responder" in by_kind["create_task"].payload["title"]
    assert all("example.org" not in u for u in requested) and len(requested) >= 2
    # It never edits: the actions it read are unchanged.
    assert ws.get(AgentAction, "aga_lk_1").payload == {"text": "Apply here: https://kiosk.eko.in"}


def test_link_keeper_makes_no_request_in_tests_without_a_transport(ws, settings, monkeypatch):
    monkeypatch.setattr(link_keeper, "HTTP_TRANSPORT", None)
    ws.add(AgentAction(id="aga_lk_4", workspace_id=DEV_WORKSPACE, agent_key="lead_catcher", kind="send_private_reply",
                       payload={"text": "https://kiosk.eko.in/signup?utm_source=a&utm_medium=b&utm_campaign=c"}, status="done",
                       requires_approval=True))
    ws.flush()
    _enable(ws, "link_keeper")
    run, actions = _run(ws, settings, "link_keeper")
    assert actions == [] and run.context_snapshot["links"][0]["check"] is None


# ========================================================================================== Ops watchdog
def test_ops_watchdog_flags_creative_studio_off_while_posts_wait_for_captions(ws, settings):
    _published(ws, "content_scheduler", {"waitingForCaption": [{"platform": "instagram", "slotKey": "ig:x:1"}]}, "agr_cs_wait2")
    runner.ensure_agents(ws, DEV_WORKSPACE)
    _enable(ws, "ops_watchdog")
    run, actions = _run(ws, settings, "ops_watchdog")
    titles = [a.payload["title"] for a in actions]
    assert "Creative studio off while posts wait for captions" in titles
    assert run.context_snapshot["handoffs"]["postsWaitingForCaption"] == 1


def test_ops_watchdog_flags_meta_permission_wait(ws, settings):
    _enable(ws, "dm_responder")
    _published(ws, "dm_responder", {"waitingForPermission": ["pages_messaging"]}, "agr_dm_wait")
    _enable(ws, "ops_watchdog")
    _run_, actions = _run(ws, settings, "ops_watchdog")
    assert any(a.fingerprint.startswith("meta_permission:dm_responder:") for a in actions)


def test_link_keeper_never_follows_a_redirect_off_the_apply_hosts(monkeypatch):
    import httpx

    from app.agents import link_keeper

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/apply":
            return httpx.Response(302, headers={"location": "/form"})
        if request.url.path == "/form":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})
        return httpx.Response(200)

    monkeypatch.setattr(link_keeper, "HTTP_TRANSPORT", httpx.MockTransport(handler))
    ok, detail = link_keeper.check_url("https://kiosk.eko.in/apply", 5, ["kiosk.eko.in"])
    assert ok and detail == "HTTP 302 to 169.254.169.254 (not requested)"
    assert seen == ["https://kiosk.eko.in/apply", "https://kiosk.eko.in/form"]
    assert link_keeper.check_url("https://kiosk.eko.in/ok", 5, ["kiosk.eko.in"]) == (True, "HTTP 200")


# ========================================================================= Campaign planner: Goal Keeper's lead target
def _planner_history(db: Session):
    from app.services.common import IST

    from .test_agents_ads import _ad

    _reference(db)
    old = (utcnow().astimezone(IST) - timedelta(days=60)).strftime("%Y-%m-%dT10:00:00+0530")
    _ad(db, 1, spend=1000, leads=10, pins=["140001"], created=old)


def test_planner_plans_towards_goal_keepers_weekly_lead_target(ws, settings):
    _planner_history(ws)
    _enable(ws, "campaign_planner", weeklyLeadGoal=5)  # the old saved value: ignored once Goal Keeper published a target
    _published(ws, "goal_keeper", {"goal": {"amount": 10_000_000}, "targets": {"weeklyLeads": 700, "weeklySpend": 70_000}}, "agr_gk_leads")
    run, actions = _run(ws, settings, "campaign_planner")
    snap = run.context_snapshot
    assert snap["settings"]["weeklyLeadGoal"] == 700 and snap["settings"]["weeklyLeadGoalSource"] == "goal_keeper"
    assert snap["leadTarget"]["source"] == "goal_keeper" and snap["leadTarget"]["asOf"]
    assert not any("No weekly lead target from Goal Keeper" in n or n.startswith("Goal Keeper:") for n in snap["notes"])
    assert snap["leadTarget"]["reason"] is None
    assert actions, snap["notes"]
    for a in actions:
        ev = next(e for e in a.evidence if e["label"] == "Weekly lead target")
        assert ev["value"] == 700 and ev["source"] == "Goal Keeper targets.weeklyLeads (latest run)"
    # The target drives the budgets: the same snapshot with a tiny target gives smaller (minimum) daily budgets.
    planner = AGENTS["campaign_planner"]
    big = sum(p.payload["dailyBudget"] for p in planner.plan(None, snap))
    small = sum(p.payload["dailyBudget"] for p in planner.plan(None, {**snap, "settings": {**snap["settings"], "weeklyLeadGoal": 5}}))
    assert big > small


def test_planner_lead_target_falls_back_to_its_saved_value_then_the_default(ws, settings):
    from app.agents.campaign_planner import lead_target

    assert lead_target(ws, {"weeklyLeadGoal": 120}, workspace_id=DEV_WORKSPACE) == {"weeklyLeads": 120.0, "source": "campaign_planner_saved",
                                                                                    "asOf": None, "reason": None}
    assert lead_target(ws, {}, workspace_id=DEV_WORKSPACE) == {"weeklyLeads": 70.0, "source": "default", "asOf": None, "reason": None}
    assert lead_target(ws, {"weeklyLeadGoal": "not a number"}, workspace_id=DEV_WORKSPACE)["source"] == "default"
    # Goal Keeper ran but could not compute a lead target (too few leads): still the fallback.
    _published(ws, "goal_keeper", {"goal": {"amount": 10_000_000}, "targets": {"weeklyLeads": None}}, "agr_gk_none")
    assert lead_target(ws, {"weeklyLeadGoal": 120}, workspace_id=DEV_WORKSPACE)["source"] == "campaign_planner_saved"

    _planner_history(ws)
    _enable(ws, "campaign_planner", weeklyLeadGoal=120)
    run, actions = _run(ws, settings, "campaign_planner")
    snap = run.context_snapshot
    assert snap["settings"]["weeklyLeadGoal"] == 120 and snap["settings"]["weeklyLeadGoalSource"] == "campaign_planner_saved"
    assert any("Campaign planner's old saved setting" in n for n in snap["notes"])
    assert actions and all(next(e for e in a.evidence if e["label"] == "Weekly lead target")["source"].startswith("agents.settings.weeklyLeadGoal")
                           for a in actions)


def test_planner_proposes_nothing_once_goal_keeper_says_the_goal_is_reached(ws, settings):
    from app.agents.campaign_planner import REACHED, lead_target

    _planner_history(ws)  # the same history gives drafts towards a weekly target above 0
    _enable(ws, "campaign_planner", weeklyLeadGoal=120)  # the old saved value: not used once Goal Keeper says 0
    _published(ws, "goal_keeper", {"goal": {"amount": 10_000_000}, "targets": {
        "weeklyLeads": 0, "weeklySpend": 0, "reasons": ["The goal is reached: no weekly target is needed."]}}, "agr_gk_reached")
    target = lead_target(ws, {"weeklyLeadGoal": 120}, workspace_id=DEV_WORKSPACE)
    assert target["weeklyLeads"] == 0 and target["source"] == "goal_keeper" and target["reason"] == REACHED
    run, actions = _run(ws, settings, "campaign_planner")
    snap = run.context_snapshot
    assert snap["settings"]["weeklyLeadGoal"] == 0 and snap["settings"]["weeklyLeadGoalSource"] == "goal_keeper"
    assert actions == [] and any("(the goal is reached): no new draft campaigns" in n for n in snap["notes"])


def test_planner_says_why_goal_keeper_has_no_lead_target(ws, settings):
    from app.agents.campaign_planner import lead_target

    _planner_history(ws)
    _enable(ws, "campaign_planner")
    _published(ws, "goal_keeper", {"goal": {"amount": 10_000_000}, "targets": {
        "weeklyLeads": None, "reasons": ["The goal period ended on 2026-12-31."]}}, "agr_gk_ended")
    assert lead_target(ws, {}, workspace_id=DEV_WORKSPACE) == {"weeklyLeads": 70.0, "source": "default", "asOf": None,
                                                               "reason": "The goal period ended on 2026-12-31."}
    run, actions = _run(ws, settings, "campaign_planner")
    notes = run.context_snapshot["notes"]
    assert "Goal Keeper: The goal period ended on 2026-12-31." in notes
    assert any(n.startswith("No weekly lead target from Goal Keeper") and "the default (70 leads a week)" in n for n in notes)
    assert actions, notes  # it still plans, towards the default


def test_planner_without_any_saved_target_uses_the_default(ws, settings):
    _enable(ws, "campaign_planner")
    run, _actions = _run(ws, settings, "campaign_planner")
    snap = run.context_snapshot
    assert snap["settings"]["weeklyLeadGoal"] == 70 and snap["settings"]["weeklyLeadGoalSource"] == "default"
    assert any("the default (70 leads a week)" in n for n in snap["notes"])


def test_api_refuses_weekly_lead_goal_on_the_planner_and_shows_goal_keepers_target(client):
    r = client.patch(api("/agents/campaign_planner"), json={"settings": {"weeklyLeadGoal": 120}})
    assert r.status_code == 422 and "Goal Keeper" in r.text and "weeklyLeadGoal" in r.text
    agents = {a["key"]: a for a in client.get(api("/agents")).json()}
    assert "weeklyLeadGoal" not in agents["campaign_planner"]["settings"]
    assert "weeklyLeadGoal" not in AGENTS["campaign_planner"].default_settings
    r = client.get(api("/agents/campaign_planner/lead-target"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] in ("goal_keeper", "campaign_planner_saved", "default") and body["weeklyLeads"] >= 0 and body["sourceLabel"]


def test_ops_watchdog_flags_goal_keeper_off_while_the_planner_reads_its_target(ws, settings):
    _enable(ws, "campaign_planner")
    _enable(ws, "ops_watchdog")
    _run_, actions = _run(ws, settings, "ops_watchdog")
    idle = [a for a in actions if a.fingerprint.startswith("agent_idle:goal_keeper:")]
    assert len(idle) == 1 and "Campaign planner" in idle[0].payload["title"]
