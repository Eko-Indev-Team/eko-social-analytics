"""2026-12-24 agent fixes and the three new agents:

* Meta ads credentials: the ad account connected with Facebook login counts (agents used to look at the env token only).
* Event triggers: a new comment / lead queues an ``event`` run of the agents that listen; the tick dispatches it.
* ``lead_catcher`` (Instagram private reply, Facebook task), ``content_calendar`` (one weekly plan), ``follow_through``
  (one digest) — each proposes only, and the message-sending tool always waits for approval.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agents import events, runner, sources, tools_growth
from app.agents.base import AgentContext
from app.agents.registry import AGENTS
from app.core.tenancy import bind_workspace
from app.models import AgentAction, AgentRun, FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramMedia, InstagramToken, Notification
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher

from .conftest import DEV_WORKSPACE, make_settings

FERNET_KEY = Fernet.generate_key().decode()
DM_SCOPES = ["instagram_business_basic", "instagram_business_manage_comments", "instagram_business_manage_messages"]
SENT: list[tuple] = []


@pytest.fixture(autouse=True)
def fake_sender(monkeypatch):
    SENT.clear()
    monkeypatch.setitem(tools_growth.SENDER, "send", lambda ctx, conn, cid, text: SENT.append((conn.id, cid, text)) or "mid-1")


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url, instagram_app_id="1234567890", instagram_app_secret="test-instagram-app-secret-0001",
                         instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback",
                         instagram_graph_api_version="v26.0", instagram_token_encryption_key=FERNET_KEY,
                         facebook_app_id="5550001", facebook_app_secret="test-facebook-app-secret-0001",
                         facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback")


def _enable(ws, key: str, autonomy: int = 1, **values):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)[key]
    row.enabled, row.autonomy_level = True, autonomy
    for name, value in values.items():
        setattr(row, name, value)
    ws.flush()
    return row


def _run(ws, settings, key: str):
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, key)
    assert run.status == "succeeded", run.error
    return run, {a.fingerprint: a for a in ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id))}


def _ig(ws, scopes=DM_SCOPES):
    conn = InstagramConnection(id="igc_gr1", workspace_id=DEV_WORKSPACE, ig_user_id="ig-gr1", username="ekoindia", status="connected",
                               granted_scopes=scopes, connected_at=utcnow() - timedelta(days=5))
    ws.add(conn)
    ws.flush()
    ciphertext, version = TokenCipher(FERNET_KEY, 1).encrypt("IG-TEST-TOKEN")
    ws.add(InstagramToken(connection_id=conn.id, workspace_id=DEV_WORKSPACE, ciphertext=ciphertext, key_version=version, issued_at=utcnow()))
    ws.add(InstagramMedia(id="igm_gr1", workspace_id=DEV_WORKSPACE, connection_id=conn.id, ig_media_id="gm1", first_seen_at=utcnow(), last_seen_at=utcnow()))
    ws.flush()
    return conn


def _ig_comment(ws, cid: str, text: str, *, age=timedelta(hours=1), username="asha_k"):
    now = utcnow()
    ws.add(InstagramComment(id=cid, workspace_id=DEV_WORKSPACE, connection_id="igc_gr1", media_id="igm_gr1", ig_comment_id=f"ig-{cid}",
                            text=text, username=username, commented_at=now - age, first_seen_at=now - age, last_seen_at=now))
    ws.flush()


def _fb(ws):
    ws.add(FacebookPage(id="fbpg_gr1", workspace_id=DEV_WORKSPACE, page_id="7101", name="Eko India", status="connected", connected_at=utcnow(),
                        granted_scopes=["pages_show_list"]))
    ws.flush()
    ws.add(FacebookPost(id="fbpo_gr1", workspace_id=DEV_WORKSPACE, page_id="fbpg_gr1", fb_post_id="7101_1", status="published", permalink="https://fb.example/p/9"))
    ws.flush()


def _fb_comment(ws, cid: str, text: str, age=timedelta(hours=2)):
    ws.add(FacebookComment(id=cid, workspace_id=DEV_WORKSPACE, page_id="fbpg_gr1", post_id="fbpo_gr1", fb_comment_id=f"fb-{cid}", author_name="Ravi Kumar",
                           from_page=False, message=text, created_time=utcnow() - age, is_hidden=False, replied_by_page=False))
    ws.flush()


# ------------------------------------------------------------------------------------------- fix: Meta ads source
def test_meta_ads_source_uses_the_facebook_login_ad_account(ws, settings, monkeypatch):
    from app.services.facebook import business

    from .test_ads_oauth_status import add_business

    assert not settings.meta_ads_configured
    assert sources.check_sources(ws, settings, ("meta_ads",))["meta_ads"]["ok"] is False
    scoped = make_settings(settings.database_url, meta_ads_access_token="SCOPED-TOKEN", meta_ads_account_ids=["act_1"])
    monkeypatch.setattr(business, "ads_settings", lambda db, s, w, **kw: scoped)
    # The source check (V1's ADS-OAUTH-1, services/ads/sync.source_state) starts from the workspace's business connection.
    add_business(ws)
    status = sources.check_sources(ws, settings, ("meta_ads",))["meta_ads"]
    assert status["ok"] is True and "Facebook Login for Business" in status["detail"]
    got, _detail = sources.meta_ads_settings(ws, settings, DEV_WORKSPACE, publish=True)
    assert got is scoped


# ------------------------------------------------------------------------------------------- fix: event triggers
def test_event_queues_a_run_only_for_enabled_listeners(ws, settings):
    assert events.emit("instagram_comment.created", "igcm_x", workspace_id=DEV_WORKSPACE, db=ws) == []  # all off by default
    _enable(ws, "engagement_responder")
    assert events.emit("instagram_comment.created", "igcm_x", workspace_id=DEV_WORKSPACE, db=ws) == ["engagement_responder"]
    runs = list(ws.scalars(select(AgentRun).where(AgentRun.agent_key == "engagement_responder", AgentRun.status == "queued")))
    assert len(runs) == 1 and runs[0].trigger == "event" and runs[0].event_ref == "instagram_comment.created:igcm_x"
    # A burst of comments keeps one queued run (per-agent lock), and old callers without a session only log.
    events.emit("instagram_comment.created", "igcm_y", workspace_id=DEV_WORKSPACE, db=ws)
    assert ws.scalar(select(AgentRun.id).where(AgentRun.agent_key == "engagement_responder", AgentRun.status == "queued", AgentRun.id != runs[0].id)) is None
    assert events.emit("instagram_comment.created", "igcm_z", workspace_id=DEV_WORKSPACE) == []
    assert events.emit("unknown.event", "1", workspace_id=DEV_WORKSPACE, db=ws) == []


def test_event_hook_never_raises(ws):
    class Broken:
        def begin_nested(self):
            raise RuntimeError("db down")

    assert events.emit("ads_lead.created", "1", workspace_id=DEV_WORKSPACE, db=Broken()) == []


def test_tick_dispatches_queued_event_runs(ws, settings, connection):
    _enable(ws, "engagement_responder", last_run_at=utcnow())  # not due by schedule
    events.emit("facebook_comment.created", "c1", workspace_id=DEV_WORKSPACE, db=ws)
    run_id = ws.scalar(select(AgentRun.id).where(AgentRun.agent_key == "engagement_responder", AgentRun.trigger == "event"))
    ws.commit()
    sent: list[str] = []
    result = runner.tick(sessionmaker(bind=connection, join_transaction_mode="create_savepoint"), settings, dispatcher=lambda rid, delay: sent.append(rid))
    assert run_id in sent and result["events"] >= 1


# ------------------------------------------------------------------------------------------- lead_catcher
def test_lead_catcher_proposes_private_reply_and_sends_once_after_approval(ws, settings):
    _enable(ws, "lead_catcher", autonomy=3, limits={"quiet_hours": None})  # even at L3 a private reply waits
    _ig(ws)
    _ig_comment(ws, "igcm_l1", "Mujhe CSP chahiye, apply kaise karein? pincode 834001")
    _ig_comment(ws, "igcm_l2", "nice video")
    _ig_comment(ws, "igcm_l3", "follow me for followers")
    _run1, actions = _run(ws, settings, "lead_catcher")
    assert set(actions) == {"privreply:instagram:igcm_l1"}
    action = actions["privreply:instagram:igcm_l1"]
    assert action.status == "proposed" and action.requires_approval and action.kind == "send_private_reply"
    assert action.payload["language"] == "hinglish" and action.payload["pinCode"] == "834001" and "kiosk.eko.in" in action.payload["message"]
    action.status = "approved"
    ws.flush()
    done = runner.execute_action(ws, settings, action.id)
    assert done.status == "done", done.result
    assert SENT == [("igc_gr1", "ig-igcm_l1", action.payload["message"])]
    _run2, again = _run(ws, settings, "lead_catcher")
    assert not again
    with pytest.raises(tools_growth.ToolError, match="only one"):
        tools_growth.private_run(AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow()),
                                 {"commentId": "igcm_l1", "message": "again"})


def test_lead_catcher_without_messaging_permission_or_on_facebook_makes_tasks(ws, settings):
    _enable(ws, "lead_catcher")
    _ig(ws, scopes=["instagram_business_basic"])
    _ig_comment(ws, "igcm_l4", "I want to apply, how to join?")
    _fb(ws)
    _fb_comment(ws, "fbcm_l1", "Mujhe CSP chahiye, apply kaise karein?")
    _fb_comment(ws, "fbcm_l2", "Is this available in my village?")  # a question: the Engagement responder's
    _run1, actions = _run(ws, settings, "lead_catcher")
    assert set(actions) == {"leadtask:instagram:igcm_l4", "leadtask:facebook:fbcm_l1"}
    assert all(a.kind == "create_task" and a.payload["draftReply"] for a in actions.values())


def test_private_reply_refuses_after_seven_days(ws, settings):
    _ig(ws)
    _ig_comment(ws, "igcm_old", "apply kaise kare", age=timedelta(days=8))
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow())
    with pytest.raises(tools_growth.ToolError, match="7 days"):
        tools_growth.private_run(ctx, {"commentId": "igcm_old", "message": "hi"})
    assert SENT == []


# ------------------------------------------------------------------------------------------- content_calendar
def test_content_calendar_proposes_one_plan_and_shares_it_as_a_task(ws, settings):
    _enable(ws, "content_calendar", autonomy=3)
    _ig(ws)
    _fb(ws)
    _run1, actions = _run(ws, settings, "content_calendar")
    assert len(actions) == 1
    action = next(iter(actions.values()))
    assert action.kind == "share_content_plan" and action.status == "proposed" and action.requires_approval
    days = action.payload["days"]
    assert days and {d["platform"] for d in days} == {"instagram", "facebook"} and all(d["theme"] and d["idea"] for d in days)
    action.status = "approved"
    ws.flush()
    done = runner.execute_action(ws, settings, action.id)
    assert done.status == "done", done.result
    note = ws.get(Notification, done.result["notificationId"])
    assert note is not None and "Content plan" in note.title


# ------------------------------------------------------------------------------------------- follow_through
def test_follow_through_digest_names_the_agent_of_each_expiring_approval(ws, settings):
    """Since 2026-12-25 follow_through watches only deadlines; unanswered comments are the engagement responder's and an
    agent left off is the ops watchdog's alert."""
    _enable(ws, "follow_through")
    _ig(ws)
    _ig_comment(ws, "igcm_f1", "When will you reply?", age=timedelta(hours=30))  # old and unanswered: not this agent's job any more
    _run0, none = _run(ws, settings, "follow_through")
    assert none == {}
    ws.add(AgentAction(id="aga_ft_1", workspace_id=DEV_WORKSPACE, agent_key="lead_catcher", kind="send_private_reply", payload={},
                       rationale="t", evidence=[], risk="medium", status="proposed", requires_approval=True, autonomy_level=1,
                       expires_at=utcnow() + timedelta(hours=3)))
    ws.flush()
    _run1, actions = _run(ws, settings, "follow_through")
    assert len(actions) == 1
    action = next(iter(actions.values()))
    body = action.payload["body"]
    assert action.kind == "notify" and "1 approval(s)" in body and "Comment lead catcher: 1" in body
    assert "comment" not in body and "switched off" not in body


def test_new_agents_are_registered_off_with_golden_cases():
    for key in ("lead_catcher", "content_calendar", "follow_through"):
        agent = AGENTS[key]
        assert agent.implemented and not agent.default_enabled and agent.golden_cases()
        from app.agents.service import _check

        for case in agent.golden_cases():
            ok, problems, _fps = _check(agent, case["input"], case["expected"])
            assert ok, (key, case["name"], problems)
