"""``content_scheduler`` (Team D): best slots from real posts, calendar gaps, Instagram drafts / team tasks, Facebook reposts
of the top Instagram item, approval-only scheduling tools (dry run, run, undo), not-configured paths, dedupe, isolation."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import runner, tools_content
from app.agents.base import AgentContext
from app.agents.content_scheduler import ContentScheduler, best_slots, free_times, parse_slot
from app.agents.tools import ToolError, get_tool
from app.core.tenancy import bind_workspace
from app.models import (
    AgentAction, FacebookPage, FacebookPost, InstagramConnection, InstagramMedia, InstagramMediaInsight, InstagramPublication, Notification,
    Workspace,
)
from app.services.common import IST, utcnow
from app.services.instagram.crypto import TokenCipher

from .conftest import DEV_WORKSPACE, make_settings

FERNET_KEY = Fernet.generate_key().decode()
PUBLISH_SCOPES = ["instagram_business_basic", "instagram_business_content_publish"]
FB_SCOPES = ["pages_show_list", "pages_read_engagement", "pages_manage_posts"]


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url)


@pytest.fixture
def fb_settings(db_url):
    return make_settings(
        db_url, instagram_app_id="1234567890", instagram_app_secret="test-instagram-app-secret-0001",
        instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback", instagram_graph_api_version="v26.0",
        instagram_token_encryption_key=FERNET_KEY, facebook_app_id="5550001", facebook_app_secret="test-facebook-app-secret-0001",
        facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback", facebook_retry_backoff_seconds=0)


class FakeGraph:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict]] = []
        self.deleted: list[str] = []

    def create_feed_post(self, token, page_id, data):
        assert token == "PAGE-TOKEN-D"
        self.created.append((page_id, data))
        return f"{page_id}_{len(self.created)}"

    def create_photo_post(self, token, page_id, data, image, content_type="image/jpeg"):
        self.created.append((page_id, {**data, "photo": True}))
        return f"{page_id}_p{len(self.created)}"

    def delete_object(self, token, object_id):
        self.deleted.append(object_id)

    def post(self, token, post_id):  # pragma: no cover - scheduled posts are not re-read
        return {}

    def close(self):
        pass


@pytest.fixture
def graph(monkeypatch):
    fake = FakeGraph()
    monkeypatch.setattr(tools_content, "FACEBOOK_CLIENT_FACTORY", lambda settings: fake)
    return fake


def _enable(ws, **settings):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["content_scheduler"]
    row.enabled = True
    if settings:
        row.settings = {**(row.settings or {}), **settings}
    ws.flush()
    return row


def _caption(ws, aid, platform, caption, *, source=None, connection=None, decided_by="usr-mansi"):
    """A caption the Creative studio wrote and a person approved (captions moved there on 2026-12-25)."""
    action = AgentAction(id=aid, workspace_id=DEV_WORKSPACE, agent_key="creative_studio", kind="write_post_caption",
                         payload={"platform": platform, "caption": caption, "sourceMediaId": source, "connectionId": connection},
                         status="done", requires_approval=True, decided_by=decided_by, decided_at=utcnow(), result={"approvedCaption": caption})
    ws.add(action)
    ws.flush()
    return action


def _run(ws, settings, **kw):
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "content_scheduler", **kw)
    assert run.status == "succeeded", run.error
    return run, list(ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id).order_by(AgentAction.created_at, AgentAction.id)))


def _ig(ws, cid="igc_sched1", scopes=PUBLISH_SCOPES, workspace=DEV_WORKSPACE):
    conn = InstagramConnection(id=cid, workspace_id=workspace, ig_user_id=f"ig-{cid}", username="ekoindia", status="connected",
                               granted_scopes=scopes, connected_at=utcnow() - timedelta(days=60), followers_count=5000)
    ws.add(conn)
    ws.flush()
    return conn


def _media(ws, mid, posted_at, *, reach, interactions, conn="igc_sched1", kind="REELS", permalink=None, caption="Become an SBI CSP"):
    m = InstagramMedia(id=mid, workspace_id=DEV_WORKSPACE, connection_id=conn, ig_media_id=f"ig{mid}", media_product_type=kind, caption=caption,
                       permalink=permalink or f"https://www.instagram.com/reel/{mid}/", posted_at=posted_at, first_seen_at=posted_at,
                       last_seen_at=utcnow())
    ws.add(m)
    ws.flush()
    for metric, value in (("reach", reach), ("total_interactions", interactions)):
        ws.add(InstagramMediaInsight(workspace_id=DEV_WORKSPACE, media_id=mid, metric=metric, period="lifetime", value=value, status="ok",
                                     captured_at=utcnow(), api_version="v26.0"))
    ws.flush()
    return m


def _page(ws, settings, scopes=FB_SCOPES):
    ciphertext, version = TokenCipher.from_settings(settings).encrypt("PAGE-TOKEN-D")
    page = FacebookPage(id="fbpg_d00001", workspace_id=DEV_WORKSPACE, page_id="7070", name="Eko India", status="connected", granted_scopes=scopes,
                        connected_at=utcnow(), token_ciphertext=ciphertext, token_key_version=version, followers_count=900)
    ws.add(page)
    ws.flush()
    return page


# ------------------------------------------------------------------------------------------------ pure logic
def test_parse_slot_and_default_fallback():
    assert parse_slot("tue 19:00") == (1, 19, 0) and parse_slot("Friday 07:30") == (4, 7, 30) and parse_slot("xyz 99:00") is None
    best = best_slots([], ["tue 19:00", "sat 11:00"], min_posts=8)
    assert best["source"] == "defaults" and [s["label"] for s in best["slots"]] == ["tue 19:00", "sat 11:00"]


def test_best_slots_rank_by_engagement_rate():
    posts = [{"postedAt": f"2026-11-{d:02d}T13:30:00+00:00", "reach": 1000, "interactions": 200} for d in (3, 10, 17)]   # Tue 19:00 IST, 20%
    posts += [{"postedAt": f"2026-11-{d:02d}T04:30:00+00:00", "reach": 1000, "interactions": 20} for d in (4, 11, 18, 25)]  # Wed 10:00 IST, 2%
    posts += [{"postedAt": "2026-11-05T04:30:00+00:00", "reach": None, "interactions": 5}]  # no reach, no followers → not rated
    best = best_slots(posts, ["sun 18:00"], min_posts=5)
    assert best["source"] == "history" and best["postsUsed"] == 7
    assert best["slots"][0]["label"] == "tue 19:00" and best["slots"][0]["avgRate"] == 20.0
    assert best["slots"][-1]["label"] == "sun 18:00"  # defaults fill in after the ranked buckets
    now = datetime.fromisoformat("2026-12-02T07:00:00+05:30")
    times = free_times(best["slots"], [datetime.fromisoformat("2026-12-08T18:00:00+05:30")], now, 7, 2)
    # Tue 08 Dec 19:00 is within 3 h of an already scheduled post → skipped; next ranked slot is used instead.
    assert all(abs(t - datetime.fromisoformat("2026-12-08T18:00:00+05:30")) >= timedelta(hours=3) for t, _ in times) and len(times) == 2


def test_golden_cases_pass():
    agent = ContentScheduler()
    for case in agent.golden_cases():
        actions = agent.plan(None, case["input"])
        expected = case["expected"]
        if "maxActions" in expected:
            assert len(actions) <= expected["maxActions"], case["name"]
        for kind in expected.get("kinds", []):
            assert kind in {a.kind for a in actions}, case["name"]


def test_tools_need_approval_and_the_right_permission():
    ig, fb, task = get_tool("schedule_instagram_post"), get_tool("schedule_facebook_post"), get_tool("create_task")
    assert ig.requires_approval and ig.permission == "instagram:publish" and ig.undo is not None
    assert fb.requires_approval and fb.permission == "facebook:publish" and fb.undo is not None
    assert "caption" in ig.editable_fields and "scheduledAt" in fb.editable_fields
    assert task.undo is not None


def test_a_slot_too_close_today_moves_to_next_week_instead_of_being_lost():
    # Thursday 18:04 IST: today's "thu 19:00" is under EARLIEST away; next Thursday 19:00 is 7 days + 56 min away. Found in CI.
    slots = [{"weekday": d, "hour": h, "minute": 0} for d, h in ((1, 19), (3, 19), (5, 11), (6, 18))]
    now = datetime.fromisoformat("2026-12-17T18:04:00+05:30")
    times = free_times(slots, [], now, 7, 4)
    assert len(times) == 4
    assert datetime.fromisoformat("2026-12-24T19:00:00+05:30") in [t for t, _ in times]
    assert all(t >= now + timedelta(hours=1) for t, _ in times)


# ---------------------------------------------------------------------------------------------- agent runs
def test_nothing_connected_means_no_actions(ws, settings):
    _enable(ws)
    run, actions = _run(ws, settings)
    assert actions == [] and run.counts["proposed"] == 0
    notes = " ".join(run.context_snapshot["notes"])
    assert "No Instagram account connected" in notes and "No Facebook Page connected" in notes


def test_instagram_without_publish_permission_becomes_team_tasks(ws, settings):
    _enable(ws)
    _ig(ws, scopes=["instagram_business_basic"])
    run, actions = _run(ws, settings)
    assert actions and {a.kind for a in actions} == {"create_task"}
    assert len(actions) == 4  # default target 4 a week, nothing scheduled
    task = actions[0]
    assert task.status == "proposed" and task.requires_approval  # L1: waits for a person
    assert "publishing permission" in task.payload["body"] and task.payload["href"] == "/instagram/publish"
    assert any(e["label"] == "Slot from" for e in task.evidence)  # no history → default slots, said in the evidence
    # Approving the task writes an in-app notification; undo removes it.
    task.status = "approved"
    ws.flush()
    done = runner.execute_action(ws, settings, task.id, member_id="usr-mansi")
    assert done.status == "done" and ws.get(Notification, done.result["notificationId"]) is not None
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow())
    assert get_tool("create_task").undo(ctx, done.payload, done.undo)["taskRemoved"]


def test_instagram_drafts_from_library_schedule_and_undo(live_dev_workspace, ws, settings):
    _enable(ws, mediaLibrary=[{"url": f"https://cdn.example.com/csp{i}.jpg", "type": "image"} for i in range(6)], postsPerWeek={"instagram": 2})
    _ig(ws)
    _caption(ws, "aga_cap1", "instagram", "Open an SBI CSP with Eko. Link in bio. #EkoIndia #SBICSP")
    _caption(ws, "aga_cap2", "instagram", "Serve your village as an SBI CSP. Link in bio. #EkoIndia", connection="igc_sched1")
    _caption(ws, "aga_cap_unapproved", "instagram", "Not approved by a person #EkoIndia", decided_by=None)
    run, actions = _run(ws, settings)
    assert [a.kind for a in actions] == ["schedule_instagram_post"] * 2
    assert sorted(a.payload["captionActionId"] for a in actions) == ["aga_cap1", "aga_cap2"]  # never the unapproved one
    first = actions[0]
    assert first.requires_approval and first.risk == "medium"
    assert first.payload["mediaUrl"].startswith("https://cdn.example.com/") and "#EkoIndia" in first.payload["caption"]
    when = datetime.fromisoformat(first.payload["scheduledAt"])
    assert when > utcnow() + timedelta(minutes=59)

    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi")
    dry = get_tool("schedule_instagram_post").dry_run(ctx, first.payload)
    assert dry["wouldSchedule"] and ws.scalar(select(InstagramPublication).where(InstagramPublication.connection_id == "igc_sched1")) is None

    first.status, first.final_payload = "modified", {**first.payload, "caption": "Edited caption #EkoIndia"}
    ws.flush()
    done = runner.execute_action(ws, settings, first.id, member_id="usr-mansi")
    assert done.status == "done", done.result
    pub = ws.get(InstagramPublication, done.result["publicationId"])
    assert pub.status == "scheduled" and pub.caption == "Edited caption #EkoIndia" and pub.scheduled_at is not None
    assert get_tool("schedule_instagram_post").undo(ctx, done.payload, done.undo)["status"] == "cancelled"

    # Second run: the open proposal and the scheduled post fill the week; nothing new is raised.
    _run2, again = _run(ws, settings)
    assert again == []


def test_past_schedule_is_refused_not_published_now(ws, settings):
    _ig(ws)
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi")
    payload = {"connectionId": "igc_sched1", "caption": "x", "mediaUrl": "https://cdn.example.com/a.jpg", "mediaType": "image",
               "scheduledAt": (utcnow() - timedelta(minutes=5)).isoformat()}
    with pytest.raises(ToolError, match="already passed"):
        get_tool("schedule_instagram_post").run(ctx, payload)
    with pytest.raises(ToolError, match="not_configured"):
        get_tool("schedule_instagram_post").run(ctx, {**payload, "connectionId": "igc_missing",
                                                      "scheduledAt": (utcnow() + timedelta(days=1)).isoformat()})


def test_best_slot_from_history_is_used(ws, settings):
    _enable(ws, mediaLibrary=[{"url": "https://cdn.example.com/one.jpg", "type": "image"}], postsPerWeek={"instagram": 1}, minPostsForSlots=6)
    _ig(ws)
    # T-3: the strong slot must be more than the scheduler's 1 h minimum lead (EARLIEST) away whenever the test runs:
    # from 18:00 IST it uses tomorrow's weekday (between 19:00 and 20:00, today's 20:00 slot is too close and is skipped).
    now_ist = utcnow().astimezone(IST)
    day = now_ist if now_ist.hour < 18 else now_ist + timedelta(days=1)
    base = day.replace(hour=20, minute=0, second=0, microsecond=0) - timedelta(days=28)
    for i in range(4):  # strong slot: this weekday 20:00 IST
        _media(ws, f"igm_hi{i}", base + timedelta(days=7 * i), reach=1000, interactions=300)
    for i in range(4):  # weak slot: the next weekday 09:00 IST
        _media(ws, f"igm_lo{i}", base + timedelta(days=7 * i + 1, hours=-11), reach=1000, interactions=10)
    _caption(ws, "aga_cap_slot", "instagram", "Open an SBI CSP with Eko. Link in bio. #EkoIndia")
    run, actions = _run(ws, settings)
    assert len(actions) == 1
    local = datetime.fromisoformat(actions[0].payload["scheduledAt"]).astimezone(IST)
    assert (local.weekday(), local.hour) == (base.weekday(), 20)
    assert any(e["label"] == "Avg engagement rate in this slot" and e["value"] == "30.0%" for e in actions[0].evidence)
    assert run.context_snapshot["instagramPosts"][0]["interactions"] in (300, 10)


def test_top_reel_reposted_to_facebook_as_link_post_then_undo(live_dev_workspace, ws, fb_settings, graph):
    _enable(ws, postsPerWeek={"facebook": 1, "instagram": 0})
    _ig(ws)
    _page(ws, fb_settings)
    _media(ws, "igm_top", utcnow() - timedelta(days=3), reach=4000, interactions=900, caption="Top reel caption")
    _media(ws, "igm_low", utcnow() - timedelta(days=4), reach=4000, interactions=50)
    _media(ws, "igm_old", utcnow() - timedelta(days=45), reach=4000, interactions=5000)  # older than 30 days → not reused
    _caption(ws, "aga_cap_fb_other", "facebook", "Caption for another reel", source="igm_low")
    _caption(ws, "aga_cap_fb", "facebook", "Top reel caption\n\nWatch it on our Instagram: https://www.instagram.com/reel/igm_top/", source="igm_top")
    run, actions = _run(ws, fb_settings)
    assert [a.kind for a in actions] == ["schedule_facebook_post"]
    repost = actions[0]
    assert repost.target_id == "igm_top" and repost.requires_approval
    assert repost.payload["link"] == "https://www.instagram.com/reel/igm_top/" and repost.payload["imageAssetId"] is None
    assert repost.payload["caption"].startswith("Top reel caption") and "Watch it on our Instagram" in repost.payload["caption"]
    assert "uploaded file" in repost.rationale

    repost.status = "approved"
    ws.flush()
    done = runner.execute_action(ws, fb_settings, repost.id, member_id="usr-mansi")
    assert done.status == "done", done.result
    page_id, data = graph.created[0]
    assert page_id == "7070" and data["published"] == "false" and data["link"].endswith("/igm_top/")
    post = ws.get(FacebookPost, done.result["postId"])
    assert post.status == "scheduled" and post.scheduled_publish_time is not None

    ctx = AgentContext(db=ws, settings=fb_settings, workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi")
    assert get_tool("schedule_facebook_post").undo(ctx, done.payload, done.undo)["status"] == "deleted"
    assert graph.deleted == [post.fb_post_id]

    _run2, again = _run(ws, fb_settings)  # the reel was reposted (done) → never proposed again
    assert all(a.target_id != "igm_top" for a in again)


def test_facebook_not_configured_skips_reposts(ws, settings, fb_settings):
    _enable(ws, postsPerWeek={"facebook": 2, "instagram": 0})
    _page(ws, fb_settings)  # Page row exists, but the app (FACEBOOK_APP_ID…) is not configured in these settings
    run, actions = _run(ws, settings)
    assert actions == [] and "cannot be posted to" in " ".join(run.context_snapshot["notes"])
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi")
    with pytest.raises(ToolError, match="not_configured"):
        get_tool("schedule_facebook_post").dry_run(ctx, {"pageId": "fbpg_d00001", "caption": "x",
                                                         "scheduledAt": (utcnow() + timedelta(days=1)).isoformat()})


def test_other_workspace_accounts_are_invisible(connection, ws, settings):
    other = "ws-sched-other"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=other, name="Other", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 11, 1),
                        reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1),
                        baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        s.flush()
        s.add(InstagramConnection(id="igc_sched_other", workspace_id=other, ig_user_id="ig-other", username="other", status="connected",
                                  granted_scopes=PUBLISH_SCOPES, connected_at=utcnow()))
        s.commit()
    _enable(ws)
    run, actions = _run(ws, settings)
    assert actions == [] and run.context_snapshot["instagram"] == []


def test_without_an_approved_caption_the_post_waits_for_creative_studio(ws, settings):
    """Phase 3 (2026-12-25): the Content scheduler only schedules; captions are the Creative studio's and need a person's yes."""
    from app.agents.registry import AGENTS

    _enable(ws, mediaLibrary=[{"url": "https://cdn.example.com/wait.jpg", "type": "image"}], postsPerWeek={"instagram": 1})
    _ig(ws)
    _caption(ws, "aga_cap_pending", "instagram", "Still waiting for a person #EkoIndia", decided_by=None)
    run, actions = _run(ws, settings)
    assert actions == []
    waiting = run.context_snapshot["waitingForCaption"]
    assert len(waiting) == 1 and waiting[0]["platform"] == "instagram" and waiting[0]["connectionId"] == "igc_sched1"
    assert AGENTS["content_scheduler"].after_run_events(run.context_snapshot) == ["post.caption_needed"]
    assert "caption" not in {k.lower() for k in AGENTS["content_scheduler"].default_settings}
