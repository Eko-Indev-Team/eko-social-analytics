"""Unit 5 (DEMO-2): a demonstration workspace never changes anything at Meta, even when a genuine connection and
credential are stored in it — for every provider mutation family, from a person, an agent, a worker, a retry or a
webhook — enforced at the initiating side and at the provider boundary. Credentials, connections and sample data are
preserved; local planning still works; nothing simulated is presented as a Meta result. A live workspace is
unaffected (the live paths are covered by the feature suites, which run in a live workspace).

Meta is always simulated (``httpx.MockTransport``); the session-wide guard in ``conftest`` refuses any real network.
"""

from __future__ import annotations

import ast
import pathlib
import re
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.agents import runner
from app.agents.tools import _REGISTRY
from app.core.tenancy import bind_workspace
from app.models import AdsOperation, AdsStudioDraft, FacebookComment, FacebookPage, FacebookPost, InstagramPublication, Workspace
from app.services import demo_policy
from app.services.ads.studio.meta import MetaConfig, MetaStudioClient
from app.services.facebook import actions as fb_actions
from app.services.facebook.provider import FacebookClient
from app.services.instagram.provider import InstagramClient

from .conftest import DEV_WORKSPACE, api, make_settings
from .test_ads_studio_api import LIVE, declare, make_draft, reference, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import PNG, FakeMeta
from .test_instagram_publishing import (  # noqa: F401 — imported fixtures
    account, ads_meta, client_as, make_app, meta, owner, post, step,
)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")
BACKEND = pathlib.Path(__file__).resolve().parents[1]


def _is_demo(connection) -> bool:
    return connection.execute(text("SELECT is_demo FROM workspaces WHERE id = :w"), {"w": DEV_WORKSPACE}).scalar()


@pytest.fixture
def demo_ws(connection):
    assert _is_demo(connection) is True  # the seeded development workspace is the demonstration workspace
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        yield s


def _live_draft_in_demo(connection, admin) -> str:
    """A real draft, then recorded as already live and running (as if it had been published before the policy)."""
    d = make_draft(admin, brief={"objective": "traffic"})
    connection.execute(text("UPDATE ads_studio_drafts SET mode = 'live', status = 'active', "
                            "meta_ids = '{\"campaign_id\": \"c1\", \"ad_set_id\": \"s1\", \"ad_id\": \"a1\"}'::jsonb, "
                            "result = '{\"activated_at\": \"2026-12-01T00:00:00+00:00\"}'::jsonb WHERE id = :d"), {"d": d["id"]})
    return d["id"]


# ======================================================================================= Ad Studio (all families)
def test_ad_studio_never_changes_meta_from_a_demo_workspace(studio, reference, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)  # a genuine-looking server credential is configured
    d = make_draft(admin, brief={"objective": "traffic"})
    admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    out = declare(admin, d["id"])  # a local compliance record: allowed
    assert out["workspaceDemo"] is True and out["canPublish"] is False and "Demonstration workspace" in out["notes"][0]
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace" and r.json()["error"]["details"]["simulated"] is False
    live = _live_draft_in_demo(connection, admin)
    for method, path, body in (
        ("post", f"/ads/studio/drafts/{live}/activate", {"confirmDailyBudget": 400}),
        ("post", f"/ads/studio/drafts/{live}/delivery", {"status": "paused"}),
        ("post", f"/ads/studio/drafts/{live}/delivery", {"status": "active", "confirmDailyBudget": 400}),
        ("patch", f"/ads/studio/drafts/{live}/business-campaign", {"pause": True}),
        ("patch", f"/ads/studio/drafts/{live}/business-campaign", {"dailyBudget": 300}),
        ("patch", f"/ads/studio/drafts/{live}/business-campaign", {"name": "Renamed"}),
    ):
        res = getattr(admin, method)(api(path), json=body)
        assert res.status_code == 409 and res.json()["error"]["code"] == "demo_workspace", (path, body, res.text)
    assert meta.requests == []  # not even a read: refused before anything else
    with Session(bind=connection) as s:
        assert s.scalar(select(AdsOperation.id).where(AdsOperation.workspace_id == DEV_WORKSPACE)) is None  # nothing journalled
    # Local planning keeps working (a duplicate is a local dry run; nothing is sent).
    dup = admin.post(api(f"/ads/studio/drafts/{live}/duplicate"))
    assert dup.status_code == 201 and dup.json()["mode"] == "dry_run" and meta.requests == []
    e = admin.get(api(f"/ads/studio/drafts/{live}/eligibility"), params={"action": "activate"}).json()
    assert e["eligible"] is False and e["blocking"] == ["workspace_mode"]


def test_demo_campaigns_keep_local_planning_and_never_reach_meta(studio, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    live = _live_draft_in_demo(connection, admin)
    camp = admin.post(api("/campaigns"), json={"name": "Synthetic demo plan", "objective": "Lead Generation", "platform": "facebook",
                                                "status": "draft", "startDate": "2026-12-20", "endDate": "2026-12-30", "studioDraftId": live})
    assert camp.status_code == 201, camp.text
    cid = camp.json()["id"]
    r = admin.post(api(f"/campaigns/{cid}/meta-status"), json={"status": "paused"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace" and meta.requests == []


# ======================================================================================= Facebook
def test_facebook_post_and_comment_actions_are_refused_before_any_provider_call(demo_ws):
    page = FacebookPage(id="fbpg_demo0001", workspace_id=DEV_WORKSPACE, page_id="1", name="Demo", status="connected")
    post = FacebookPost(id="fbpo_demo0001", workspace_id=DEV_WORKSPACE, page_id=page.id, fb_post_id="1_2", status="published")
    comment = FacebookComment(id="fbcm_demo0001", workspace_id=DEV_WORKSPACE, page_id=page.id, fb_comment_id="3")
    never = SimpleNamespace()  # any provider call would fail loudly: the refusal comes first
    calls = [
        lambda: fb_actions.create_post(demo_ws, never, never, page=page, member_id="usr-mansi",
                                       body=fb_actions.NewPost(message="x", link=None, image_asset_id=None, scheduled_at=None)),
        lambda: fb_actions.create_post(demo_ws, never, never, page=page, member_id="usr-mansi",  # a post scheduled on Facebook
                                       body=fb_actions.NewPost(message="x", link=None, image_asset_id=None,
                                                               scheduled_at=__import__("datetime").datetime(2027, 1, 1, tzinfo=__import__("datetime").timezone.utc))),
        lambda: fb_actions.delete_post(demo_ws, never, never, post),
        lambda: fb_actions.reply(demo_ws, never, never, comment, "Thanks"),
        lambda: fb_actions.set_hidden(demo_ws, never, never, comment, True),
        lambda: fb_actions.delete_comment(demo_ws, never, never, comment),
    ]
    for call in calls:
        with pytest.raises(demo_policy.DemoProviderWriteRefused):
            call()


def test_facebook_webhook_subscription_routes_are_refused(client):
    for method in ("post", "delete"):
        r = getattr(client, method)(api("/facebook/business/subscribe"))
        assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace"


# ======================================================================================= Instagram
def test_instagram_publishing_is_refused_and_a_queued_post_never_reaches_meta(owner, account, meta, connection):
    r = post(owner, accountId=account, kind="image", caption="Synthetic", items=[{"type": "image", "url": "https://cdn.example.com/1.jpg"}])
    assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace"
    # A post queued by any other path (e.g. while the workspace was live, or a stale message) ends at the worker boundary.
    connection.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(is_demo=False))
    queued = post(owner, accountId=account, kind="image", caption="Synthetic", items=[{"type": "image", "url": "https://cdn.example.com/1.jpg"}])
    assert queued.status_code == 201, queued.text
    connection.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(is_demo=True))
    meta.created.clear()
    assert step(owner.app, queued.json()["id"]) == "failed"
    with Session(bind=connection) as s:
        pub = s.get(InstagramPublication, queued.json()["id"])
        assert pub.status == "failed" and pub.error_code == "demo_workspace"
    assert meta.created == []  # no container was created


def test_instagram_webhook_subscription_is_refused_and_disconnect_never_calls_meta(owner, account, meta):
    for path in (f"/integrations/instagram/accounts/{account}/webhooks/subscribe", f"/integrations/instagram/accounts/{account}/webhooks/unsubscribe"):
        r = owner.post(api(path))
        assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace", r.text
    before = len(getattr(meta, "requests", []))
    out = owner.post(api(f"/integrations/instagram/accounts/{account}/disconnect"))
    assert out.status_code == 200  # disconnecting stays possible (local); Meta's subscription is not touched from a demo workspace
    assert len(getattr(meta, "requests", [])) == before


# ======================================================================================= agents, workers, webhooks
def test_every_meta_changing_agent_tool_is_flagged_and_refused_in_a_demo_workspace(demo_ws):
    flagged = {name for name, tool in _REGISTRY.items() if tool.provider_mutation}
    assert flagged >= {"pause_ad", "resume_ad", "change_budget", "schedule_instagram_post", "schedule_facebook_post",
                       "reply_instagram_comment", "reply_facebook_comment", "hide_comment", "send_instagram_dm"}
    action = SimpleNamespace(workspace_id=DEV_WORKSPACE, kind="pause_ad")
    for name in sorted(flagged):
        with pytest.raises(demo_policy.DemoProviderWriteRefused):
            with runner._provider_scope(demo_ws, action, _REGISTRY[name]):
                pass
    live_action = SimpleNamespace(workspace_id=DEV_WORKSPACE, kind="notify")
    with runner._provider_scope(demo_ws, live_action, _REGISTRY["notify"]):  # a local tool is unaffected
        pass


def test_background_reconciliation_selects_live_workspaces_only(demo_ws, db_url):
    from datetime import timedelta

    from sqlalchemy.orm import sessionmaker

    from app.services.ads import operations
    from app.services.common import utcnow

    demo_ws.add(AdsOperation(id="aop_demo00000001", workspace_id=DEV_WORKSPACE, target_key="meta_ad:1", operation="pause", state="unknown",
                             idempotency_key="demo", request_fingerprint="x" * 64, next_reconcile_at=utcnow() - timedelta(minutes=5)))
    demo_ws.commit()
    factory = sessionmaker(bind=demo_ws.get_bind(), join_transaction_mode="create_savepoint")
    counts = operations.reconcile_due(factory, make_settings(db_url, **LIVE), transport=FakeMeta().transport)
    assert counts["checked"] == 0


# ======================================================================================= provider boundary
def test_the_provider_boundary_refuses_any_mutation_outside_a_live_scope():
    hits = []
    transport = httpx.MockTransport(lambda r: hits.append(r) or httpx.Response(200, json={"id": "1", "success": True}))
    from .test_facebook import fb_settings

    fb = FacebookClient(fb_settings("postgresql+psycopg://u:p@127.0.0.1:1/x"), transport=transport)
    for call in (lambda: fb.reply_to_comment("t", "1", "x"), lambda: fb.set_comment_hidden("t", "1", True), lambda: fb.delete_object("t", "1"),
                 lambda: fb.create_feed_post("t", "1", {"message": "x"}), lambda: fb.subscribe_page("t", "1", include_leads=False),
                 lambda: fb.unsubscribe_page("t", "1"), lambda: fb.create_comment("t", "1_2", "x"),
                 lambda: fb.reschedule_post("t", "1_2", 1900000000), lambda: fb.upload_unpublished_photo("t", "1", b"\xff\xd8"),
                 lambda: fb.create_video_post("t", "1", {"published": "false"}, b"\x00")):
        with pytest.raises(demo_policy.ProviderWriteUnscoped):
            call()
    ig = InstagramClient(fb_settings("postgresql+psycopg://u:p@127.0.0.1:1/x"), transport=transport)
    for call in (lambda: ig.create_container("t", "1", {}), lambda: ig.publish_container("t", "1", "2"),
                 lambda: ig.reply_to_comment("t", "1", "x"), lambda: ig.set_comment_hidden("t", "1", True),
                 lambda: ig.create_comment("t", "1", "x")):
        with pytest.raises(demo_policy.ProviderWriteUnscoped):
            call()
    # Low-level helpers too (the agent DM path posts through them): every non-GET request needs a live scope.
    for call in (lambda: ig._graph_post("1/messages", "t", {"message": "x"}), lambda: ig._request("DELETE", "https://graph.facebook.com/v26.0/1/subscribed_apps"),
                 lambda: fb._post("1/feed", "t", {"message": "x"}), lambda: fb._request("DELETE", "https://graph.facebook.com/v26.0/1")):
        with pytest.raises(demo_policy.ProviderWriteUnscoped):
            call()
    ads = MetaStudioClient(MetaConfig(token="synthetic", api_version="v26.0", account_id="act_1", page_id=""), transport=transport)
    with pytest.raises(demo_policy.ProviderWriteUnscoped):
        ads.set_status("1", "ACTIVE")
    assert hits == []  # nothing was sent


GUARDED = {"revoke", "subscribe_page", "unsubscribe_page", "create_feed_post", "create_photo_post", "delete_object", "reply_to_comment",
           "set_comment_hidden", "subscribe_webhooks", "unsubscribe_webhooks", "create_container", "publish_container", "set_status",
           "update_object", "create", "create_lead_form", "upload_image", "upload_video",
           # Post calendar: first comments, Facebook video / multi-photo posts and moving a scheduled post.
           "create_comment", "create_video_post", "upload_unpublished_photo", "reschedule_post"}
RUNNER_SCOPED = {"app/agents/tools_engagement.py", "app/agents/tools_content.py", "app/agents/tools_ads.py", "app/agents/tools_leads.py"}
# Helpers whose only caller opens the scope around them (checked below).
SCOPED_HELPERS = {("app/services/instagram/publishing.py", "_create_containers"), ("app/services/instagram/publishing.py", "_check_and_publish"),
                  ("app/services/facebook/actions.py", "_send_video"), ("app/services/facebook/actions.py", "_send_photos"),
                  # The Ad Studio media uploader: only used inside "ads.publish" and "ads.upload_media" scopes (checked below).
                  ("app/services/ads/studio/media.py", "image"), ("app/services/ads/studio/media.py", "media")}
CLIENT_MODULES = {"app/services/facebook/provider.py", "app/services/instagram/provider.py", "app/services/ads/studio/meta.py",
                  "app/services/ads/studio/publish.py"}


def test_every_provider_mutation_call_site_is_inside_a_live_scope():
    """Static guard: every call of a mutating Meta client method is inside a function that opens ``provider_writes``,
    or in an agent tool module (the runner opens the scope), or in the client / publisher modules themselves."""
    offenders = []
    for path in sorted((BACKEND / "app").rglob("*.py")):
        rel = path.relative_to(BACKEND).as_posix()
        if rel in CLIENT_MODULES or rel in RUNNER_SCOPED:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            source = ast.get_source_segment(path.read_text(encoding="utf-8"), fn) or ""
            for call in [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]:
                receiver = ast.unparse(call.func.value)
                if (rel, fn.name) in SCOPED_HELPERS:
                    continue
                if call.func.attr in GUARDED and ("client" in receiver.lower()) and "provider_writes" not in source:
                    offenders.append(f"{rel}:{call.lineno} {fn.name} → {receiver}.{call.func.attr}")
    assert offenders == []
    publishing = (BACKEND / "app/services/instagram/publishing.py").read_text(encoding="utf-8")
    worker = publishing[publishing.index("def execute_publication"):publishing.index("def _check_and_publish")]
    assert 'provider_writes(db, pub.workspace_id, "instagram.publish")' in worker and "_create_containers(" in worker
    actions = (BACKEND / "app/services/facebook/actions.py").read_text(encoding="utf-8")
    create = actions[actions.index("def create_post"):actions.index("def _send_video")]
    scoped = create[create.index('with provider_writes(db, page.workspace_id, "facebook.create_post"):'):create.index("except FacebookError")]
    assert "_send_video(" in scoped and "_send_photos(" in scoped
    assert actions.count("_send_video(") == 2 and actions.count("_send_photos(") == 2  # the definition + the one scoped call
    assert publishing.count("_create_containers(") == 2 and publishing.count("_check_and_publish(") == 2  # definition + the one scoped call
    # The media uploader's methods run only inside a provider_writes scope: publish calls _upload_media inside its
    # "ads.publish" block, and Preview on Meta uses the uploader only inside its "ads.upload_media" block.
    uploader_users = sorted(p.relative_to(BACKEND).as_posix() for p in (BACKEND / "app").rglob("*.py") if "Uploader(" in p.read_text(encoding="utf-8"))
    assert uploader_users == ["app/services/ads/controls.py", "app/services/ads/studio/meta_preview.py"]
    controls = (BACKEND / "app/services/ads/controls.py").read_text(encoding="utf-8")
    assert controls.count("_upload_media(") == 2 and controls.count("Uploader(") == 1
    scope = controls.index('provider_writes(db, draft.workspace_id, "ads.publish")')
    assert scope < controls.index("media_refs = _upload_media(") < controls.index("def ", scope)
    preview = (BACKEND / "app/services/ads/studio/meta_preview.py").read_text(encoding="utf-8")
    opened = preview.index('provider_writes(db, draft.workspace_id, "ads.upload_media")')
    assert all(m.start() > opened for m in re.finditer(r"uploader\.(all_for|image|media)\(", preview))
    for module in RUNNER_SCOPED:  # those modules' Meta-changing tools are flagged (the runner refuses them in demo)
        text_ = (BACKEND / module).read_text(encoding="utf-8")
        if any(f".{m}(" in text_ for m in ("reply_to_comment", "set_comment_hidden", "create_post", "set_delivery", "pause_synced_ad")):
            assert "provider_mutation=True" in text_, module


def test_webhook_processing_never_calls_a_mutating_client_method():
    for path in sorted((BACKEND / "app" / "services" / "webhooks").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert not any(f".{m}(" in source for m in GUARDED - {"create"}), path.name


def test_a_missing_or_unknown_workspace_fails_closed_for_provider_writes(demo_ws):
    for workspace in (None, "", "ws-does-not-exist"):
        with pytest.raises(demo_policy.DemoProviderWriteRefused):
            demo_policy.ensure_provider_writes_allowed(demo_ws, workspace, "test")
        with pytest.raises(demo_policy.DemoProviderWriteRefused):
            with demo_policy.provider_writes(demo_ws, workspace, "test"):
                pass
    assert demo_policy.current_provider_scope() is None
