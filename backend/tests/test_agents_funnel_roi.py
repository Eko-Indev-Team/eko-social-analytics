"""``funnel_roi`` (Team A): CSV outcomes matched on phone / lead id (phones never stored), cost per application / CSP by
campaign, platform and district, goal progress, the weekly report, the Kiosk KAI client against a **fake** MCP server
(never the real one), the upload / summary API with RBAC, and isolation."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agents import funnel_roi, runner
from app.agents.funnel_roi import FunnelRoi, compute, import_outcomes, lead_index, normalise_phone, parse_csv
from app.agents.kiosk_kai import KaiError, KaiNotConfigured, KioskKaiClient
from app.core.tenancy import bind_workspace
from app.models import AdsLead, AdsMetaAd, AgentAction, Lead, WorkspaceDocument
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api, make_settings

CSV = """phone,lead_id,application_date,onboarded_date,csp_id,district
+91 98765 43210,,2026-11-20,2026-11-28,1A000001,patna
,ml_fr_2,21-11-2026,,,Gaya
9000000009,,2026-11-22,,,Nalanda
,,2026-11-22,,,Gaya
12345,,2026-11-22,,,Gaya
"""


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    db_session.execute(delete(Lead))
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url)


def _data(ws):
    ws.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="ad_fr_1", campaign_id="c1", campaign_name="Bihar Kiosk Nov", status="ACTIVE",
                     channel="lead_form", metrics={"spend": 6000},
                     breakdowns={"platform": [{"publisher_platform": "facebook", "spend": 4000}, {"publisher_platform": "instagram", "spend": 2000}]},
                     last_seen_at=utcnow()))
    ws.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="ad_fr_2", campaign_id="c2", campaign_name="UP Kiosk Nov", status="ACTIVE",
                     channel="lead_form", metrics={"spend": 4000}, last_seen_at=utcnow()))
    ws.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id="ml_fr_1", ad_id="ad_fr_1", phone="+919876543210", platform="facebook", answers={}))
    ws.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id="ml_fr_2", ad_id="ad_fr_2", phone="8888888888", platform="instagram", answers={}))
    ws.flush()


def _configure(ws, autonomy=1, settings=None):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)[FunnelRoi.key]
    row.enabled, row.autonomy_level = True, autonomy
    row.settings = {**(row.settings or {}), **(settings or {})}
    ws.flush()
    return row


# --------------------------------------------------------------------------------------------- CSV + compute
def test_phone_normalisation_and_csv_parsing(settings):
    assert normalise_phone("+91 98765-43210") == "9876543210" and normalise_phone("12345") is None and normalise_phone("5876543210") is None
    rows, rejected = parse_csv(CSV, settings)
    assert len(rows) == 3 and [r["line"] for r in rejected] == [5, 6]
    assert all("98765" not in json.dumps(r) for r in rows)  # phones are hashed, never kept
    assert rows[0]["district"] == "Patna" and rows[1]["applicationDate"] == "2026-11-21"
    with pytest.raises(ValueError):
        parse_csv("name,district\nx,y\n", settings)


def test_import_matches_on_phone_and_lead_id_and_stores_no_phone(ws, settings):
    _data(ws)
    result = import_outcomes(ws, settings, DEV_WORKSPACE, CSV)
    assert (result["rows"], result["matched"], result["unmatched"], result["rejected"]) == (3, 2, 1, 2)
    assert result["unmatchedLines"] == [4]
    doc = ws.scalar(select(WorkspaceDocument).where(WorkspaceDocument.key == funnel_roi.STORE_KEY))
    assert "9876543210" not in json.dumps(doc.document) and len(doc.document["rows"]) == 3
    again = import_outcomes(ws, settings, DEV_WORKSPACE, CSV, mode="append")
    assert again["stored"] == 3  # the same rows are not stored twice


def test_costs_by_campaign_platform_district_and_goal(ws, settings):
    _data(ws)
    import_outcomes(ws, settings, DEV_WORKSPACE, CSV)
    store = funnel_roi.load_store(ws)
    out = compute(lead_index(ws, settings), store["rows"], {**funnel_roi.DEFAULT_SETTINGS})
    t = out["totals"]
    assert (t["spend"], t["applications"], t["onboarded"], t["matchedRows"], t["unmatchedRows"]) == (10000.0, 2, 1, 2, 1)
    assert t["costPerApplication"] == 5000.0 and t["costPerOnboarded"] == 10000.0
    camp = {c["name"]: c for c in out["byCampaign"]}
    assert camp["Bihar Kiosk Nov"]["onboarded"] == 1 and camp["Bihar Kiosk Nov"]["costPerOnboarded"] == 6000.0
    assert camp["UP Kiosk Nov"]["applications"] == 1 and camp["UP Kiosk Nov"]["costPerApplication"] == 4000.0
    plat = {p["name"]: p for p in out["byPlatform"]}
    assert plat["facebook"]["spend"] == 4000.0 and plat["facebook"]["onboarded"] == 1 and plat["instagram"]["applications"] == 1
    dist = {d["name"]: d for d in out["byDistrict"]}
    assert dist["Gaya"]["applications"] == 1 and dist["Nalanda"]["applications"] == 1 and dist["Patna"]["spend"] is None  # no spend by district
    assert out["goal"]["amount"] == 10_000_000 and out["goal"]["progressPct"] == 0.1
    value = compute(lead_index(ws, settings), store["rows"], {**funnel_roi.DEFAULT_SETTINGS, "goalBasis": "csp_value", "valuePerCsp": None})
    assert value["goal"]["achieved"] is None  # not computable without a value per CSP


def test_no_data_no_report(ws, settings):
    ws.execute(delete(AdsLead))
    _configure(ws)
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, FunnelRoi.key)
    assert run.status == "succeeded" and run.counts["proposed"] == 0
    assert run.context_snapshot["kai"]["status"] == "not_configured"
    assert any("No outcome CSV" in n for n in run.context_snapshot["notes"])


def test_off_track_alert_once_per_week(ws, settings):
    """Since 2026-12-25 Funnel ROI sends no weekly report (the Reporter does); it alerts only when the goal is off track."""
    _data(ws)
    import_outcomes(ws, settings, DEV_WORKSPACE, CSV)
    _configure(ws)
    now = datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc)  # 74% of 1 Oct – 31 Dec has passed; progress is 0.1%
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, FunnelRoi.key, now=now)
    action = ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id)).one()
    assert action.kind == "notify" and action.fingerprint == "funnel_off_track:2026-W50" and action.status == "proposed"
    assert action.payload["body"].startswith("Off track:") and "Applications: 2" in action.payload["body"]
    assert "Kiosk KAI: not_configured" in action.payload["body"]
    labels = {e["label"]: e["value"] for e in action.evidence}
    assert labels["Onboarded CSPs"] == 1 and labels["Cost per onboarded CSP"] == 10000.0
    again = runner.run_agent(ws, settings, DEV_WORKSPACE, FunnelRoi.key, now=now + timedelta(days=1))
    assert again.counts["deduplicated"] == 1


def test_on_track_sends_nothing(ws, settings):
    _data(ws)
    import_outcomes(ws, settings, DEV_WORKSPACE, CSV)
    _configure(ws, settings={"goalAmount": 10_000})  # spend 10,000 of 10,000 → 100 %
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, FunnelRoi.key, now=datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc))
    assert run.status == "succeeded" and run.counts["proposed"] == 0


def test_golden_cases_pass():
    agent = FunnelRoi()
    for case in agent.golden_cases():
        fps = [a.fingerprint for a in agent.plan(None, case["input"])]
        if "maxActions" in case["expected"]:
            assert len(fps) <= case["expected"]["maxActions"], case["name"]
        for fp in case["expected"].get("fingerprints", []):
            assert fp in fps, case["name"]


# --------------------------------------------------------------------------------------------- fake Kiosk KAI
def _fake_kai(calls: list, *, fail: str | None = None, sse: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "kai.test"  # never the real server
        assert request.headers["authorization"] == "Bearer test-token"
        msg = json.loads(request.content)
        calls.append((msg.get("method"), request.headers.get("mcp-session-id"), (msg.get("params") or {}).get("name")))
        if fail == "401":
            return httpx.Response(401)
        if msg["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {}}},
                                  headers={"Mcp-Session-Id": "sess-1"})
        if msg["method"] == "notifications/initialized":
            return httpx.Response(202)
        if msg["method"] == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [{"name": "ekokiosk.lead_funnel"}]}})
        if msg["params"]["name"] != "ekokiosk.lead_funnel":  # like the real server, which knows only the dotted name
            text = f"Unknown tool: {msg['params']['name']}"
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": text}], "isError": True}})
        by = msg["params"]["arguments"]["by"]
        groups = {"source": [{"value": "fb", "leads": 10, "submitted": 8}, {"value": "AutoGMap", "leads": 5, "submitted": 4}],
                  "campaign": [{"value": "bihar kiosk nov", "leads": 6, "submitted": 5}, {"value": "(none)", "leads": 9, "submitted": 7}],
                  "district": [{"value": "Patna", "leads": 3, "submitted": 2}]}[by]
        data = {"data": {"total": {"leads": 15, "submitted": 12, "qualified": 2}, "groups": groups}, "as_of": "2026-12-02T10:00:00+05:30",
                "caveats": ["utm_campaign is a placeholder for AutoGMap leads"]}
        body = {"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": json.dumps(data)}], "isError": False}}
        if sse:
            return httpx.Response(200, text=f"event: message\ndata: {json.dumps(body)}\n\n", headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=body)
    return httpx.MockTransport(handler)


def _kai_settings(db_url):
    return make_settings(db_url, kiosk_kai_url="https://kai.test/mcp", kiosk_kai_token="test-token")


def test_kai_client_protocol_session_and_sse(db_url):
    calls: list = []
    with KioskKaiClient(_kai_settings(db_url), transport=_fake_kai(calls, sse=True)) as kai:
        assert kai.list_tools() == [{"name": "ekokiosk.lead_funnel"}]
        result = kai.call_tool("ekokiosk.lead_funnel", {"by": "source"})
    assert result["data"]["total"]["submitted"] == 12
    assert [c[0] for c in calls] == ["initialize", "notifications/initialized", "tools/list", "tools/call"]
    assert calls[0][1] is None and all(c[1] == "sess-1" for c in calls[1:])  # session header sent back


def test_kai_not_configured_and_errors(db_url):
    with pytest.raises(KaiNotConfigured):
        KioskKaiClient(make_settings(db_url))
    with KioskKaiClient(_kai_settings(db_url), transport=_fake_kai([], fail="401")) as kai:
        with pytest.raises(KaiError, match="refused"):
            kai.call_tool("ekokiosk.lead_funnel")


def test_run_with_fake_kai_joins_only_matching_campaigns(ws, db_url, monkeypatch):
    _data(ws)
    _configure(ws)
    calls: list = []
    monkeypatch.setattr(funnel_roi, "KAI_TRANSPORT", _fake_kai(calls))
    run = runner.run_agent(ws, _kai_settings(db_url), DEV_WORKSPACE, FunnelRoi.key)
    kai = run.context_snapshot["kai"]
    assert kai["status"] == "ok" and kai["metaSubmitted"] == 8 and kai["total"]["submitted"] == 12
    assert {c[2] for c in calls if c[0] == "tools/call"} == {"ekokiosk.lead_funnel"}
    joined = {c["utmCampaign"]: c for c in kai["byCampaign"]}
    assert joined["bihar kiosk nov"]["nadiaCampaign"] == "Bihar Kiosk Nov" and joined["bihar kiosk nov"]["costPerSubmitted"] == 1200.0
    assert joined["(none)"]["joined"] is False and joined["(none)"]["costPerSubmitted"] is None  # never invented
    assert any("cannot be joined" in c for c in kai["caveats"])
    action = ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id)).one()
    assert "Kiosk KAI" in action.payload["body"] and "1 Kai campaign(s) joined" in action.payload["body"]


def test_kai_unknown_tool_name_is_reported(db_url, monkeypatch):
    # 2026-12-25: the live server answered "Unknown tool" to ekokiosk_lead_funnel, the name MCP clients display.
    monkeypatch.setattr(funnel_roi, "KAI_FUNNEL_TOOL", "ekokiosk_lead_funnel")
    result = funnel_roi.kai_section(_kai_settings(db_url), {}, [], {}, transport=_fake_kai([]))
    assert result["status"] == "error" and "Unknown tool: ekokiosk_lead_funnel" in result["detail"]


# -------------------------------------------------------------------------------------------------- API
def test_upload_and_summary_api_with_rbac(ws, client_as, viewer_client):
    _data(ws)
    admin, editor = client_as("usr-rahul"), client_as("usr-ananya")
    assert editor.post(api("/agents/funnel_roi/outcomes/upload"), json={"csv": CSV}).status_code == 403
    assert viewer_client.post(api("/agents/funnel_roi/outcomes/upload"), json={"csv": CSV}).status_code == 403
    bad = admin.post(api("/agents/funnel_roi/outcomes/upload"), json={"csv": "name\nx\n"})
    assert bad.status_code == 422
    res = admin.post(api("/agents/funnel_roi/outcomes/upload"), json={"csv": CSV, "mode": "replace"})
    assert res.status_code == 200, res.text
    assert res.json()["matched"] == 2 and res.json()["unmatched"] == 1
    summary = viewer_client.get(api("/agents/funnel_roi/summary"))
    assert summary.status_code == 200
    body = summary.json()
    assert body["totals"]["onboarded"] == 1 and body["kai"]["status"] == "not_configured" and body["upload"]["rows"] == 3
    # The goal moved to the Goal Keeper on 2026-12-25: Funnel ROI refuses it and keeps only its off-track margin.
    moved = admin.patch(api("/agents/funnel_roi"), json={"enabled": True, "settings": {"goalAmount": 5000000}})
    assert moved.status_code == 422 and "Goal Keeper" in moved.text
    enable = admin.patch(api("/agents/funnel_roi"), json={"enabled": True, "settings": {"offTrackMarginPct": 15}})
    assert enable.status_code == 200 and enable.json()["settings"]["offTrackMarginPct"] == 15
    assert "goalAmount" not in enable.json()["settings"]
    assert body["goal"]["source"] == "default" and body["goal"]["amount"] == 10_000_000


def test_other_workspace_cannot_see_outcomes(ws, settings, connection):
    _data(ws)
    import_outcomes(ws, settings, DEV_WORKSPACE, CSV)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, "ws-funnel-other")
        assert funnel_roi.load_store(s) == {"rows": []}
