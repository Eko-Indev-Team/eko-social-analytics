"""``engagement_responder``: real comment rows in → reply / hide / lead / task actions out; tools against fake Graph
clients (no network); never twice; daily cap; not-configured paths; workspace isolation."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import runner, tools_engagement
from app.agents.engagement_responder import EngagementResponder, classify_keywords, merged_settings
from app.agents.compliance_rules import detect_language
from app.core.tenancy import bind_workspace
from app.models import (AgentAction, Comment, FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramMedia,
                        InstagramToken, Lead, Notification, Workspace)
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher

from .conftest import DEV_WORKSPACE, make_settings

FERNET_KEY = Fernet.generate_key().decode()
IG_SCOPES = ["instagram_business_basic", "instagram_business_manage_insights", "instagram_business_manage_comments"]
FB_SCOPES = ["pages_show_list", "pages_read_engagement", "pages_manage_engagement"]
CALLS: list[tuple] = []


class FakeClient:
    def __init__(self, settings) -> None:
        pass

    def reply_to_comment(self, token, comment_id, message):
        CALLS.append(("reply", token, comment_id, message))
        return f"reply-{comment_id}"

    def set_comment_hidden(self, token, comment_id, hidden):
        CALLS.append(("hide", token, comment_id, hidden))

    def delete_object(self, token, object_id):
        CALLS.append(("delete", token, object_id))

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def fake_clients(monkeypatch):
    CALLS.clear()
    monkeypatch.setitem(tools_engagement.CLIENT_FACTORIES, "instagram", FakeClient)
    monkeypatch.setitem(tools_engagement.CLIENT_FACTORIES, "facebook", FakeClient)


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


def _enable(ws, autonomy: int = 1, **settings_patch):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["engagement_responder"]
    row.enabled, row.autonomy_level = True, autonomy
    if settings_patch:
        row.settings = {**(row.settings or {}), **settings_patch}
    ws.flush()
    return row


def _run(ws, settings):
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "engagement_responder")
    assert run.status == "succeeded", run.error
    return run, {a.fingerprint: a for a in ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id))}


def _ig(ws, scopes=IG_SCOPES):
    cipher = TokenCipher(FERNET_KEY, 1)
    conn = InstagramConnection(id="igc_eng1", workspace_id=DEV_WORKSPACE, ig_user_id="ig-eng1", username="ekoindia", status="connected",
                               granted_scopes=scopes, connected_at=utcnow() - timedelta(days=5))
    ws.add(conn)
    ws.flush()
    ciphertext, version = cipher.encrypt("IG-TEST-TOKEN")
    ws.add(InstagramToken(connection_id=conn.id, workspace_id=DEV_WORKSPACE, ciphertext=ciphertext, key_version=version, issued_at=utcnow()))
    ws.add(InstagramMedia(id="igm_eng1", workspace_id=DEV_WORKSPACE, connection_id=conn.id, ig_media_id="m1", first_seen_at=utcnow(), last_seen_at=utcnow()))
    ws.flush()
    return conn


def _ig_comment(ws, cid: str, text: str, username: str = "asha_k", parent: str | None = None):
    now = utcnow()
    ws.add(InstagramComment(id=cid, workspace_id=DEV_WORKSPACE, connection_id="igc_eng1", media_id="igm_eng1", ig_comment_id=f"ig-{cid}",
                            parent_ig_comment_id=parent, text=text, username=username, commented_at=now - timedelta(hours=1),
                            first_seen_at=now, last_seen_at=now))
    ws.flush()


def _fb(ws, scopes=FB_SCOPES):
    cipher = TokenCipher(FERNET_KEY, 1)
    ciphertext, version = cipher.encrypt("FB-PAGE-TOKEN")
    ws.add(FacebookPage(id="fbpg_e1", workspace_id=DEV_WORKSPACE, page_id="7001", name="Eko India", status="connected", connected_at=utcnow(),
                        granted_scopes=scopes, token_ciphertext=ciphertext, token_key_version=version))
    ws.flush()
    ws.add(FacebookPost(id="fbpo_e1", workspace_id=DEV_WORKSPACE, page_id="fbpg_e1", fb_post_id="7001_1", status="published", permalink="https://fb.example/p/1"))
    ws.flush()


def _fb_comment(ws, cid: str, text: str):
    ws.add(FacebookComment(id=cid, workspace_id=DEV_WORKSPACE, page_id="fbpg_e1", post_id="fbpo_e1", fb_comment_id=f"fb-{cid}", author_name="Ravi Kumar",
                           from_page=False, message=text, created_time=utcnow() - timedelta(hours=2), is_hidden=False, replied_by_page=False))
    ws.flush()


# --------------------------------------------------------------------------------------------- classifier
@pytest.mark.parametrize("text,intent", [
    ("Mujhe CSP chahiye, apply kaise karein?", "application"),
    ("Am I eligible? What documents are needed?", "eligibility"),
    ("Commission kitna milega?", "product"),
    ("Is this available in my village? pincode 273001", "location"),
    ("Bahut accha, thank you!", "positive_feedback"),
    ("Yeh fraud hai, paisa nahi mila", "complaint"),
    ("Follow me for free followers https://x.example", "spam"),
    ("क्या मैं आवेदन कर सकता हूँ", "application"),
    ("hmm", "unknown"),
])
def test_keyword_classifier(text, intent):
    got, conf, matched = classify_keywords(text)
    assert got == intent
    assert (matched and conf >= 0.55) or intent == "unknown"


def test_language_detection():
    assert detect_language("मुझे जानकारी चाहिए") == "hi"
    assert detect_language("Mujhe details chahiye") == "hinglish"
    assert detect_language("Please share the details") == "en"


def test_settings_merge_keeps_defaults_for_missing_templates():
    merged = merged_settings({"templates": {"application": {"en": "Custom {name}"}}, "daily_reply_cap": 5})
    assert merged["templates"]["application"]["en"] == "Custom {name}"
    assert merged["templates"]["application"]["hi"]  # default kept
    assert merged["daily_reply_cap"] == 5


# ------------------------------------------------------------------------------------------------- plan
def test_no_data_means_no_actions(ws, settings):
    _enable(ws)
    run, actions = _run(ws, settings)
    assert actions == {}
    notes = " ".join(run.context_snapshot["notes"])
    assert "No Instagram account" in notes and "No Facebook Page" in notes and "DMs are not stored" in notes


def test_instagram_comments_get_reply_hide_and_task(ws, settings):
    _enable(ws)
    _ig(ws)
    _ig_comment(ws, "igcm_q1", "Kya main eligible hoon? documents kya chahiye")
    _ig_comment(ws, "igcm_s1", "Follow me for free followers https://spam.example")
    _ig_comment(ws, "igcm_c1", "Yeh fraud hai, paisa nahi mila")
    _ig_comment(ws, "igcm_own", "Thanks for asking!", username="ekoindia")  # the account's own comment is ignored
    run, actions = _run(ws, settings)
    reply = actions["reply:instagram:igcm_q1"]
    assert reply.kind == "reply_instagram_comment" and reply.status == "proposed" and reply.requires_approval
    assert reply.payload["language"] == "hinglish" and reply.payload["template"] == "eligibility/hinglish"
    assert reply.payload["originalComment"]["text"].startswith("Kya main eligible")
    labels = {e["label"]: e["value"] for e in reply.evidence}
    assert "eligib" in labels["Matched keywords"] and labels["Template used"] == "eligibility/hinglish"
    assert actions["hide:instagram:igcm_s1"].kind == "hide_comment"
    assert "reply:instagram:igcm_s1" not in actions
    task = actions["task:instagram:igcm_c1"]
    assert task.kind == "create_task" and "complaint" in task.rationale and "reply:instagram:igcm_c1" not in actions
    assert not any(a.target_id == "igcm_own" for a in actions.values())


def test_applicant_comments_belong_to_the_lead_catcher_only(ws, settings):
    """§2b ①: exactly one agent acts on a comment; the routing is the keyword triage, not a stored classification."""
    from app.agents.engagement_responder import comment_owner
    from app.models import CommentClassification

    assert comment_owner("instagram", "Mujhe CSP chahiye, apply kaise karein?") == "lead_catcher"
    assert comment_owner("facebook", "I want to apply, how to join?") == "lead_catcher"
    assert comment_owner("nadia", "Mujhe CSP chahiye, apply kaise karein?") == "engagement_responder"
    assert comment_owner("instagram", "Commission kitna milega?") == "engagement_responder"
    assert comment_owner("instagram", "Yeh fraud hai, apply kiya tha, paisa nahi mila") == "engagement_responder"
    _enable(ws)
    _ig(ws)
    _ig_comment(ws, "igcm_ap1", "Mujhe CSP chahiye, apply kaise karein?")
    _ig_comment(ws, "igcm_ap2", "What is the commission?")
    # A stored AI label does not move a comment between agents.
    ws.add(CommentClassification(id="cc_ap2", workspace_id=DEV_WORKSPACE, source="instagram", comment_id="igcm_ap2", text_hash="x" * 64,
                                 classifier_version="test", sentiment="positive", intent="interest", lead_signal=True, priority="high",
                                 uncertainty="low", explanation="test", review_status="unreviewed"))
    ws.flush()
    _run_, actions = _run(ws, settings)
    assert not any(a.target_id == "igcm_ap1" for a in actions.values())
    assert not any(fp.startswith("task_lead:") for fp in actions)
    assert "reply:instagram:igcm_ap2" in actions


def test_approve_reply_posts_once_and_never_twice(live_dev_workspace, ws, settings):
    _enable(ws, autonomy=3)  # even at L3 a public reply waits for approval
    _ig(ws)
    _ig_comment(ws, "igcm_q2", "What is the commission?")
    _run_, actions = _run(ws, settings)
    action = actions["reply:instagram:igcm_q2"]
    assert action.status == "proposed" and action.requires_approval
    action.status = "approved"
    ws.flush()
    done = runner.execute_action(ws, settings, action.id)
    assert done.status == "done", done.result
    assert CALLS == [("reply", "IG-TEST-TOKEN", "ig-igcm_q2", action.payload["message"])]
    stored = ws.scalar(select(InstagramComment).where(InstagramComment.parent_ig_comment_id == "ig-igcm_q2"))
    assert stored is not None and stored.username == "ekoindia"
    # The next run does not propose anything for that comment, and the tool itself refuses a second reply.
    _run2, again = _run(ws, settings)
    assert not any(a.target_id == "igcm_q2" for a in again.values())
    with pytest.raises(tools_engagement.ToolError, match="never replies twice"):
        tools_engagement.ig_reply_run(runner.tool_context(ws, settings, action, member_id=None, now=utcnow()), action.payload)
    assert len(CALLS) == 1


def test_missing_comment_scope_turns_reply_into_task(ws, settings):
    _enable(ws)
    _ig(ws, scopes=["instagram_business_basic"])
    _ig_comment(ws, "igcm_q3", "Commission kitna milega?")
    _run_, actions = _run(ws, settings)
    assert "reply:instagram:igcm_q3" not in actions
    task = actions["task:instagram:igcm_q3"]
    assert "comments permission" in task.payload["body"] and task.payload["draftReply"]


def test_reply_tool_not_configured_without_scope(live_dev_workspace, ws, settings):
    _enable(ws)
    conn = _ig(ws)
    _ig_comment(ws, "igcm_q4", "Commission kitna milega?")
    conn.granted_scopes = ["instagram_business_basic"]
    ws.flush()
    action = AgentAction(id="aga_eng_ns", workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", kind="reply_instagram_comment",
                         payload={"commentId": "igcm_q4", "message": "Hello"}, rationale="t", evidence=[], risk="medium", status="approved",
                         requires_approval=True, autonomy_level=1, target_type="instagram_comment", target_id="igcm_q4")
    ws.add(action)
    ws.flush()
    done = runner.execute_action(ws, settings, action.id)
    assert done.status == "failed" and done.result["error"].startswith("not_configured")
    assert CALLS == []


def test_daily_reply_cap(ws, settings):
    _enable(ws, daily_reply_cap=1)
    _ig(ws)
    _ig_comment(ws, "igcm_a", "What is the commission?")
    _ig_comment(ws, "igcm_b", "How much commission do I earn?")
    _run_, actions = _run(ws, settings)
    replies = [a for a in actions.values() if a.kind == "reply_instagram_comment"]
    tasks = [a for a in actions.values() if a.kind == "create_task"]
    assert len(replies) == 1 and len(tasks) == 1 and "daily reply cap" in tasks[0].payload["body"]


def test_facebook_reply_hide_and_undo(live_dev_workspace, ws, settings):
    _enable(ws)
    _fb(ws)
    _fb_comment(ws, "fbcm_e1", "Is this available in my district?")
    _fb_comment(ws, "fbcm_e2", "Check my profile for crypto giveaway")
    _run_, actions = _run(ws, settings)
    reply, hide = actions["reply:facebook:fbcm_e1"], actions["hide:facebook:fbcm_e2"]
    assert reply.kind == "reply_facebook_comment" and reply.payload["template"] == "location/en"
    for a in (reply, hide):
        a.status = "approved"
    ws.flush()
    assert runner.execute_action(ws, settings, reply.id).status == "done"
    assert runner.execute_action(ws, settings, hide.id).status == "done"
    comment = ws.get(FacebookComment, "fbcm_e1")
    assert comment.replied_by_page and comment.our_reply_id == "reply-fb-fbcm_e1"
    assert ws.get(FacebookComment, "fbcm_e2").is_hidden
    ctx = runner.tool_context(ws, settings, reply, member_id=None, now=utcnow())
    assert tools_engagement.fb_reply_undo(ctx, reply.payload, reply.undo)["replyDeleted"]
    assert not ws.get(FacebookComment, "fbcm_e1").replied_by_page
    tools_engagement.hide_undo(ctx, hide.payload, hide.undo)
    assert ws.get(FacebookComment, "fbcm_e2").is_hidden is False
    assert ("delete", "FB-PAGE-TOKEN", "reply-fb-fbcm_e1") in CALLS


def test_dry_runs_have_no_side_effects(ws, settings):
    _enable(ws)
    _fb(ws)
    _fb_comment(ws, "fbcm_e3", "Is this available in my district?")
    action = AgentAction(id="aga_eng_dry", workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", kind="reply_facebook_comment",
                         payload={}, rationale="t", evidence=[], risk="medium", status="proposed", requires_approval=True, autonomy_level=1)
    ctx = runner.tool_context(ws, settings, action, member_id=None, now=utcnow())
    out = tools_engagement.fb_reply_dry_run(ctx, {"commentId": "fbcm_e3", "message": "Hi"})
    assert out["alreadyReplied"] is False and out["repliesLeftToday"] == 40
    assert tools_engagement.hide_dry_run(ctx, {"platform": "facebook", "commentId": "fbcm_e3"})["alreadyHidden"] is False
    assert CALLS == [] and not ws.get(FacebookComment, "fbcm_e3").replied_by_page


def test_applicant_in_comments_intelligence_becomes_a_lead(ws, settings):
    _enable(ws, autonomy=2)  # convert_to_lead is low risk → done automatically at L2
    demo = ws.get(Comment, "cmt-91460")
    ws.add(Comment(id="cmt-eng-1", workspace_id=DEV_WORKSPACE, ref="C-ENG-1", account_id=demo.account_id, content_id=demo.content_id,
                   campaign_id=demo.campaign_id, author_name="Asha Kumari", handle="asha_eng_test", location="Gorakhpur", text="Mujhe CSP chahiye, apply kaise karein?",
                   highlights=[], received_at=utcnow() - timedelta(hours=3), received_label="3h ago", surface="Reel", language="Hinglish",
                   sentiment="positive", intent="application", lead_potential="high", intent_score=88, status="needs_response", suggested_reply="",
                   ai={}, is_demo=False))
    ws.flush()
    _run_, actions = _run(ws, settings)
    action = actions["lead:cmt-eng-1"]
    assert action.status == "done", action.result
    lead = ws.get(Lead, action.result["leadId"])
    assert lead is not None and lead.source_comment_id == "cmt-eng-1"
    assert any("stored classification" in str(e["value"]) for e in action.evidence)


def test_create_task_writes_a_notification_and_undo_removes_it(ws, settings):
    _enable(ws, autonomy=2)
    _ig(ws)
    _ig_comment(ws, "igcm_c2", "Worst service, complaint!")
    _run_, actions = _run(ws, settings)
    task = actions["task:instagram:igcm_c2"]
    assert task.status == "done"
    note = ws.get(Notification, task.result["notificationId"])
    assert note is not None and note.title.startswith("Task:")
    from app.agents.tools import get_tool
    get_tool("create_task").undo(runner.tool_context(ws, settings, task, member_id=None, now=utcnow()), task.payload, task.undo)
    assert ws.get(Notification, task.result["notificationId"]) is None


def test_other_workspace_comments_are_invisible(ws, settings, connection):
    _enable(ws)
    other = "ws-eng-other"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=other, name="Other Co", plan="Starter", timezone="UTC", currency="USD", reporting_start=date(2024, 10, 1),
                        reporting_end=date(2024, 10, 31), reporting_label="Oct 2024", baseline_start=date(2024, 9, 1),
                        baseline_end=date(2024, 9, 30), baseline_label="Sep 2024", last_synced_label="never"))
        s.flush()
        s.add(FacebookPage(id="fbpg_eo", workspace_id=other, page_id="7002", name="Other Page", status="connected", connected_at=utcnow(),
                           granted_scopes=FB_SCOPES))
        s.flush()
        s.add(FacebookPost(id="fbpo_eo", workspace_id=other, page_id="fbpg_eo", fb_post_id="7002_1", status="published"))
        s.flush()
        s.add(FacebookComment(id="fbcm_eo", workspace_id=other, page_id="fbpg_eo", post_id="fbpo_eo", fb_comment_id="c-other", message="Commission kitna?",
                              created_time=utcnow(), from_page=False, is_hidden=False, replied_by_page=False))
        s.commit()
    run, actions = _run(ws, settings)
    assert actions == {} and not any(i["id"] == "fbcm_eo" for i in run.context_snapshot["items"])


def test_golden_cases_pass():
    agent = EngagementResponder()
    for case in agent.golden_cases():
        fps = [a.fingerprint for a in agent.plan(None, case["input"])]
        expected = case["expected"]
        if "maxActions" in expected:
            assert len(fps) <= expected["maxActions"], case["name"]
        for fp in expected.get("fingerprints", []):
            assert fp in fps, case["name"]
        for fp in expected.get("absentFingerprints", []):
            assert fp not in fps, case["name"]
