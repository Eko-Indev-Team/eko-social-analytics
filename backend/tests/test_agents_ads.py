"""Team C ads agents (docs/AGENTS_PLAN.md #3–#5): ``ads_watchdog``, ``campaign_planner``, ``creative_studio`` and their
tools (``pause_ad``, ``resume_ad``, ``change_budget``, ``create_campaign_draft``, ``add_draft_variant``).

Real rows in → actions out; no data → nothing; not configured → refused; Meta is the simulated Graph API of
``test_ads_studio_rules.FakeMeta`` (httpx.MockTransport), never real Meta."""

from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.agents import runner, tools_ads
from app.agents.ads_watchdog import AdsWatchdog, after_ads_sync
from app.agents.base import AgentContext
from app.agents.campaign_planner import CampaignPlanner
from app.agents.creative_studio import CreativeStudio, DEFAULT_TEMPLATES, template_problems
from app.agents.tools import ToolError, get_tool
from app.core.errors import ConflictError
from app.core.tenancy import bind_workspace
from app.models import (
    AdsCreative, AdsLead, AdsMetaAd, AdsOptimization, AdsReferenceDataset, AdsStudioDraft, AdsSyncRun, AgentAction, AgentRun, Campaign,
    Workspace,
)
from app.services.ads.studio import rules
from app.services.common import IST, utcnow

from .conftest import DEV_WORKSPACE, api, make_settings
from .test_ads_studio_rules import DATASETS, TOKEN, FakeMeta


# ------------------------------------------------------------------------------------------------ fixtures
class AdsMeta(FakeMeta):
    """FakeMeta plus the three calls the ads tools make: permissions, the campaign's ad set, and node updates."""

    def __init__(self, *, granted=("ads_read", "ads_management"), budget_minor: int = 100000, **kw):
        super().__init__(**kw)
        self.granted, self.budget_minor = list(granted), budget_minor

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/", 2)[2]
        if path == "me/permissions":
            self.requests.append((request.method, path, None, request))
            return httpx.Response(200, json={"data": [{"permission": p, "status": "granted"} for p in self.granted]})
        if path.endswith("/adsets") and request.method == "GET":
            self.requests.append((request.method, path, None, request))
            return httpx.Response(200, json={"data": [{"id": "adset_1", "daily_budget": str(self.budget_minor)}]})
        if request.method == "POST" and path == "adset_1" and "daily_budget" in json.loads(request.content or b"{}"):
            body = json.loads(request.content)
            self.requests.append((request.method, path, body, request))
            self.budget_minor = int(body["daily_budget"])
            return httpx.Response(200, json={"success": True})
        return super().handle(request)


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url, meta_ads_access_token=TOKEN)


@pytest.fixture
def meta(monkeypatch):
    fake = AdsMeta()
    monkeypatch.setattr(tools_ads, "META_TRANSPORT", fake.transport)
    return fake


def _enable(db: Session, key: str, autonomy: int = 1, **settings_values):
    row = runner.ensure_agents(db, DEV_WORKSPACE)[key]
    row.enabled, row.autonomy_level = True, autonomy
    if settings_values:
        row.settings = {**(row.settings or {}), **settings_values}
    db.flush()
    return row


def _run(db: Session, settings, key: str):
    run = runner.run_agent(db, settings, DEV_WORKSPACE, key)
    assert run.status == "succeeded", run.error
    return run, {a.fingerprint: a for a in db.scalars(select(AgentAction).where(AgentAction.run_id == run.id))}


def _ctx(db: Session, settings, key: str = "ads_watchdog") -> AgentContext:
    return AgentContext(db=db, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi",
                        limits={"max_budget_change_pct": 20})


def _ad(db: Session, i: int, *, spend: float, leads: int, status="ACTIVE", impressions=20000, reach=10000, clicks=300, campaign=None,
        platform_rows=None, pins=None, created="2026-11-01T10:00:00+0530", text=None):
    ad_id = f"ad_c{i}"
    db.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id=ad_id, campaign_id=campaign or f"9000{i}", campaign_name=f"Campaign {i}", status=status,
                     channel="lead_form", objective="OUTCOME_LEADS", ad_name=f"Ad {i}", first_impression_date="2026-11-01", created_time=created,
                     metrics={"spend": spend, "impressions": impressions, "reach": reach, "clicks": clicks, "leads": leads},
                     breakdowns={"platform": platform_rows or []}, targeting={"targeted_pincodes": pins or []}, last_seen_at=utcnow()))
    for n in range(leads):
        db.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id=f"lead_{ad_id}_{n}", ad_id=ad_id, created_time="2026-11-20T10:00:00+0530",
                       platform="facebook" if n % 2 else "instagram", submitted_pincode=(pins or [None])[0], qualified=n % 3 == 0))
    if text:
        db.add(AdsCreative(workspace_id=DEV_WORKSPACE, ad_id=ad_id, campaign_id=campaign or f"9000{i}", primary_text=text, headline=""))
    db.flush()
    return ad_id


def _history(db: Session, days_ago: float, ads: dict):
    at = utcnow() - timedelta(days=days_ago)
    db.add(AgentRun(id=runner.new_id("agr_"), workspace_id=DEV_WORKSPACE, agent_key="ads_watchdog", trigger="schedule", status="succeeded",
                    queued_at=at, started_at=at, finished_at=at, counts={}, context_snapshot={"observation": {"at": at.isoformat(), "ads": ads}}))
    db.flush()


def _reference(db: Session):
    for name, data in DATASETS.items():
        db.add(AdsReferenceDataset(workspace_id=DEV_WORKSPACE, name=name, source_file=f"{name}.json", row_count=len(data), data=data))
    db.flush()


# ============================================================================================ ads_watchdog
def test_watchdog_without_meta_token_is_not_configured(ws, db_url):
    _enable(ws, "ads_watchdog")
    run = runner.run_agent(ws, make_settings(db_url), DEV_WORKSPACE, "ads_watchdog")
    assert run.status == "skipped_not_configured" and "meta_ads" in run.error


def test_watchdog_no_data_is_quiet(ws, settings):
    _enable(ws, "ads_watchdog")
    run, actions = _run(ws, settings, "ads_watchdog")
    assert actions == {} and run.counts["proposed"] == 0
    assert any("No Meta ads data" in n for n in run.context_snapshot["notes"])


def test_watchdog_proposes_pausing_an_expensive_ad_with_evidence(ws, settings):
    _enable(ws, "ads_watchdog", autonomy=3)  # even at L3 a money change waits for a person
    for i, (spend, leads) in enumerate([(1000, 10), (1200, 10), (900, 10), (6000, 10)], start=1):
        _ad(ws, i, spend=spend, leads=leads, platform_rows=[{"publisher_platform": "facebook", "spend": spend / 2, "impressions": 100},
                                                            {"publisher_platform": "instagram", "spend": spend / 2, "impressions": 100}])
    run, actions = _run(ws, settings, "ads_watchdog")
    assert set(actions) == {"ads_pause:ad_c4"}
    action = actions["ads_pause:ad_c4"]
    assert action.kind == "pause_ad" and action.status == "proposed" and action.requires_approval
    assert action.payload["adName"] == "Ad 4" and action.payload["cpl"] == 600.0 and action.payload["medianCpl"] == 110.0
    labels = [e["label"] for e in action.evidence]
    assert "Account median CPL" in labels and "Facebook CPL (spend / leads)" in labels and "This ad on Instagram" in labels
    assert "lifetime" in action.payload["basis"]
    _again, second = _run(ws, settings, "ads_watchdog")
    assert second == {} and _again.counts["deduplicated"] == 1
    assert run.context_snapshot["observation"]["ads"]["ad_c4"]["spend"] == 6000


def test_watchdog_uses_n_day_window_from_its_own_history(ws, settings):
    _enable(ws, "ads_watchdog")
    for i in (1, 2, 3):
        _ad(ws, i, spend=1000, leads=10)
    _ad(ws, 4, spend=1500, leads=10)  # lifetime CPL 150 (fine) …
    _history(ws, 3, {"ad_c4": {"spend": 500, "leads": 9, "impressions": 1, "clicks": 0}})  # … but ₹1000 for 1 lead in 3 days
    _run_, actions = _run(ws, settings, "ads_watchdog")
    action = actions["ads_pause:ad_c4"]
    assert action.payload["basis"] == "last 3 days" and action.payload["cpl"] == 1000.0


def test_watchdog_fatigue_links_to_creative_studio(ws, settings):
    _enable(ws, "ads_watchdog")
    _ad(ws, 1, spend=1000, leads=10, reach=4000)  # frequency 5
    _ad(ws, 2, spend=1000, leads=10, impressions=30000, clicks=330)
    _history(ws, 7, {"ad_c2": {"spend": 600, "leads": 6, "impressions": 20000, "clicks": 300}})   # last week CTR 0.3 %
    _history(ws, 14, {"ad_c2": {"spend": 300, "leads": 3, "impressions": 10000, "clicks": 150}})  # week before 1.5 %
    _run_, actions = _run(ws, settings, "ads_watchdog")
    fatigue = {fp: a for fp, a in actions.items() if fp.startswith("ads_fatigue:")}
    assert {fp.split(":")[1] for fp in fatigue} == {"ad_c1", "ad_c2"}
    a2 = next(a for fp, a in fatigue.items() if "ad_c2" in fp)
    assert a2.kind == "notify" and a2.payload["href"] == "/agents?agent=creative_studio" and "CTR fell" in a2.rationale


def test_watchdog_moves_budget_toward_the_cheaper_ad_set(ws, settings):
    _enable(ws, "ads_watchdog")
    _ad(ws, 1, spend=1000, leads=20, platform_rows=[{"publisher_platform": "instagram", "spend": 1000}])   # CPL 50, cheap
    _ad(ws, 2, spend=2000, leads=20)   # 100
    _ad(ws, 3, spend=4000, leads=20)   # 200, dear
    for i, minor in ((1, 50000), (2, 100000), (3, 150000)):
        ws.add(AdsOptimization(workspace_id=DEV_WORKSPACE, campaign_id=f"9000{i}", daily_budget=str(minor)))
    _history(ws, 1, {"ad_c1": {"spend": 550, "leads": 15}, "ad_c2": {"spend": 1500, "leads": 15}, "ad_c3": {"spend": 3000, "leads": 15}})
    _run_, actions = _run(ws, settings, "ads_watchdog")
    budget = {a.payload["campaignId"]: a for a in actions.values() if a.kind == "change_budget"}
    assert set(budget) == {"90001", "90003"}
    up, down = budget["90001"], budget["90003"]
    assert (up.payload["previousDailyBudget"], up.payload["newDailyBudget"]) == (500.0, 600.0)  # +20 %, pacing 90 %
    assert (down.payload["previousDailyBudget"], down.payload["newDailyBudget"]) == (1500.0, 1200.0)  # −20 %
    assert up.requires_approval and up.risk == "high"
    assert any(e["label"] == "Daily budget before → after" for e in up.evidence)


def test_watchdog_owns_spend_spike_and_zero_lead_alerts(ws, settings):
    """Moved from ops_watchdog on 2026-12-25: the ads_watchdog alone watches ad spend, records the spend readings, and
    reads the readings ops_watchdog stored before the move."""
    _enable(ws, "ads_watchdog")
    yesterday = (utcnow().astimezone(IST) - timedelta(days=5)).date().isoformat()
    ws.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="ad_live0", campaign_id="90009", campaign_name="Live", status="ACTIVE",
                     channel="lead_form", ad_name="Live ad", first_impression_date=yesterday, metrics={"spend": 1900.0},
                     breakdowns={"platform": []}, last_seen_at=utcnow()))
    ws.add(AdsSyncRun(id="adsr_spend1", workspace_id=DEV_WORKSPACE, kind="meta", trigger="scheduled", status="succeeded", counts={},
                      queued_at=utcnow() - timedelta(minutes=30), finished_at=utcnow() - timedelta(minutes=20)))
    for days_ago, total in ((7, 1000.0), (1, 1600.0)):  # old ops_watchdog readings: ₹100/day for a week, then ₹300 in a day
        at = utcnow() - timedelta(days=days_ago)
        ws.add(AgentRun(id=runner.new_id("agr_"), workspace_id=DEV_WORKSPACE, agent_key="ops_watchdog", trigger="schedule", status="succeeded",
                        queued_at=at, started_at=at, finished_at=at, counts={}, context_snapshot={"metaAds": {"totalSpend": total}}))
    ws.flush()
    run, actions = _run(ws, settings, "ads_watchdog")
    spike = next(a for fp, a in actions.items() if fp.startswith("ads_spend_spike:"))
    assert spike.kind == "notify" and spike.payload["agentTitle"] == "Ads watchdog" and "running hot" in spike.payload["title"]
    assert "ads_zero_leads:ad_live0" in actions
    assert run.context_snapshot["spendObservation"]["total"] == 1900.0  # the reading the reporter uses for period spend



    _assert_golden(AdsWatchdog())


# --------------------------------------------------------------------------------------- ads tools
LIVE_SETTINGS = dict(meta_ads_access_token=TOKEN, meta_ads_publish_account_id="act_42", meta_ads_page_id="page_1")


def _owned_by_account(db: Session, account: str = "act_42") -> None:
    for row in db.scalars(select(AdsMetaAd)):
        row.account_id = account
    db.flush()


def _live_draft(db: Session, *, campaign="90001", budget=1000.0, status="built", activated=False, declared=True) -> AdsStudioDraft:
    """A synthetic Ad Studio draft already on (fake) Meta: the only kind of ad an agent may resume or re-budget."""
    brief = {"objective": "leads", "angle": "general_opportunity", "product": "Synthetic"}
    if declared:
        brief["special_ad_category"] = {"status": "declared", "categories": ["NONE"], "declared_by": "Test", "statement": "synthetic"}
    draft = AdsStudioDraft(id=f"ads_{campaign}ab", workspace_id=DEV_WORKSPACE, platform="facebook", brief=brief, copy={"headline": "H"},
                           targeting={"daily_budget": budget, "meta_targeting": {"age_min": 21, "age_max": 45}}, mode="live",
                           status=status, guardrails={"max_daily_spend": budget * 2}, payload={}, meta_ids={
                               "campaign_id": campaign, "ad_set_id": "adset_1", "ad_id": f"ad_s{campaign}"},
                           result={"activated_at": "2026-12-01T00:00:00+00:00"} if activated else {})
    db.add(draft)
    db.flush()
    return draft


def _allow_external(db: Session, mode: str = "pause_only") -> None:
    """Wave 0 B3: the Owner's setting for campaigns created in Ads Manager (default off: NADIA changes none of them)."""
    from app.models import Workspace

    db.get(Workspace, DEV_WORKSPACE).external_ads_control = mode
    db.flush()


def _set_limit(db: Session, amount: float) -> None:
    from app.models import AdsSpendingPolicy

    db.add(AdsSpendingPolicy(workspace_id=DEV_WORKSPACE, max_daily_budget=amount))
    db.flush()


def test_ad_tools_refuse_unowned_ads_and_never_resume_synced_ones(live_dev_workspace, ws, db_url, meta):
    for name in ("pause_ad", "resume_ad", "change_budget"):
        assert get_tool(name).requires_approval and get_tool(name).provider_mutation and get_tool(name).manages_transaction
    settings = make_settings(db_url, **LIVE_SETTINGS)
    # An arbitrary Meta ad (not published by this workspace's Ad Studio, not in its own sync) is never touched.
    with pytest.raises(ToolError, match="does not belong to this workspace"):
        get_tool("pause_ad").run(_ctx(ws, settings), {"adId": "ad_foreign"})
    with pytest.raises(ToolError, match="resumes only ads this workspace published"):
        get_tool("resume_ad").run(_ctx(ws, settings), {"adId": "ad_foreign"})
    # A synced ad of the workspace can be paused, never resumed by NADIA (no spending authorization for it).
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws)
    with pytest.raises(ToolError, match="resumes only ads this workspace published"):
        get_tool("resume_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    # A synced ad under another ad account than the workspace's selected one is refused.
    _owned_by_account(ws, "act_999")
    with pytest.raises(ToolError, match="does not belong to the workspace's selected ad account"):
        get_tool("pause_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert not [r for r in meta.requests if r[0] == "POST"]  # nothing was written
    dry = get_tool("pause_ad").dry_run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert dry["configured"] is True and dry["owned"] is True and dry["publishedByAdStudio"] is False and "PAUSED" in dry["wouldCall"]


def test_ad_tools_never_use_a_credential_the_workspace_does_not_own(live_dev_workspace, ws, db_url, meta, connection):
    """P1-16: the server token is used only when it is bound to this workspace (META_ADS_WORKSPACE_ID); otherwise the
    agent has no credential and nothing is sent — never another workspace's credential, never a silent fallback."""
    from app.models import Workspace as W

    with Session(bind=connection, join_transaction_mode="create_savepoint") as other:
        other.add(W(id="ws-other-agents", name="Other", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 11, 1),
                    reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1),
                    baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        other.commit()
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws)
    foreign = make_settings(db_url, **LIVE_SETTINGS, meta_ads_workspace_id="ws-other-agents")
    with pytest.raises(ToolError, match="No Meta advertising credential"):
        get_tool("pause_ad").run(_ctx(ws, foreign), {"adId": "ad_c1"})
    assert not meta.requests
    assert get_tool("pause_ad").dry_run(_ctx(ws, foreign), {"adId": "ad_c1"})["configured"] is False


def test_ad_tools_act_with_the_workspace_business_credential_on_its_own_ad_account(live_dev_workspace, ws, db_url, connection, monkeypatch):
    """AC-P1-16a: with a business connection, the agent uses that workspace credential (never the server token) on the
    workspace's selected ad account."""
    from cryptography.fernet import Fernet

    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.instagram.crypto import TokenCipher

    key = Fernet.generate_key().decode()
    business_token = "SYNTHETIC-WORKSPACE-BUSINESS-TOKEN"
    encrypted, version = TokenCipher(key, 1).encrypt(business_token)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(FacebookBusinessConnection(workspace_id=DEV_WORKSPACE, business_id="80012", token_ciphertext=encrypted, token_key_version=version,
                                         token_type="system_user", status="connected", scopes=["ads_management", "ads_read"],
                                         granular_scopes={}, pages=[], ad_accounts=[{"id": "42", "tasks": ["ADVERTISE"]}], forms=[], page_id="1010", ad_account_id="42"))
        s.commit()
    fake = AdsMeta()
    monkeypatch.setattr(tools_ads, "META_TRANSPORT", fake.transport)
    # A server token is configured too: it must not be used for a workspace with its own business credential.
    settings = make_settings(db_url, **LIVE_SETTINGS, instagram_token_encryption_key=key, instagram_app_id="1234567890",
                             instagram_app_secret="synthetic-instagram-app-secret", instagram_graph_api_version="v26.0",
                             instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback")
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws, "act_42")
    _allow_external(ws)
    out = get_tool("pause_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert out["operationState"] == "confirmed"
    sent = [r for r in fake.requests if r[0] == "POST"]
    assert [(p, b) for _m, p, b, _r in sent] == [("ad_c1", {"status": "PAUSED"})]
    assert {r[3].headers["authorization"] for r in fake.requests} == {f"Bearer {business_token}"}
    from app.models import AdsOperation

    op = ws.get(AdsOperation, out["operationId"])
    assert (op.credential_kind, op.ad_account_id) == ("facebook_business", "42")
    # A revoked (or disconnected) workspace credential authorizes nothing more, and the configured server token is not
    # used as a fallback.
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(FacebookBusinessConnection).where(FacebookBusinessConnection.workspace_id == DEV_WORKSPACE)
                  .values(status="revoked", credential_generation=FacebookBusinessConnection.credential_generation + 1))
        s.commit()
    _ad(ws, 2, spend=100, leads=1)
    _owned_by_account(ws, "act_42")
    fake.requests.clear()
    ctx = _ctx(ws, settings)
    ctx.action_id = "aga_after_revoke"
    with pytest.raises(ToolError):
        get_tool("pause_ad").run(ctx, {"adId": "ad_c2"})
    assert [r for r in fake.requests if r[0] == "POST"] == []
    assert TOKEN not in {r[3].headers.get("authorization", "") for r in fake.requests}


def test_pause_ad_run_is_journalled_idempotent_and_its_undo_never_resumes_a_synced_ad(live_dev_workspace, ws, db_url, meta):
    from app.models import AdsOperation

    settings = make_settings(db_url, **LIVE_SETTINGS)
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws)
    _allow_external(ws)
    ctx = _ctx(ws, settings)
    ctx.action_id = "aga_synthetic_1"
    tool = get_tool("pause_ad")
    result = tool.run(ctx, {"adId": "ad_c1"})
    assert result["status"] == "PAUSED" and result["operationState"] == "confirmed" and result["undo"] == {"adId": "ad_c1", "restoreStatus": "ACTIVE"}
    assert [(m, p, b) for m, p, b, _r in meta.requests if m == "POST"] == [("POST", "ad_c1", {"status": "PAUSED"})]
    op = ws.get(AdsOperation, result["operationId"])
    assert op.initiated_by == "agent:agent" and op.agent_action_id == "aga_synthetic_1" and op.credential_kind == "server"
    # A duplicated / retried execution of the same action sends nothing again (idempotency key = action id).
    again = tool.run(ctx, {"adId": "ad_c1"})
    assert again["operationId"] == result["operationId"]
    assert len([r for r in meta.requests if r[0] == "POST"]) == 1
    with pytest.raises(ConflictError, match="resumes only ads"):
        tool.undo(ctx, {"adId": "ad_c1"}, result["undo"])
    for _m, _p, _b, req in meta.requests:
        assert TOKEN not in str(req.url)


def test_agent_resume_obeys_spending_eligibility_and_the_workspace_limit(live_dev_workspace, ws, db_url, meta):
    settings = make_settings(db_url, **LIVE_SETTINGS)
    draft = _live_draft(ws, status="built", activated=True)
    ctx = _ctx(ws, settings)
    ctx.action_id = "aga_synthetic_2"
    with pytest.raises(ToolError, match="No daily spending limit"):
        get_tool("resume_ad").run(ctx, {"adId": draft.meta_ids["ad_id"]})
    assert not [r for r in meta.requests if r[0] == "POST"]
    _set_limit(ws, 500)  # below the ad's ₹1,000 a day
    ctx.action_id = "aga_synthetic_3"
    with pytest.raises(ToolError, match="above the workspace limit"):
        get_tool("resume_ad").run(ctx, {"adId": draft.meta_ids["ad_id"]})
    assert not [r for r in meta.requests if r[0] == "POST"]
    ws.query(__import__("app.models", fromlist=["AdsSpendingPolicy"]).AdsSpendingPolicy).update({"max_daily_budget": 1500})
    ctx.action_id = "aga_synthetic_4"
    out = get_tool("resume_ad").run(ctx, {"adId": draft.meta_ids["ad_id"]})
    assert out["status"] == "ACTIVE" and out["operationState"] == "confirmed" and out["dailyBudget"] == 1000
    assert [(p, b) for m, p, b, _r in meta.requests if m == "POST"] == [(i, {"status": "ACTIVE"}) for i in ("90001", "adset_1", "ad_s90001")]
    ws.refresh(draft)
    assert draft.status == "active"


def test_change_budget_run_cap_and_undo(live_dev_workspace, ws, db_url, meta):
    settings = make_settings(db_url, **LIVE_SETTINGS)
    draft = _live_draft(ws, budget=1000, status="built")
    tool = get_tool("change_budget")
    assert tool.editable_fields == ("newDailyBudget",)
    with pytest.raises(ToolError, match="capped at ±20%"):
        tool.run(_ctx(ws, settings), {"campaignId": "90001", "previousDailyBudget": 1000, "newDailyBudget": 1300})
    assert tool.dry_run(_ctx(ws, settings), {"campaignId": "90001", "previousDailyBudget": 1000, "newDailyBudget": "1,200"})["newDailyBudget"] == 1200
    result = tool.run(_ctx(ws, settings), {"campaignId": "90001", "previousDailyBudget": 1000, "newDailyBudget": "1200"})
    assert meta.budget_minor == 120000 and result["undo"]["previousDailyBudget"] == 1000 and result["operationId"]
    ws.refresh(draft)
    assert draft.targeting["daily_budget"] == 1200
    undone = tool.undo(_ctx(ws, settings), {}, result["undo"])
    assert undone["restoredDailyBudget"] == 1000 and meta.budget_minor == 100000
    # Someone changed the budget meanwhile: nothing is written.
    ws.refresh(draft)
    draft.targeting = {**draft.targeting, "daily_budget": 900}
    ws.flush()
    before = len(meta.requests)
    with pytest.raises(ToolError, match="not ₹1,000.00"):
        tool.run(_ctx(ws, settings), {"campaignId": "90001", "previousDailyBudget": 1000, "newDailyBudget": 1100})
    assert len(meta.requests) == before
    with pytest.raises(ConflictError):
        tool.undo(_ctx(ws, settings), {}, result["undo"])
    # A campaign NADIA did not publish: budgets are changed in Ads Manager, not by an agent.
    with pytest.raises(ToolError, match="only for ads this workspace published"):
        tool.run(_ctx(ws, settings), {"campaignId": "777001", "previousDailyBudget": 1000, "newDailyBudget": 1100})


def test_agent_ad_tools_never_change_meta_from_a_demo_workspace(ws, db_url, meta):
    settings = make_settings(db_url, **LIVE_SETTINGS)
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws)
    with pytest.raises(ToolError, match="demonstration workspace"):
        get_tool("pause_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert not meta.requests


def test_an_approved_agent_pause_fails_safely_in_a_demo_workspace(ws, settings, meta, client_as):
    """DEMO-2 through the real approval path (inbox → runner → tool): refused, recorded as failed, nothing sent."""
    _enable(ws, "ads_watchdog")
    for i, (spend, leads) in enumerate([(1000, 10), (1200, 10), (900, 10), (6000, 10)], start=1):
        _ad(ws, i, spend=spend, leads=leads)
    _owned_by_account(ws)
    _run_, actions = _run(ws, settings, "ads_watchdog")
    owner = client_as("usr-mansi")
    owner.app.state.settings = owner.app.state.settings.model_copy(update={
        "meta_ads_access_token": settings.meta_ads_access_token, "meta_ads_publish_account_id": "act_42"})
    res = owner.post(api(f"/agents/actions/{actions['ads_pause:ad_c4'].id}/approve"))
    assert res.status_code == 200 and res.json()["status"] == "failed", res.json()
    assert res.json()["result"]["reason"] == "demo_workspace" and res.json()["result"]["simulated"] is False
    assert meta.requests == []


def test_approving_a_pause_through_the_api(live_dev_workspace, ws, settings, meta, client_as):
    _enable(ws, "ads_watchdog")
    for i, (spend, leads) in enumerate([(1000, 10), (1200, 10), (900, 10), (6000, 10)], start=1):
        _ad(ws, i, spend=spend, leads=leads)
    _owned_by_account(ws)
    _run_, actions = _run(ws, settings, "ads_watchdog")
    action = actions["ads_pause:ad_c4"]
    assert action.payload["external"] is True
    _allow_external(ws)
    owner = client_as("usr-mansi")
    owner.app.state.settings = owner.app.state.settings.model_copy(update={
        "meta_ads_access_token": settings.meta_ads_access_token, "meta_ads_publish_account_id": "act_42"})
    res = owner.post(api(f"/agents/actions/{action.id}/approve"))
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "done", res.json().get("result")
    assert ("POST", "ad_c4", {"status": "PAUSED"}) in [(m, p, b) for m, p, b, _r in meta.requests]
    # Undo would resume a synced (non-Ad Studio) ad: refused, nothing is sent.
    before = len(meta.requests)
    undone = owner.post(api(f"/agents/actions/{action.id}/undo"))
    assert undone.status_code == 409 and len(meta.requests) == before


def test_after_sync_hook_runs_the_watchdog_only_when_on(connection, db_url):
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    settings = make_settings(db_url, meta_ads_access_token=TOKEN)
    assert after_ads_sync(factory, settings, DEV_WORKSPACE, "adsr_x") is None  # off by default
    with factory() as s:
        bind_workspace(s, DEV_WORKSPACE)
        _enable(s, "ads_watchdog")
        s.commit()
    assert after_ads_sync(factory, settings, DEV_WORKSPACE, "adsr_x") == "succeeded"
    with factory() as s:
        bind_workspace(s, DEV_WORKSPACE)
        run = s.scalars(select(AgentRun).where(AgentRun.agent_key == "ads_watchdog").order_by(AgentRun.queued_at.desc())).first()
        assert run.trigger == "event" and run.event_ref == "adsr_x"


# ========================================================================================== campaign_planner
def test_planner_without_reference_data_is_quiet(ws, settings):
    _enable(ws, "campaign_planner")
    run, actions = _run(ws, settings, "campaign_planner")
    assert actions == {}
    assert any("No SBI coverage reference data" in n for n in run.context_snapshot["notes"])


def test_planner_proposes_drafts_from_district_history(ws, settings):
    _reference(ws)
    _enable(ws, "campaign_planner", weeklyLeadGoal=70, excludeDistricts=["Samplegarh"])
    old = (utcnow().astimezone(IST) - timedelta(days=60)).strftime("%Y-%m-%dT10:00:00+0530")
    _ad(ws, 1, spend=1000, leads=10, pins=["140001"], created=old,
        platform_rows=[{"publisher_platform": "facebook", "spend": 500}, {"publisher_platform": "instagram", "spend": 500}])
    run, actions = _run(ws, settings, "campaign_planner")
    assert actions, run.context_snapshot["notes"]
    proposals = list(actions.values())
    districts = [d for a in proposals for d in a.payload["districts"]]
    assert "Kheri" not in districts and "Samplegarh" not in districts and "Villagedist" in districts
    a = next(p for p in proposals if "Villagedist" in p.payload["districts"])
    assert a.kind == "create_campaign_draft" and a.risk == "low" and a.payload["platform"] in ("facebook", "instagram", "both")
    assert 300 <= a.payload["dailyBudget"] <= 2000 and a.payload["leadGoal"] > 0
    assert date.fromisoformat(a.payload["endDate"]) > date.fromisoformat(a.payload["startDate"])
    assert any("Villagedist" in e["label"] and "district history" in str(e["value"]) for e in a.evidence)
    testpur = next((p for p in proposals if "Testpur" in p.payload["districts"]), None)
    assert testpur is not None and "exploration bonus" in testpur.rationale


def test_create_campaign_draft_run_and_undo(ws, settings):
    _reference(ws)
    tool = get_tool("create_campaign_draft")
    assert not tool.requires_approval and tool.risk == "low"
    start = date.today() + timedelta(days=1)
    payload = {"name": "Testpur pilot", "platform": "facebook", "districts": "Testpur, Kheri", "dailyBudget": "500",
               "startDate": start.isoformat(), "endDate": (start + timedelta(days=13)).isoformat(), "leadGoal": 40, "expectedCpl": 175.0}
    assert tool.dry_run(_ctx(ws, settings), payload)["publishes"] is False
    result = tool.run(_ctx(ws, settings), payload)
    campaign, draft = ws.get(Campaign, result["campaignId"]), ws.get(AdsStudioDraft, result["draftId"])
    assert campaign.status == "draft" and campaign.platform == "facebook" and campaign.budget_inr == 7000 and campaign.studio_draft_id == draft.id
    assert draft.mode == "dry_run" and draft.campaign_id == campaign.id and draft.targeting["districts"] == ["Testpur"]  # Kheri is saturated
    assert result["draftHref"] == f"/campaigns/new?draft={draft.id}"
    undone = tool.undo(_ctx(ws, settings), payload, result["undo"])
    assert sorted(undone["removed"]) == ["campaign", "draft"]
    assert ws.get(Campaign, result["campaignId"]) is None and ws.get(AdsStudioDraft, result["draftId"]) is None
    with pytest.raises(ToolError, match="capped|between"):
        tool.run(_ctx(ws, settings), {**payload, "dailyBudget": 10})


def test_planner_golden_cases():
    _assert_golden(CampaignPlanner())


# =========================================================================================== creative_studio
def _campaign_with_draft(db: Session, settings, **campaign_fields) -> tuple[Campaign, AdsStudioDraft]:
    from app.services.ads.studio import service as studio

    campaign = Campaign(id="cmp-cs-1", code="#CAM-99001", name="Testpur leads", objective="Lead Generation", focus="Lead Generation",
                        status=campaign_fields.get("status", "active"), platform="facebook", creatives_count=0, owner="Test",
                        target_regions=["Testpur"], hashtags=[], position=-999)
    db.add(campaign)
    db.flush()
    draft = studio.create_draft(db, settings, member_id="usr-mansi", brief={"angle": "general_opportunity", "language": "hindi"},
                                copy={**rules.caption_to_copy(1), "source": "locked_caption"},
                                targeting_in={"districts": ["Testpur"], "village_codes": [], "age_min": 21, "age_max": 50, "gender": "all",
                                              "daily_budget": 500.0, "schedule_days": 7, "placements": "advantage"},
                                destination={"type": "website", "url": rules.DEFAULT_DESTINATION_URL}, target_cpa=None, platform="facebook",
                                campaign_id=campaign.id)
    return campaign, draft


def test_default_templates_pass_the_guardrails():
    assert {t["angle"] for t in DEFAULT_TEMPLATES} == {"earnings", "trust_sbi", "zero_investment_esaf", "community_women", "local_language"}
    assert {t["language"] for t in DEFAULT_TEMPLATES} == {"hindi", "english"}
    for t in DEFAULT_TEMPLATES:
        assert template_problems(t) == [], t["id"]
    assert template_problems({**DEFAULT_TEMPLATES[0], "ctaText": "Apply"})  # unapproved CTA
    assert template_problems({**DEFAULT_TEMPLATES[0], "primaryText": "Check Eligibility now"})
    assert template_problems({**DEFAULT_TEMPLATES[0], "headline": "Hi {name}"})


def test_creative_studio_no_drafts_is_quiet(ws, settings):
    _enable(ws, "creative_studio")
    run, actions = _run(ws, settings, "creative_studio")
    assert actions == {} and any("nothing to add variants to" in n for n in run.context_snapshot["notes"])


def test_creative_studio_learns_the_winning_angle_and_proposes_variants(ws, settings):
    _reference(ws)
    _campaign_with_draft(ws, settings)
    _enable(ws, "creative_studio", templates=[*DEFAULT_TEMPLATES, {"id": "bad", "angle": "earnings", "language": "hindi", "headline": "x",
                                                                   "primaryText": "y", "ctaText": "Click here"}])
    _ad(ws, 1, spend=1000, leads=20, text="SBI के साथ जुड़ें")         # trust_sbi: ₹50 per lead
    _ad(ws, 2, spend=4000, leads=20, text="अच्छी कमाई का मौका")       # earnings: ₹200 per lead
    run, actions = _run(ws, settings, "creative_studio")
    stats = run.context_snapshot["angleStats"]
    assert stats["trust_sbi"]["results"] == 20 and stats["earnings"]["spend"] == 4000
    variants = sorted(actions.values(), key=lambda a: -a.confidence)
    assert len(variants) == 2 and all(a.kind == "add_draft_variant" for a in variants)
    assert variants[0].payload["angle"] == "trust_sbi" and "cheapest angle" in variants[0].rationale
    assert all(a.payload["ctaText"] in rules.APPROVED_CTAS and a.payload["language"] == "hindi" for a in variants)
    assert not any(a.payload["templateId"] == "bad" for a in variants)


def test_add_draft_variant_run_and_undo(ws, settings):
    _reference(ws)
    _campaign, draft = _campaign_with_draft(ws, settings)
    tool = get_tool("add_draft_variant")
    payload = {"draftId": draft.id, "angle": "community_women", "language": "hindi", "templateId": "women-hi",
               "headline": "अपने इलाके में नई पहचान बनाएं", "primaryText": "महिलाओं के लिए सम्मानजनक काम", "description": "सम्मानजनक कार्य",
               "ctaText": "आज ही शुरुआत करें"}
    with pytest.raises(ToolError, match="Ad Studio rules"):
        tool.run(_ctx(ws, settings), {**payload, "ctaText": "Apply now"})
    result = tool.run(_ctx(ws, settings), payload)
    ws.refresh(draft)
    stored = draft.copy["variants"]
    assert len(stored) == 1 and stored[0]["angle"] == "women_first" and stored[0]["creative_angle"] == "community_women"
    assert draft.copy["headline"] == rules.caption_to_copy(1)["headline"]  # the draft's own copy is unchanged
    with pytest.raises(ToolError, match="same variant"):
        tool.run(_ctx(ws, settings), payload)
    tool.undo(_ctx(ws, settings), payload, result["undo"])
    ws.refresh(draft)
    assert draft.copy["variants"] == []


def test_creative_studio_golden_cases():
    _assert_golden(CreativeStudio())


# ===================================================================================== shared checks
def _assert_golden(agent):
    for case in agent.golden_cases():
        actions = agent.plan(None, case["input"])
        fps, kinds, expected = [a.fingerprint for a in actions], {a.kind for a in actions}, case["expected"]
        if "maxActions" in expected:
            assert len(actions) <= expected["maxActions"], case["name"]
        for fp in expected.get("fingerprints", []):
            assert fp in fps, (case["name"], fps)
        for kind in expected.get("kinds", []):
            assert kind in kinds, case["name"]


def test_all_three_can_be_enabled_through_the_api(client):
    for key in ("ads_watchdog", "campaign_planner", "creative_studio"):
        res = client.patch(api(f"/agents/{key}"), json={"enabled": True})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["enabled"] is True and body["implemented"] is True
        assert "ai" not in body.get("requiredSources", [])


def test_other_workspace_ads_are_invisible(connection, ws, settings):
    other = "ws-ads-agents-other"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=other, name="Other", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 11, 1),
                        reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1),
                        baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        s.flush()
        bind_workspace(s, other)
        for i in range(1, 5):
            s.add(AdsMetaAd(workspace_id=other, ad_id=f"ad_other_{i}", campaign_id=f"8000{i}", status="ACTIVE", channel="lead_form",
                            first_impression_date="2026-11-01", metrics={"spend": 1000 * i * i}, last_seen_at=utcnow()))
        s.commit()
    _enable(ws, "ads_watchdog")
    # ADS-OAUTH-1: with two workspaces, a server token without META_ADS_WORKSPACE_ID belongs to neither of them.
    unowned = runner.run_agent(ws, settings, DEV_WORKSPACE, "ads_watchdog")
    assert unowned.status == "skipped_not_configured"
    run, actions = _run(ws, settings.model_copy(update={"meta_ads_workspace_id": DEV_WORKSPACE}), "ads_watchdog")
    assert actions == {} and run.context_snapshot["ads"] == []


# --------------------------------------------------------------------------------------- Wave 0: write policy at send time
def test_external_ads_follow_the_owner_setting_off_pause_only_full(live_dev_workspace, ws, db_url, meta):
    """B2/B3: an ad NADIA did not create is external. off → nothing; pause_only → pause only; full → also never resumed by an
    agent (no spending authorization for it). Each refusal sends nothing."""
    settings = make_settings(db_url, **LIVE_SETTINGS)
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws)
    with pytest.raises(ToolError, match=r"Owner setting: off"):
        get_tool("pause_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert not [r for r in meta.requests if r[0] == "POST"]
    _allow_external(ws, "pause_only")
    out = get_tool("pause_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert out["operationState"] == "confirmed"
    _allow_external(ws, "full")
    with pytest.raises(ToolError, match="resumes only ads this workspace published"):
        get_tool("resume_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert [(p, b) for m, p, b, _r in meta.requests if m == "POST"] == [("ad_c1", {"status": "PAUSED"})]


def test_a_mode_change_after_queueing_stops_the_send(live_dev_workspace, ws, db_url, meta, monkeypatch):
    """Stale queued work: the Owner switches external control off after the pause was recorded → nothing is sent."""
    from app.models import AdsOperation
    from app.services.ads import operations

    settings = make_settings(db_url, **LIVE_SETTINGS)
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws)
    _allow_external(ws, "pause_only")
    real_begin = operations.begin

    def begin_then_switch_off(*a, **kw):
        out = real_begin(*a, **kw)
        _allow_external(ws, "off")
        return out

    monkeypatch.setattr(operations, "begin", begin_then_switch_off)
    with pytest.raises(ToolError, match=r"Owner setting: off"):
        get_tool("pause_ad").run(_ctx(ws, settings), {"adId": "ad_c1"})
    assert not [r for r in meta.requests if r[0] == "POST"]
    ops = list(ws.scalars(select(AdsOperation).where(AdsOperation.workspace_id == DEV_WORKSPACE)))
    assert ops and all(o.state != "confirmed" for o in ops)


def test_an_approver_who_lost_ads_manage_or_no_approver_sends_nothing(live_dev_workspace, ws, db_url, meta):
    """B4: the approving member must still be active, in the workspace and allowed to change ads; no approver → refused."""
    from app.models import TeamMember
    from app.models.enums import MemberAccess, MemberStatus

    settings = make_settings(db_url, **LIVE_SETTINGS)
    _ad(ws, 1, spend=100, leads=1)
    _owned_by_account(ws)
    _allow_external(ws, "pause_only")
    rahul = ws.get(TeamMember, "usr-rahul")
    rahul.access = MemberAccess.editor  # Admin → Editor: no ads:manage any more
    ws.flush()
    ctx = _ctx(ws, settings)
    ctx.member_id = "usr-rahul"
    with pytest.raises(ToolError, match="no longer has permission to change ads"):
        get_tool("pause_ad").run(ctx, {"adId": "ad_c1"})
    rahul.access, rahul.status = MemberAccess.admin, MemberStatus.suspended
    ws.flush()
    with pytest.raises(ToolError, match="no longer has permission to change ads"):
        get_tool("pause_ad").run(ctx, {"adId": "ad_c1"})
    ctx.member_id = None
    with pytest.raises(ToolError, match="no approving member"):
        get_tool("pause_ad").run(ctx, {"adId": "ad_c1"})
    assert not [r for r in meta.requests if r[0] == "POST"]


def test_the_worker_path_acts_for_the_member_who_approved(live_dev_workspace, ws, settings, meta, monkeypatch):
    """B4 (Celery/scheduler path): execute_action without a member uses decided_by, so a revoked approver stops the send."""
    from app.models import TeamMember
    from app.models.enums import MemberAccess

    _enable(ws, "ads_watchdog")
    for i, (spend, leads) in enumerate([(1000, 10), (1200, 10), (900, 10), (6000, 10)], start=1):
        _ad(ws, i, spend=spend, leads=leads)
    _owned_by_account(ws)
    _run_, actions = _run(ws, settings, "ads_watchdog")
    action = actions["ads_pause:ad_c4"]
    _allow_external(ws, "pause_only")
    live = settings.model_copy(update={"meta_ads_access_token": TOKEN, "meta_ads_publish_account_id": "act_42"})
    action.status, action.decided_by = "approved", "usr-rahul"
    ws.get(TeamMember, "usr-rahul").access = MemberAccess.viewer
    ws.flush()
    seen: list[str | None] = []
    real = runner.tool_context

    def spy(*a, **kw):
        seen.append(kw.get("member_id"))
        return real(*a, **kw)

    monkeypatch.setattr(runner, "tool_context", spy)
    done = runner.execute_action(ws, live, action.id)
    assert seen == ["usr-rahul"]
    assert done.status == "failed" and "no longer has permission" in json.dumps(done.result)
    assert not [r for r in meta.requests if r[0] == "POST"]
