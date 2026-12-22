"""Demo-workspace provider policy (Unit 4, ``app.services.demo_policy``) against PostgreSQL with a *mocked* Meta.

The seeded dev workspace (``ws-eko-india``) is a demonstration workspace here. With genuine (synthetic) connections
stored in it, nothing starts real Meta work: the per-Page and per-account sync routes, sync-all, the post-connect sync,
webhook refreshes, the Facebook / Instagram / Ads schedulers, and the scheduled credential revalidation all refuse or
skip it, and every worker re-checks the policy itself. Stored credentials and connection rows stay exactly as they were,
sample data stays available, and a live workspace is unaffected. (Demo workspaces never send e-mail:
tests/test_notifications_core.py::test_demo_workspaces_never_queue_or_send_email.)
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, undefer

from app.core.tenancy import bind_workspace
from app.models import AdsSyncRun, FacebookBusinessConnection, FacebookPage, FacebookSyncJob, InstagramConnection, InstagramSyncRun
from app.services.common import utcnow
from app.services.credentials import health
from app.services.demo_policy import DemoWorkspaceRefused, ensure_live, is_demo_workspace
from app.services.facebook import jobs as fb_jobs, sync as fb_sync
from app.services.instagram.crypto import TokenCipher

from .conftest import DEV_WORKSPACE, api, make_workspace_live
from .test_credential_lifecycle import ALL_PAGE_SCOPES, BUSINESS_TOKEN, MetaGraph, factories, run_job
from .test_facebook import (  # noqa: F401 — fixtures
    PAGE_ID, PAGE_TOKEN, connect, fb_app, fb_client_as, owner, page_by_meta_id,
)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture
def graph() -> MetaGraph:
    return MetaGraph()


def meta_calls(graph: MetaGraph) -> int:
    return len(graph.calls)


def stored(connection, page_id: str) -> tuple:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        p = s.get(FacebookPage, page_id, options=[undefer(FacebookPage.token_ciphertext)])
        return p.status, p.token_ciphertext, p.credential_generation


@pytest.fixture
def demo_pages(owner, graph, connection):
    """Two genuine (synthetic) Pages connected in the demo workspace: the OAuth connect itself still stores them."""
    assert owner.get(api("/auth/me")).json()["workspace"]["isDemo"] is True
    calls = meta_calls(graph)
    ids = connect(owner)
    assert len(ids) == 2
    connect_calls = meta_calls(graph) - calls
    return ids, connect_calls


@pytest.fixture
def demo_instagram(owner, connection):
    settings = owner.app.state.settings
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(InstagramConnection(id="igc_0de0000000000001", workspace_id=DEV_WORKSPACE, ig_user_id="17841400000000009", username="demo_real",
                                  status="connected", granted_scopes=["instagram_business_basic"], connected_at=utcnow(),
                                  auth_mode="instagram_login"))
        s.flush()
        from app.models import InstagramToken

        ct, kv = TokenCipher.from_settings(settings).encrypt("IG-DEMO-TEST-TOKEN")
        s.add(InstagramToken(connection_id="igc_0de0000000000001", workspace_id=DEV_WORKSPACE, ciphertext=ct, key_version=kv, issued_at=utcnow(),
                             expires_at=utcnow() + timedelta(days=50)))
        s.commit()
    return "igc_0de0000000000001"


@pytest.fixture
def demo_business(owner, connection):
    settings = owner.app.state.settings
    from app.services.facebook import business

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        ct, kv = TokenCipher.from_settings(settings).encrypt(BUSINESS_TOKEN)
        s.add(FacebookBusinessConnection(workspace_id=DEV_WORKSPACE, business_id="80012", token_ciphertext=ct, token_key_version=kv,
                                         token_type="system_user", status="connected",
                                         scopes=sorted(set(business.REQUIRED_SCOPES) | {business.ADS_SCOPE}), granular_scopes={},
                                         pages=[], ad_accounts=[{"id": "42", "tasks": ["ADVERTISE"]}], forms=[], page_id=PAGE_ID, ad_account_id="42"))
        s.commit()
    return DEV_WORKSPACE


# ------------------------------------------------------------------------------------------ policy core
def test_the_policy_fails_closed(connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert is_demo_workspace(s, DEV_WORKSPACE) is True
        assert is_demo_workspace(s, "ws-does-not-exist") is True and is_demo_workspace(s, None) is True
        with pytest.raises(DemoWorkspaceRefused) as refused:
            ensure_live(s, DEV_WORKSPACE)
        assert refused.value.code == "demo_workspace" and refused.value.status_code == 409


# ---------------------------------------------------------------------------------- every producer refuses
def test_post_connect_sync_is_not_queued_but_the_connection_is_stored(demo_pages, owner, graph, connection):
    ids, _ = demo_pages
    assert connection.execute(text("SELECT count(*) FROM facebook_sync_jobs")).scalar() == 0
    assert owner.app.state.dispatched == []
    for page_id in ids:
        status, token, _gen = stored(connection, page_id)
        assert status in ("connected", "action_required") and token is not None  # stored credential preserved


def test_manual_page_sync_and_sync_all_refuse_without_calling_meta(demo_pages, owner, graph, connection):
    ids, _ = demo_pages
    before = meta_calls(graph)
    refused = owner.post(api(f"/facebook/pages/{ids[0]}/sync"))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "demo_workspace"
    body = owner.post(api("/connections/sync-all")).json()
    assert body["queuedCount"] == 0 and {i["reason"] for i in body["skipped"] if i["platform"] == "facebook"} == {"demo_workspace"}
    assert connection.execute(text("SELECT count(*) FROM facebook_sync_jobs")).scalar() == 0
    assert meta_calls(graph) == before and owner.app.state.dispatched == []


def test_instagram_sync_route_and_sync_all_refuse(demo_instagram, owner, graph, connection):
    refused = owner.post(api(f"/integrations/instagram/accounts/{demo_instagram}/sync"))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "demo_workspace"
    body = owner.post(api("/connections/sync-all")).json()
    assert [i["reason"] for i in body["skipped"] if i["platform"] == "instagram"] == ["demo_workspace"]
    assert connection.execute(text("SELECT count(*) FROM instagram_sync_runs WHERE connection_id = :c"), {"c": demo_instagram}).scalar() == 0
    assert meta_calls(graph) == 0


def test_meta_ads_sync_route_refuses(demo_business, owner, connection):
    refused = owner.post(api("/ads/sync"))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "demo_workspace"
    assert connection.execute(text("SELECT count(*) FROM ads_sync_runs WHERE workspace_id = :w AND kind = 'meta'"),
                              {"w": DEV_WORKSPACE}).scalar() == 0


def test_webhook_refreshes_are_recorded_without_a_sync(demo_pages, demo_instagram, owner, connection):
    from app.services.webhooks import facebook_events, instagram_events
    from app.services.webhooks.processing import Context

    ids, _ = demo_pages
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        page = s.get(FacebookPage, ids[0])
        event = type("Event", (), {"account_id": PAGE_ID})()
        ctx = Context(db=s, settings=owner.app.state.settings, event=event, dispatcher=lambda *_: None)
        assert facebook_events._request_page_sync(ctx, page) == "demo_workspace" and ctx.after_commit == []
        conn = s.get(InstagramConnection, demo_instagram)
        assert instagram_events._request_sync(ctx, conn) == "demo_workspace" and ctx.after_commit == []
    assert connection.execute(text("SELECT count(*) FROM facebook_sync_jobs")).scalar() == 0


def test_schedulers_and_credential_checks_skip_demo_workspaces(demo_pages, demo_instagram, demo_business, owner, graph, connection):
    from app.services.ads import sync as ads_sync
    from app.services.instagram import jobs as ig_jobs

    settings = owner.app.state.settings.model_copy(update={"meta_ads_access_token": None})
    sent: list[str] = []
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert fb_sync.schedule_due(s, settings, lambda j, c=0.0: sent.append(j)) == 0
        assert ig_jobs.schedule_due_syncs(s, settings, lambda j, c=0.0: sent.append(j)) == 0
        assert ads_sync.schedule_due(s, settings, lambda j, c=0.0: sent.append(j)) == 0
        assert health.due_targets(s, settings, now=utcnow()) == []
    assert sent == []
    before = meta_calls(graph)
    assert health.run_due_checks(owner.app.state.session_factory, settings, factories=factories(owner.app, graph)) == {}
    assert meta_calls(graph) == before and graph.debug_calls() == 0
    assert connection.execute(text("SELECT count(*) FROM credential_health")).scalar() == 0


# ------------------------------------------------------------------------------ workers enforce it themselves
def test_workers_cancel_demo_jobs_queued_by_any_other_path_without_calling_meta(demo_pages, demo_instagram, demo_business, owner,
                                                                             graph, connection):
    """Job rows that bypass the producers (inserted directly, or queued before the policy) are still never run."""
    from app.services.ads import sync as ads_sync
    from app.services.instagram import jobs as ig_jobs
    from app.services.instagram.provider import InstagramClient

    ids, _ = demo_pages
    settings = owner.app.state.settings
    connection.execute(text("INSERT INTO facebook_sync_jobs (id, workspace_id, page_id, credential_generation, trigger, status) "
                            "SELECT 'fbj_demo0001', workspace_id, id, credential_generation, 'manual', 'queued' FROM facebook_pages WHERE id = :p"),
                       {"p": ids[0]})
    connection.execute(text("INSERT INTO instagram_sync_runs (id, workspace_id, connection_id, trigger, status, queued_at, observation_at, "
                            "warnings, max_retries, api_version) VALUES ('igr_demo0001', :w, :c, 'manual', 'queued', now(), now(), '[]', 3, 'v26.0')"),
                       {"w": DEV_WORKSPACE, "c": demo_instagram})
    connection.execute(text("INSERT INTO ads_sync_runs (id, workspace_id, kind, trigger, status, queued_at, counts, credential_generation) "
                            "VALUES ('ads_demo0001', :w, 'meta', 'manual', 'queued', now(), '{}', 0)"), {"w": DEV_WORKSPACE})
    before = meta_calls(graph)

    assert run_job(owner.app, graph, "fbj_demo0001") == "cancelled"
    assert ig_jobs.execute_job(owner.app.state.session_factory, settings,
                               client_factory=lambda: InstagramClient(settings, transport=graph.transport, sleep=lambda _s: None),
                               cipher_factory=lambda: TokenCipher.from_settings(settings), dispatcher=None, job_id="igr_demo0001") == "cancelled"
    ads_sync.execute_run(owner.app.state.session_factory, settings, "ads_demo0001",
                         client_factory=lambda *a, **k: (_ for _ in ()).throw(AssertionError("Meta called")))
    target = health.Target("facebook_page", ids[0], DEV_WORKSPACE)
    assert health.check_target(owner.app.state.session_factory, settings, factories(owner.app, graph), target) == "demo_workspace"

    assert meta_calls(graph) == before  # not one provider call
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert s.get(FacebookSyncJob, "fbj_demo0001").error_category == "demo_workspace"
        assert s.get(InstagramSyncRun, "igr_demo0001").error_category == "demo_workspace"
        run = s.get(AdsSyncRun, "ads_demo0001")
        assert (run.status, run.error_code) == ("failed", "demo_workspace")
        assert s.scalar(select(FacebookBusinessConnection.status).where(FacebookBusinessConnection.workspace_id == DEV_WORKSPACE)) == "connected"
    assert stored(connection, ids[0])[1] is not None  # credentials preserved
    from app.models import Notification

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        assert s.scalars(select(Notification).where(Notification.event_type == "ads.sync_failed")).first() is None  # not an incident


def test_a_page_sync_called_directly_never_runs_for_a_demo_workspace_job(demo_pages, owner, graph, connection):
    """``fb_jobs.enqueue`` is the only way to create a job; it refuses even when called directly (agents, scripts)."""
    ids, _ = demo_pages
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        for trigger in ("manual", "sync_all", "scheduled", "agent", "connect", "webhook"):
            with pytest.raises(DemoWorkspaceRefused):
                fb_jobs.enqueue(s, owner.app.state.settings, s.get(FacebookPage, ids[0]), trigger=trigger, member_id=None)


# ------------------------------------------------------------------------- sample data, and live is unaffected
def test_sample_data_stays_available_in_the_demo_workspace(owner):
    campaigns = owner.get(api("/campaigns"))
    assert campaigns.status_code == 200 and len(campaigns.json()) > 0
    assert owner.get(api("/dashboard/summary")).status_code == 200


def test_the_same_workspace_syncs_once_it_is_live(demo_pages, owner, graph, connection):
    ids, _ = demo_pages
    make_workspace_live(connection)
    owner.app.state.dispatched.clear()
    queued = owner.post(api(f"/facebook/pages/{ids[0]}/sync"))
    assert queued.status_code == 202 and queued.json()["jobId"].startswith("fbj_")
    assert run_job(owner.app, graph, queued.json()["jobId"]) == "succeeded"
    status, token, _gen = stored(connection, ids[0])
    assert status == "connected" and token is not None
    assert PAGE_TOKEN and ALL_PAGE_SCOPES  # (fixtures shared with test_credential_lifecycle)
