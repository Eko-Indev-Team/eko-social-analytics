"""Wave 0 B5: server-enforced read-only integration mode.

``NADIA_INTEGRATION_MODE=read_only`` (the default) lets NADIA read from Meta and complete OAuth, but refuses every change at
Meta for every workspace, live ones included: ads (create, activate, pause, resume, duplicate to Meta, budget, edits),
organic posts, comments, messages, webhook (un)subscription and provider-side credential revocation, whether a person, an
agent, a worker, a scheduled task or a direct client call asks, and whatever Meta IDs the request names. Missing
configuration fails closed. Meta is always simulated (``httpx.MockTransport``); nothing here reaches the network.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text, update
from sqlalchemy.orm import Session

from app.agents import runner
from app.agents.tools import _REGISTRY
from app.core.config import Settings
from app.core.tenancy import bind_workspace
from app.models import FacebookComment, FacebookPage, FacebookPost, InstagramPublication, Workspace
from app.services import demo_policy
from app.services.ads.studio.meta import MetaConfig, MetaStudioClient
from app.services.credentials.revocation import Outcome, RevocationClient
from app.services.facebook import actions as fb_actions
from app.services.facebook.provider import FacebookClient
from app.services.instagram.provider import TOKEN_URL, InstagramClient

from .conftest import DEV_WORKSPACE, api, make_settings, make_workspace_live
from .test_ads_studio_api import LIVE, declare, make_draft, reference, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import PNG, FakeMeta
from .test_demo_provider_mutations import _live_draft_in_demo
from .test_facebook import fb_settings
from .test_instagram_publishing import (  # noqa: F401 — imported fixtures
    account, ads_meta, client_as, make_app, meta, owner, post, step,
)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")
READ_ONLY = "integration_read_only"


def _make_live(connection) -> None:
    make_workspace_live(connection)  # the workspace and the test accounts' memberships become live (sample rows stay demo)


@pytest.fixture
def read_only():
    demo_policy._mode = "read_only"
    yield
    demo_policy._mode = "live"


@pytest.fixture
def live_ws(connection):
    _make_live(connection)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        yield s


def _refused(res) -> bool:
    return res.status_code == 409 and res.json()["error"]["code"] == READ_ONLY


# ================================================================================ configuration and fail-closed default
def test_the_default_is_read_only_and_only_live_lifts_it(monkeypatch):
    assert Settings.model_fields["nadia_integration_mode"].default == "read_only"
    demo_policy.configure_integration_mode(make_settings("postgresql+psycopg://u:p@127.0.0.1:1/x", nadia_integration_mode="read_only"))
    assert demo_policy.integration_read_only() is True
    demo_policy.configure_integration_mode(make_settings("postgresql+psycopg://u:p@127.0.0.1:1/x"))  # the test factory opts into live
    assert demo_policy.integration_read_only() is False
    demo_policy.configure_integration_mode(SimpleNamespace())  # no attribute at all: read-only
    assert demo_policy.integration_read_only() is True
    # An unconfigured process reads the settings; when they cannot be read it stays read-only (fail closed).
    demo_policy._mode = None

    def broken():
        raise RuntimeError("settings unreadable")

    monkeypatch.setattr("app.core.config.get_settings", broken)
    assert demo_policy.integration_read_only() is True
    with pytest.raises(ValueError):
        make_settings("postgresql+psycopg://u:p@127.0.0.1:1/x", nadia_integration_mode="writes_please")


def test_the_api_app_and_the_worker_configure_the_mode_at_start_up(db_url):
    from app.main import create_app

    create_app(make_settings(db_url, nadia_integration_mode="read_only"))
    assert demo_policy.integration_read_only() is True
    create_app(make_settings(db_url, nadia_integration_mode="live"))
    assert demo_policy.integration_read_only() is False
    worker = (__import__("pathlib").Path(__file__).resolve().parents[1] / "app/worker/celery_app.py").read_text(encoding="utf-8")
    assert "configure_integration_mode(_settings)" in worker


# ================================================================================ provider boundary: direct client calls
def test_direct_client_mutations_are_refused_even_inside_a_forged_live_scope(read_only):
    hits: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda r: hits.append(r) or httpx.Response(200, json={"id": "1", "success": True}))
    settings = fb_settings("postgresql+psycopg://u:p@127.0.0.1:1/x")
    fb = FacebookClient(settings, transport=transport)
    ig = InstagramClient(settings, transport=transport)
    ads = MetaStudioClient(MetaConfig(token="synthetic", api_version="v26.0", account_id="act_1", page_id="1"), transport=transport)
    token = demo_policy._scope.set(demo_policy.ProviderWriteScope(DEV_WORKSPACE, "forged"))  # a caller that skipped the checks
    try:
        calls = [
            lambda: fb.create_feed_post("t", "1", {"message": "x"}), lambda: fb.create_photo_post("t", "1", {}, PNG),
            lambda: fb.delete_object("t", "1"), lambda: fb.reply_to_comment("t", "1", "x"), lambda: fb.set_comment_hidden("t", "1", True),
            lambda: fb.subscribe_page("t", "1", include_leads=True), lambda: fb.unsubscribe_page("t", "1"),
            lambda: ig.create_container("t", "1", {}), lambda: ig.publish_container("t", "1", "2"),
            lambda: ig.reply_to_comment("t", "1", "x"), lambda: ig.set_comment_hidden("t", "1", True),
            lambda: ig.subscribe_webhooks("t", "1"), lambda: ig.unsubscribe_webhooks("t", "1"),
            # low-level helpers (the agent DM path posts through them) and raw transports
            lambda: ig._graph_post("1/messages", "t", {"message": "x"}), lambda: ig._request("DELETE", "https://graph.facebook.com/v26.0/1/subscribed_apps"),
            lambda: fb._post("1/feed", "t", {"message": "x"}), lambda: fb._request("DELETE", "https://graph.facebook.com/v26.0/1"),
            # Marketing API: activation, pause, budget and edits on any ID, including IDs typed in by hand
            lambda: ads.set_status("120000000000001", "ACTIVE"), lambda: ads.set_status("120000000000001", "PAUSED"),
            lambda: ads.update_object("120000000000001", {"daily_budget": 50000}), lambda: ads.update_object("999", {"name": "x"}),
            lambda: ads._request("POST", "/act_1/campaigns", json={"name": "x"}), lambda: ads._request("DELETE", "/120000000000001"),
        ]
        for call in calls:
            with pytest.raises(demo_policy.IntegrationReadOnlyRefused):
                call()
    finally:
        demo_policy._scope.reset(token)
    assert hits == []  # nothing was sent


def test_oauth_token_exchange_and_reads_still_work(read_only):
    seen: list[tuple[str, str]] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append((r.method, str(r.url).split("?")[0]))
        if str(r.url).startswith(TOKEN_URL):
            return httpx.Response(200, json={"access_token": "short-token", "user_id": 17841400000000001, "permissions": ["instagram_business_basic"]})
        return httpx.Response(200, json={"access_token": "fb-token", "token_type": "bearer", "data": []})

    settings = fb_settings("postgresql+psycopg://u:p@127.0.0.1:1/x")
    ig = InstagramClient(settings, transport=httpx.MockTransport(handler))
    assert ig.exchange_code("code-1").access_token == "short-token"  # POST to the OAuth token URL is not a mutation
    fb = FacebookClient(settings, transport=httpx.MockTransport(handler))
    assert fb.exchange_code("code-2") == "fb-token"  # GET
    assert ("POST", TOKEN_URL) in seen and all(m == "GET" for m, u in seen if u != TOKEN_URL)


# ================================================================================ initiating side: services and routes
def test_facebook_post_and_comment_actions_are_refused_in_a_live_workspace(live_ws, read_only):
    page = FacebookPage(id="fbpg_ro000001", workspace_id=DEV_WORKSPACE, page_id="1", name="Synthetic", status="connected")
    post_ = FacebookPost(id="fbpo_ro000001", workspace_id=DEV_WORKSPACE, page_id=page.id, fb_post_id="1_2", status="published")
    comment = FacebookComment(id="fbcm_ro000001", workspace_id=DEV_WORKSPACE, page_id=page.id, fb_comment_id="3")
    never = SimpleNamespace()  # any provider call would fail loudly: the refusal comes first
    for call in (
        lambda: fb_actions.create_post(live_ws, never, never, page=page, member_id="usr-mansi",
                                       body=fb_actions.NewPost(message="x", link=None, image_asset_id=None, scheduled_at=None)),
        lambda: fb_actions.delete_post(live_ws, never, never, post_),
        lambda: fb_actions.reply(live_ws, never, never, comment, "Thanks"),
        lambda: fb_actions.set_hidden(live_ws, never, never, comment, True),
        lambda: fb_actions.delete_comment(live_ws, never, never, comment),
    ):
        with pytest.raises(demo_policy.IntegrationReadOnlyRefused):
            call()


def test_ad_studio_and_synced_campaign_changes_are_refused_with_any_ids(studio, reference, connection, read_only):
    meta = FakeMeta()
    demo_policy._mode = "live"
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = make_draft(admin, brief={"objective": "traffic"})
    admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    declare(admin, d["id"])  # (local records first: the seeded members are demo rows, hidden once the workspace is live)
    live = _live_draft_in_demo(connection, admin)  # a draft recorded as live with Meta IDs (as if resolved by hand)
    camp = admin.post(api("/campaigns"), json={"name": "Synthetic plan", "objective": "Lead Generation", "platform": "facebook",
                                                "status": "draft", "startDate": "2026-12-20", "endDate": "2026-12-30", "studioDraftId": live})
    assert camp.status_code == 201, camp.text
    demo_policy._mode = "read_only"  # the app above configured live; read-only is switched on for the requests below
    _make_live(connection)
    assert _refused(admin.post(api(f"/ads/studio/drafts/{d['id']}/publish")))
    for method, path, body in (
        ("post", f"/ads/studio/drafts/{live}/activate", {"confirmDailyBudget": 400}),
        ("post", f"/ads/studio/drafts/{live}/delivery", {"status": "paused"}),
        ("post", f"/ads/studio/drafts/{live}/delivery", {"status": "active", "confirmDailyBudget": 400}),
        ("patch", f"/ads/studio/drafts/{live}/business-campaign", {"pause": True}),
        ("patch", f"/ads/studio/drafts/{live}/business-campaign", {"dailyBudget": 300}),
        ("patch", f"/ads/studio/drafts/{live}/business-campaign", {"name": "Renamed"}),
    ):
        res = getattr(admin, method)(api(path), json=body)
        assert _refused(res), (path, body, res.text)
    assert _refused(admin.post(api(f"/campaigns/{camp.json()['id']}/meta-status"), json={"status": "paused"}))
    assert meta.requests == []  # not even a read: refused before anything else


def test_webhook_subscription_routes_are_refused_and_report_why(client, connection, read_only):
    _make_live(connection)
    for method in ("post", "delete"):
        res = getattr(client, method)(api("/facebook/business/subscribe"))
        assert _refused(res), res.text
        assert "read-only integration mode" in res.json()["error"]["message"]


def test_instagram_publish_subscribe_and_disconnect_in_read_only_mode(owner, account, meta, connection):
    _make_live(connection)
    queued = post(owner, accountId=account, kind="image", caption="Synthetic", items=[{"type": "image", "url": "https://cdn.example.com/1.jpg"}])
    assert queued.status_code == 201, queued.text  # queued while live
    demo_policy._mode = "read_only"
    try:
        res = post(owner, accountId=account, kind="image", caption="Synthetic", items=[{"type": "image", "url": "https://cdn.example.com/1.jpg"}])
        assert _refused(res), res.text
        for path in (f"/integrations/instagram/accounts/{account}/webhooks/subscribe", f"/integrations/instagram/accounts/{account}/webhooks/unsubscribe"):
            assert _refused(owner.post(api(path)))
        # The worker boundary: a post queued before the switch never reaches Meta, and says why.
        meta.created.clear()
        assert step(owner.app, queued.json()["id"]) == "failed"
        with Session(bind=connection) as s:
            pub = s.get(InstagramPublication, queued.json()["id"])
            assert pub.status == "failed" and pub.error_code == READ_ONLY
        assert meta.created == []
        # Disconnect's best-effort unsubscribe (and the Facebook equivalent) runs only when provider writes are allowed: in
        # read-only mode they are not, so disconnecting stays local and leaves Meta's subscription in place.
        with Session(bind=connection) as s:
            bind_workspace(s, DEV_WORKSPACE)
            assert demo_policy.provider_writes_allowed(s, DEV_WORKSPACE) is False
    finally:
        demo_policy._mode = "live"


# ================================================================================ agents, workers, schedulers, revocation
def test_every_meta_changing_agent_tool_is_refused_in_a_live_workspace(live_ws, read_only):
    flagged = {name for name, tool in _REGISTRY.items() if tool.provider_mutation}
    assert flagged >= {"pause_ad", "resume_ad", "change_budget", "schedule_instagram_post", "schedule_facebook_post",
                       "reply_instagram_comment", "reply_facebook_comment", "hide_comment", "send_instagram_dm"}
    for name in sorted(flagged):
        action = SimpleNamespace(workspace_id=DEV_WORKSPACE, kind=name)
        with pytest.raises(demo_policy.IntegrationReadOnlyRefused):
            with runner._provider_scope(live_ws, action, _REGISTRY[name]):
                pass
    with runner._provider_scope(live_ws, SimpleNamespace(workspace_id=DEV_WORKSPACE, kind="notify"), _REGISTRY["notify"]):
        pass  # a local tool is unaffected


def test_provider_side_credential_revocation_is_reported_as_not_sent(read_only):
    hits: list[httpx.Request] = []
    settings = fb_settings("postgresql+psycopg://u:p@127.0.0.1:1/x", meta_grant_revocation_enabled=True)
    with RevocationClient(settings, transport=httpx.MockTransport(lambda r: hits.append(r) or httpx.Response(200, json={"success": True}))) as client:
        result = client.revoke("17841400000000001")
    assert result.outcome == Outcome.NOT_SENT and result.error_class == READ_ONLY and "read-only" in (result.message or "")
    assert hits == []


def test_the_facebook_scheduler_respects_sync_scheduler_enabled(live_ws):
    from app.services.facebook import jobs

    dispatched: list = []
    off = fb_settings("postgresql+psycopg://u:p@127.0.0.1:1/x", sync_scheduler_enabled=False)
    assert jobs.schedule_due(live_ws, off, lambda *a: dispatched.append(a)) == 0
    assert dispatched == []


def test_auth_me_reports_the_mode(client, read_only):
    me = client.get(api("/auth/me")).json()
    assert me["integrationMode"] == "read_only"
    demo_policy._mode = "live"
    assert client.get(api("/auth/me")).json()["integrationMode"] == "live"


def test_eligibility_and_publishing_status_disable_the_controls_and_say_why(live_ws, read_only):
    from app.api.routes import publishing as publishing_routes
    from app.services.ads import eligibility

    result = eligibility.evaluate(live_ws, make_settings("postgresql+psycopg://u:p@127.0.0.1:1/x"), None, workspace_id=DEV_WORKSPACE, action="activate")
    assert result.eligible is False
    blocked = [c for c in result.checks if c.key == "integration_mode"]
    assert blocked and blocked[0].status == eligibility.BLOCKED and "read-only integration mode" in blocked[0].message
    demo_policy._mode = "live"
    live = eligibility.evaluate(live_ws, make_settings("postgresql+psycopg://u:p@127.0.0.1:1/x"), None, workspace_id=DEV_WORKSPACE, action="activate")
    assert not any(c.key == "integration_mode" for c in live.checks)
    # Instagram publishing status: every account shows why it cannot publish (the server refuses anyway).
    src = __import__("inspect").getsource(publishing_routes)
    assert "if integration_read_only():" in src and "reason = READ_ONLY_MESSAGE" in src


# ================================================================================ static audit of every outgoing HTTP write
# The one function per Meta client that sends requests, each refusing every non-GET (except the OAuth code exchange) at the
# provider boundary, which refuses in read-only mode first.
GUARDED_TRANSPORTS = {
    ("app/services/facebook/provider.py", "_request"): "_guard_write(",
    ("app/services/instagram/provider.py", "_request"): "_guard_write(",
    ("app/services/ads/studio/meta.py", "_request"): "assert_provider_write(",
    ("app/services/credentials/revocation.py", "revoke"): "integration_read_only()",
}
# Non-GET calls that never reach Meta: Google OAuth / Sheets, Kiosk KAI, the AI providers and Eko's internal signup panel.
NOT_META = {"app/services/google_auth.py", "app/agents/tools_reporting.py", "app/agents/kiosk_kai.py", "app/ai/providers.py",
            "app/services/ads/signups.py"}
HTTP_RECEIVERS = ("self._http", "self._images", "http", "client")
META_HOSTS = ("facebook.com", "instagram.com", "fbcdn", "GRAPH_HOST", "GRAPH_BASE")


def test_every_outgoing_non_get_request_to_meta_goes_through_a_guarded_transport():
    import ast
    import pathlib

    backend = pathlib.Path(__file__).resolve().parents[1]
    found, offenders = set(), []
    for path in sorted((backend / "app").rglob("*.py")):
        rel = path.relative_to(backend).as_posix()
        source = path.read_text(encoding="utf-8")
        if "httpx" not in source:
            continue
        tree = ast.parse(source)
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            body = ast.get_source_segment(source, fn) or ""
            for call in [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]:
                receiver, verb = ast.unparse(call.func.value), call.func.attr
                if receiver not in HTTP_RECEIVERS or verb not in ("request", "post", "put", "patch", "delete", "send", "stream"):
                    continue
                if (rel, fn.name) in GUARDED_TRANSPORTS:
                    assert GUARDED_TRANSPORTS[(rel, fn.name)] in body, (rel, fn.name)
                    found.add((rel, fn.name))
                elif rel in NOT_META:
                    assert not any(h in source for h in META_HOSTS), f"{rel} now mentions a Meta host"
                else:
                    offenders.append(f"{rel}:{call.lineno} {fn.name} → {receiver}.{verb}")
    assert offenders == []
    assert found == set(GUARDED_TRANSPORTS)  # each guarded transport still exists (a rename must update this audit)
    # The Graph read client sends GETs only.
    reader = (backend / "app/services/ads/meta/client.py").read_text(encoding="utf-8")
    assert ".post(" not in reader and ".request(" not in reader


def test_an_approved_agent_action_executed_by_the_worker_fails_with_the_reason(live_ws, read_only, db_url):
    from app.agents.ads_watchdog import AdsWatchdog
    from app.models import AgentAction

    action = AgentAction(id="aga_ro_pause", workspace_id=DEV_WORKSPACE, agent_key=AdsWatchdog.key, kind="pause_ad",
                         payload={"adId": "120000000000001", "reason": "synthetic"}, rationale="t", evidence=[], risk="medium",
                         status="approved", requires_approval=True, autonomy_level=1, target_type="meta_ad", target_id="120000000000001")
    live_ws.add(action)
    live_ws.flush()
    done = runner.execute_action(live_ws, make_settings(db_url), action.id)
    assert done.status == "failed" and done.result["reason"] == READ_ONLY and done.result["simulated"] is False
    assert "read-only integration mode" in done.result["error"]


# ================================================================================ connect, disconnect, existing subscriptions
from .test_facebook import connect as fb_connect, fb_app, fb_client_as, graph  # noqa: E402,F401 — imported fixtures


def test_facebook_connect_works_and_disconnect_stays_local_without_unsubscribing_or_revoking(fb_client_as, graph, connection):
    _make_live(connection)
    sent: list[str] = []
    client = fb_client_as(meta_grant_revocation_enabled=True)
    client.app.state.revocation_transport = httpx.MockTransport(lambda r: sent.append(r.method) or httpx.Response(200, json=True))
    demo_policy._mode = "read_only"  # (the app above was configured live)
    try:
        first, second = fb_connect(client)  # OAuth (code exchange) and reads work; connecting never subscribes
        assert [r for r in graph.calls if r.method != "GET"] == []
        # A subscription that already exists at Meta (recorded as subscribed) is left exactly as it is.
        connection.execute(text("UPDATE facebook_pages SET webhook_status = 'subscribed' WHERE id = :p"), {"p": second})
        preview = client.get(api("/revocations/preview/facebook_page/" + second)).json()
        generation = preview["revocation"]["generation"]
        refused = client.delete(api(f"/facebook/pages/{second}?revoke=true&generation={generation}"))
        assert _refused(refused), refused.text  # provider-side revocation was asked for: refused, nothing changed
        assert client.delete(api(f"/facebook/pages/{second}")).status_code == 200  # local disconnect works
        assert sent == [] and [r for r in graph.calls if r.method != "GET"] == []
    finally:
        demo_policy._mode = "live"


def test_connecting_never_subscribes_webhooks_and_disconnecting_only_unsubscribes_when_writes_are_allowed():
    """Static companion to the runtime tests: the only calls that (un)subscribe webhooks are the explicit routes and the
    best-effort unsubscribe on disconnect, which is gated by ``provider_writes_allowed`` (False in read-only mode)."""
    import pathlib
    import re

    backend = pathlib.Path(__file__).resolve().parents[1]
    sites = []
    for path in sorted((backend / "app").rglob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\.(un)?subscribe_(page|webhooks)\(", line):
                sites.append(f"{path.relative_to(backend).as_posix()}:{n}")
    files = {s.split(":")[0] for s in sites}
    assert files == {"app/api/routes/facebook.py", "app/api/routes/integrations.py"}, sites
    fb = (backend / "app/api/routes/facebook.py").read_text(encoding="utf-8")
    quiet = fb[fb.index("def _unsubscribe_quietly"):fb.index("def _unsubscribe_quietly") + 600]
    assert "provider_writes_allowed(" in quiet
    ig = (backend / "app/api/routes/integrations.py").read_text(encoding="utf-8")
    assert "provider_writes_allowed(db, ctx.workspace_id)" in ig[ig.index("def disconnect"):]
    for module in ("app/services/facebook/connections.py", "app/services/instagram/oauth.py", "app/services/instagram/connections.py"):
        p = backend / module
        if p.exists():
            body = p.read_text(encoding="utf-8")
            assert not re.search(r"subscribe_(page|webhooks)\(|subscribed_apps", body), module


def test_instagram_connect_in_read_only_mode_completes_without_subscribing(owner, meta, connection):
    from .test_instagram import callback
    from .test_instagram_unified import start_unified

    _make_live(connection)
    demo_policy._mode = "read_only"
    try:
        result = callback(owner, code="good-code", state=start_unified(owner))
        assert result["instagram"] == "connected", result  # the OAuth code exchange (a POST) is allowed
        with Session(bind=connection) as s:
            status = s.execute(text("SELECT webhook_status FROM instagram_connections WHERE id = :a"), {"a": result["account"]}).scalar()
        assert status is None  # never subscribed by NADIA
    finally:
        demo_policy._mode = "live"


# ================================================================================ queued work across a mode switch
from app.agents import registry as agent_registry  # noqa: E402
from app.agents import tools as agent_tools  # noqa: E402
from app.agents.base import Agent, ProposedAction  # noqa: E402
from app.agents.tools import Tool  # noqa: E402

META_CALLS: list[dict] = []
META_TOOL = Tool(name="test_meta_change", risk="low", permission="write", requires_approval=False, description="test",
                 run=lambda ctx, p: META_CALLS.append(p) or {"changed": True}, dry_run=lambda c, p: {}, provider_mutation=True)


class MetaAgent(Agent):
    key = "test_meta_agent"
    title = "Meta-changing test agent"
    description = "Test only."
    tools = ("test_meta_change",)
    implemented = True
    default_schedule = "every 15m"
    default_limits = {"dedupe_hours": 0}
    proposals: list[ProposedAction] = []

    def plan(self, ctx, snapshot):
        return list(self.proposals)


@pytest.fixture
def meta_agent():
    agent_tools.register(META_TOOL)
    agent = agent_registry.register_agent(MetaAgent())
    META_CALLS.clear()
    yield agent
    agent_registry.AGENTS.pop(agent.key, None)
    agent_tools.unregister(META_TOOL.name)


def test_agent_actions_need_a_fresh_approval_after_read_only_mode(live_ws, meta_agent, client, connection, db_url):
    from sqlalchemy import select

    from app.models import AgentAction

    demo_policy._mode = "read_only"
    try:
        settings = make_settings(db_url)
        row = runner.ensure_agents(live_ws, DEV_WORKSPACE)[MetaAgent.key]
        row.enabled, row.autonomy_level = True, 3  # the agent may act on its own: in read-only mode it still may not
        live_ws.flush()
        MetaAgent.proposals = [ProposedAction(kind="test_meta_change", payload={"title": "x"}, rationale="t", evidence=[],
                                              confidence=0.9, risk="low", fingerprint="ro-1")]
        run = runner.run_agent(live_ws, settings, DEV_WORKSPACE, MetaAgent.key)
        action = live_ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id)).one()
        assert action.status == "proposed" and action.requires_approval is True and META_CALLS == []
        live_ws.commit()
        # A person's approval in read-only mode is refused and NOT stored: nothing waits to run after a switch.
        res = client.post(api(f"/agents/actions/{action.id}/approve"))
        assert _refused(res), res.text
        assert client.post(api(f"/agents/actions/{action.id}/modify"), json={"payload": {"title": "y"}}).status_code in (409, 422)
        live_ws.refresh(action)
        assert action.status == "proposed" and action.decided_by is None
        # The server switches to live: nothing runs by itself, not even through the worker entry point.
        demo_policy._mode = "live"
        assert runner.execute_action(live_ws, settings, action.id).status == "proposed"
        assert META_CALLS == []
        # Only a fresh approval runs it.
        res = client.post(api(f"/agents/actions/{action.id}/approve"))
        assert res.status_code == 200, res.text
        assert len(META_CALLS) == 1
    finally:
        demo_policy._mode = "live"


def test_a_failed_publication_or_aborted_ads_change_is_never_picked_up_again():
    import inspect

    from app.services.ads import controls
    from app.services.instagram import publishing

    src = inspect.getsource(publishing.execute_publication)
    assert 'status.in_(("queued", "publishing"))' in src  # the worker only claims pending posts; failed is terminal
    assert "failed" not in publishing.PENDING
    assert '_abort(db, op, "not_sent", exc.message)' in inspect.getsource(controls)  # refused ads changes end not_sent


# ================================================================================ who can change the mode
def test_the_mode_cannot_be_changed_by_a_request_and_test_controls_never_ship(client, db_url):
    import pathlib

    from app.main import create_app

    backend = pathlib.Path(__file__).resolve().parents[1]
    app = create_app(make_settings(db_url, nadia_integration_mode="read_only"))
    paths = [getattr(r, "path", "") for r in app.routes]
    assert not any("__control" in p or "integration-mode" in p or "integration_mode" in p for p in paths)
    for method in ("post", "put", "patch"):
        assert getattr(client, method)(api("/__control/integration-mode"), json={"mode": "live"}).status_code in (404, 405)
        assert getattr(client, method)("/__control/integration-mode", json={"mode": "live"}).status_code in (404, 405)
    # Only process start-up sets the mode (API app factory and Celery worker); nothing in the app assigns it otherwise.
    callers = sorted(p.relative_to(backend).as_posix() for p in (backend / "app").rglob("*.py")
                     if "configure_integration_mode(" in p.read_text(encoding="utf-8"))
    assert callers == ["app/main.py", "app/services/demo_policy.py", "app/worker/celery_app.py"]
    assigners = [p.relative_to(backend).as_posix() for p in (backend / "app").rglob("*.py")
                 if "_mode = " in p.read_text(encoding="utf-8") and "demo_policy" in p.read_text(encoding="utf-8")
                 and p.name != "demo_policy.py" and "demo_policy._mode" in p.read_text(encoding="utf-8")]
    assert assigners == []
    # The switch used by the browser tests lives in backend/e2e, which the production image never contains or imports.
    root = backend.parent
    assert "backend/e2e/" in (root / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "COPY --chown=app:app backend/e2e" not in (root / "Dockerfile").read_text(encoding="utf-8")
    assert not any("from e2e" in p.read_text(encoding="utf-8") or "import e2e" in p.read_text(encoding="utf-8")
                   for p in (backend / "app").rglob("*.py"))


@pytest.fixture
def env_only_settings(monkeypatch, db_url):
    """Settings built only from the environment (as on the server), with a fresh ``get_settings`` cache before and after."""
    from app.core.config import get_settings

    for name in ("NADIA_INTEGRATION_MODE",):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()
    demo_policy._mode = "live"


def _start_worker_module() -> None:
    """Run the real Celery worker module afresh in this process (no child process: the network guard must keep covering it)."""
    import runpy

    runpy.run_module("app.worker.celery_app", run_name="nadia_worker_start_check")


@pytest.mark.parametrize(("value", "expected"), [(None, "read_only"), ("read_only", "read_only"), ("live", "live")])
def test_api_and_worker_start_in_the_same_mode_from_the_environment(value, expected, env_only_settings):
    from app.core.config import get_settings
    from app.main import create_app

    if value is not None:
        env_only_settings.setenv("NADIA_INTEGRATION_MODE", value)
    demo_policy._mode = None
    _start_worker_module()
    worker = demo_policy._mode
    demo_policy._mode = None
    create_app(get_settings())
    assert worker == demo_policy._mode == expected
    assert demo_policy.integration_read_only() is (expected == "read_only")


def test_an_invalid_mode_in_the_environment_stops_start_up_instead_of_running_live(env_only_settings):
    from pydantic import ValidationError

    env_only_settings.setenv("NADIA_INTEGRATION_MODE", "LIVE!")
    demo_policy._mode = None
    with pytest.raises(ValidationError, match="nadia_integration_mode"):
        _start_worker_module()
    assert demo_policy._mode is None and demo_policy.integration_read_only() is True  # nothing configured: read-only
