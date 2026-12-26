"""``ops_watchdog``: real tables in, notify actions out — and nothing when there is no data."""

from __future__ import annotations

from datetime import timedelta

import pytest
from alembic import command
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.agents import runner
from app.agents.ops_watchdog import OpsWatchdog
from app.core.tenancy import bind_workspace
from app.models import AdsMetaAd, AdsSyncRun, AgentAction, FacebookPage, InstagramConnection, InstagramSyncRun, Notification
from app.services.common import IST, utcnow

from .conftest import DEV_WORKSPACE, alembic_config, make_settings

IG_SCOPES = ["instagram_business_basic", "instagram_business_manage_insights"]


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url)


def _run(ws, settings):
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "ops_watchdog")
    assert run.status == "succeeded", run.error
    actions = list(ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id)))
    return run, {a.fingerprint: a for a in actions}


def _ig(ws, cid="igc_watch1", **values):
    values.setdefault("granted_scopes", IG_SCOPES)
    conn = InstagramConnection(id=cid, workspace_id=DEV_WORKSPACE, ig_user_id=f"ig-{cid}", username="watched", status="connected",
                               connected_at=utcnow() - timedelta(days=30), **values)
    ws.add(conn)
    ws.flush()
    return conn


def test_no_data_means_no_alerts(ws, settings):
    run, actions = _run(ws, settings)
    assert actions == {}
    assert run.counts["proposed"] == 0
    notes = " ".join(run.context_snapshot["notes"])
    assert "No Instagram account" in notes and "No Meta ads data" in notes and "heartbeat checks skipped" in notes
    assert "totalSpend" not in run.context_snapshot["metaAds"]  # ad spend is the ads_watchdog's (2026-12-25)


def test_expired_token_alerts_once_and_writes_a_notification(ws, settings):
    _ig(ws, token_expires_at=utcnow() - timedelta(hours=2))
    run, actions = _run(ws, settings)
    action = actions["ig_token_expired:igc_watch1"]
    assert action.kind == "notify" and action.status == "done" and action.autonomy_level == 2  # L2 + low risk → auto
    assert action.payload["severity"] == "urgent" and action.payload["href"] == "/settings?tab=instagram"
    assert any(e["label"] == "Token expired" for e in action.evidence)
    notification = ws.get(Notification, action.result["notificationId"])
    assert notification is not None and "expired" in notification.title and notification.primary_action["href"] == "/settings?tab=instagram"
    assert action.result["emailSkipped"] == "disabled"  # NOTIFICATIONS_EMAIL_ENABLED is off
    _run2, again = _run(ws, settings)
    assert again == {} and _run2.counts["deduplicated"] == len(actions)  # incl. "agent off while Instagram is connected"


def test_token_expiring_within_seven_days(ws, settings):
    _ig(ws, token_expires_at=utcnow() + timedelta(days=3))
    _run_, actions = _run(ws, settings)
    action = actions["ig_token_expiring:igc_watch1"]
    assert action.payload["severity"] == "high" and "3 day" in action.payload["title"]


def test_token_far_away_is_fine(ws, settings):
    _ig(ws, token_expires_at=utcnow() + timedelta(days=40))
    _run_, actions = _run(ws, settings)
    assert not [fp for fp in actions if not fp.startswith("agent_idle:")]  # only "agent off while Instagram is connected"


def test_failed_syncs_and_missing_permissions(ws, settings):
    conn = _ig(ws, granted_scopes=["instagram_business_basic"])
    ws.add(InstagramSyncRun(id="igr_watch1", workspace_id=DEV_WORKSPACE, connection_id=conn.id, trigger="scheduled", status="failed",
                            warnings=[], api_version="v26.0", error_category="rate_limited", finished_at=utcnow()))
    ws.add(AdsSyncRun(id="adsr_watch1", workspace_id=DEV_WORKSPACE, kind="meta", trigger="scheduled", status="failed", counts={},
                      error_code="token_expired", finished_at=utcnow()))
    ws.add(FacebookPage(id="fbpg_watch1", workspace_id=DEV_WORKSPACE, page_id="123", name="Eko Test Page", status="expired",
                        granted_scopes=[], connected_at=utcnow()))
    ws.flush()
    _run_, actions = _run(ws, settings)
    assert {"ig_sync_failed:igc_watch1", "ads_sync_failed:meta", "fb_token_expired:fbpg_watch1",
            "ig_missing_scopes:igc_watch1:instagram_business_manage_insights"} <= set(actions)
    assert actions["ads_sync_failed:meta"].payload["href"] == "/ads"
    assert actions["fb_token_expired:fbpg_watch1"].payload["href"] == "/facebook"


def test_stuck_ads_sync(ws, settings):
    ws.add(AdsSyncRun(id="adsr_watch2", workspace_id=DEV_WORKSPACE, kind="meta", trigger="scheduled", status="running", counts={},
                      queued_at=utcnow() - timedelta(hours=3), started_at=utcnow() - timedelta(hours=3),
                      lease_expires_at=utcnow() - timedelta(hours=2)))
    ws.flush()
    _run_, actions = _run(ws, settings)
    assert "ads_sync_stuck:meta" in actions


def test_ads_are_not_watched_here_but_an_idle_ads_watchdog_is_flagged(ws, db_url):
    """Spend and zero-lead alerts belong to the ads_watchdog; the ops_watchdog only says when that agent is off."""
    from app.agents import ops_watchdog

    settings = make_settings(db_url, meta_ads_access_token="test-token")  # Meta ads connected
    ws.add(AdsSyncRun(id="adsr_watch3", workspace_id=DEV_WORKSPACE, kind="meta", trigger="scheduled", status="succeeded", counts={},
                      queued_at=utcnow() - timedelta(minutes=30), finished_at=utcnow() - timedelta(minutes=20)))
    old = (utcnow().astimezone(IST) - timedelta(days=5)).date().isoformat()
    ws.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="ad_watch_1", campaign_id="c1", status="ACTIVE", channel="lead_form", ad_name="Watched ad",
                     first_impression_date=old, metrics={"spend": 1200.5}, last_seen_at=utcnow()))
    ws.flush()
    run, actions = _run(ws, settings)
    assert not [fp for fp in actions if fp.startswith(("ads_zero_leads:", "ads_spend_spike:"))]
    idle = [a for fp, a in actions.items() if fp.startswith("agent_idle:ads_watchdog:")]
    assert len(idle) == 1 and "1 live ad(s)" in idle[0].payload["body"] and idle[0].payload["severity"] == "high"
    assert run.context_snapshot["metaAds"]["liveAds"] == 1
    assert ops_watchdog.OpsWatchdog.tools == ("notify",)


def test_stale_heartbeats_only_when_background_is_configured(ws, db_url):
    _run_, actions = _run(ws, make_settings(db_url, redis_url="redis://127.0.0.1:6379/0"))
    assert {"worker_heartbeat_stale", "beat_heartbeat_stale"} <= set(actions)


def test_golden_cases_pass():
    agent = OpsWatchdog()
    for case in agent.golden_cases():
        fps = [a.fingerprint for a in agent.plan(None, case["input"])]
        expected = case["expected"]
        if "maxActions" in expected:
            assert len(fps) <= expected["maxActions"], case["name"]
        for fp in expected.get("fingerprints", []):
            assert fp in fps, case["name"]


def test_migration_e5b8c1d4a2f6_down_and_up(engine, db_url):
    cfg = alembic_config(db_url)
    tables = {"agents", "agent_runs", "agent_actions", "agent_feedback", "agent_eval_cases", "agent_eval_runs"}
    command.downgrade(cfg, "d2a7f5c3e9b1")
    try:
        assert not tables & set(inspect(engine).get_table_names())
    finally:
        command.upgrade(cfg, "head")
    assert tables <= set(inspect(engine).get_table_names())
    index_names = {i["name"] for i in inspect(engine).get_indexes("agent_actions")}
    assert "ix_agent_actions_inbox" in index_names
