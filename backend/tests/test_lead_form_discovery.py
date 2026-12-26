"""ADS-OAUTH-3 — automatic lead-form discovery: the selected Page's forms are re-read (GET only), new forms are found
after the connection, every stored form's leads are read whatever the insights say, unknown-form lead webhooks wait
instead of being dropped, and the refresh is rate-limited and Admin-only. Synthetic data and mocked Meta only."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.tenancy import bind_workspace
from app.models import AdsLead, AdsMetaAd, FacebookPage, MetaWebhookEvent, TeamMember, Workspace
from app.models.facebook_business import FacebookBusinessAsset, FacebookBusinessConnection
from app.services.ads import lead_forms, sync
from app.services.ads.meta.client import MetaAdsClient
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher
from app.services.webhooks import intake, processing

from .conftest import DEV_WORKSPACE, api, make_settings

pytestmark = pytest.mark.usefixtures("live_dev_workspace")

FERNET_KEY = Fernet.generate_key().decode()
PAGE = "5550000000000020"
FORM_A = "7100000000000001"       # selected with the Page, used by campaign 6100000000000001
FORM_B = "7100000000000002"       # created at Meta later, outside NADIA
FORM_C = "7100000000000003"       # stored earlier, no longer listed by Meta
OTHER_WS = "ws-leadforms-other"
QUESTIONS = [{"key": "full_name", "label": "Full name"}, {"key": "phone_number", "label": "Phone number"}, {"key": "pin", "label": "Pin code"}]


def lead(lead_id: str, *, campaign: str = "", ad: str = "", day: int = 1, pin: str = "110001") -> dict:
    values = {"full_name": f"Synthetic {lead_id}", "phone_number": f"+9100000{lead_id[-5:]}", "pin": pin}
    return {"id": lead_id, "created_time": f"2026-12-0{day}T10:00:00+0000", "campaign_id": campaign, "ad_id": ad, "adset_id": "",
            "field_data": [{"name": k, "values": [v]} for k, v in values.items()]}


class FakeGraph:
    """Synthetic Graph API for one Page: its form list (paged), each form's leads and questions, one campaign 6100000000000001 whose
    insights report ``insight_leads`` leads, and lead lookups for webhooks. Records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.forms = [{"id": FORM_A, "name": "Loan enquiry", "status": "ACTIVE"}, {"id": FORM_B, "name": "Made in Ads Manager", "status": "ACTIVE"}]
        self.per_page = 50
        self.form_error: dict | None = None
        self.insight_leads = 0
        self.no_campaigns = False                     # Meta returns no campaign (and so no ad) for the account
        self.leads = {
            FORM_A: [lead("9100001", campaign="6100000000000001", ad="6200000000000001", day=3), lead("9100002", campaign="6100000000000001", ad="6200000000000001", day=2),
                     lead("9100003", campaign="6100000000000999", ad="6200000000000999", day=1)],
            FORM_B: [lead("9100004", day=4)],
        }
        self.webhook_leads: dict[str, dict] = {}

    @property
    def paths(self) -> list[str]:
        return [self.path(r) for r in self.requests]

    @staticmethod
    def path(request: httpx.Request) -> str:
        return re.sub(r"^/v\d+\.\d+/", "", request.url.path)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, params = self.path(request), request.url.params
        if path == f"{PAGE}/leadgen_forms":
            if self.form_error:
                return httpx.Response(400, json={"error": self.form_error})
            start = int(params.get("after") or 0)
            chunk = self.forms[start:start + self.per_page]
            nxt = start + self.per_page
            paging = {"cursors": {"after": str(nxt)}, "next": "https://graph.example/next"} if nxt < len(self.forms) else {"cursors": {}}
            return httpx.Response(200, json={"data": chunk, "paging": paging})
        if path in self.webhook_leads:
            return httpx.Response(200, json=self.webhook_leads[path])
        form, _, kind = path.partition("/")
        if form in self.leads or form == FORM_C:
            if kind == "leads":
                return httpx.Response(200, json={"data": self.leads.get(form, [])})
            return httpx.Response(200, json={"questions": QUESTIONS})
        if path == "me/adaccounts":
            return httpx.Response(200, json={"data": [{"id": "act_1", "name": "Synthetic account"}]})
        if path == "act_1/campaigns" and self.no_campaigns:
            return httpx.Response(200, json={"data": []})
        if path == "act_1/campaigns":
            return httpx.Response(200, json={"data": [{"id": "6100000000000001", "name": "Leads", "effective_status": "ACTIVE",
                                                       "objective": "OUTCOME_LEADS", "created_time": "2026-12-01T00:00:00+0000"}]})
        if path == "act_1/adimages":
            return httpx.Response(200, json={"data": []})
        if path == "6100000000000001/ads":
            return httpx.Response(200, json={"data": [{"id": "6200000000000001", "name": "Ad", "creative": {"object_story_spec": {"link_data": {
                "message": "Body", "name": "Head", "call_to_action": {"type": "SIGN_UP", "value": {"lead_gen_form_id": FORM_A}}}}}}]})
        if path == "6100000000000001/adsets":
            return httpx.Response(200, json={"data": [{"targeting": {"geo_locations": {"zips": [{"key": "IN:110001", "name": "110001"}]}},
                                                       "optimization_goal": "LEAD_GENERATION", "daily_budget": "50000"}]})
        if path == "6100000000000001/insights":
            if params.get("breakdowns"):
                return httpx.Response(200, json={"data": []})
            return httpx.Response(200, json={"data": [{
                "impressions": "1000", "reach": "800", "clicks": "50", "spend": "100.00", "date_start": "2026-12-01",
                "actions": [{"action_type": "lead", "value": str(self.insight_leads)}]}]})
        return httpx.Response(400, json={"error": {"code": 100, "message": "Unsupported get request"}})


def settings_for(db_url: str, **overrides):
    base = dict(instagram_app_id="2220002", instagram_app_secret="test-instagram-app-secret-lf-0001",
                instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback", instagram_graph_api_version="v26.0",
                instagram_token_encryption_key=FERNET_KEY, facebook_app_id="1110001", facebook_app_secret="test-facebook-app-secret-lf-0001",
                facebook_webhook_verify_token="fb-verify-token-for-lead-forms-0001", meta_ads_access_token=None,
                meta_ads_workspace_id=DEV_WORKSPACE)
    base.update(overrides)
    return make_settings(db_url, **base)


def factory_for(graph: FakeGraph):
    return lambda s: MetaAdsClient(s, transport=httpx.MockTransport(graph), sleep=lambda _s: None)


@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def sessions(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


def seed(sessions, *, workspace: str = DEV_WORKSPACE, page_id: str = PAGE, forms: list[dict] | None = None,
         scopes: tuple[str, ...] = ("ads_read", "leads_retrieval", "pages_manage_metadata"),
         page_scopes: tuple[str, ...] = ("leads_retrieval",), forms_sync: dict | None = None, business_id: str = "87001", ad_account: str = "1") -> None:
    cipher = TokenCipher(FERNET_KEY, 1)
    page_token, version = cipher.encrypt("MOCK-PAGE-CREDENTIAL")
    system_token, _ = cipher.encrypt("MOCK-SYSTEM-CREDENTIAL")
    with sessions() as db:
        db.add(FacebookPage(id=f"fbpg_{workspace}", workspace_id=workspace, page_id=page_id, name="Synthetic Page", status="connected",
                            connected_at=utcnow(), token_ciphertext=page_token, token_key_version=version, granted_scopes=list(page_scopes)))
        db.add(FacebookBusinessConnection(
            workspace_id=workspace, business_id=business_id, token_ciphertext=system_token, token_key_version=version, token_type="system_user",
            status="connected", scopes=list(scopes), granular_scopes={}, pages=[], ad_accounts=[], page_id=page_id, ad_account_id=ad_account,
            forms=forms if forms is not None else [{"id": FORM_A, "name": "Loan enquiry", "tasks": []}], forms_sync=forms_sync or {}))
        db.flush()
        db.add(FacebookBusinessAsset(workspace_id=workspace, asset_type="page", asset_id=page_id))
        db.commit()


def business_row(sessions, workspace: str = DEV_WORKSPACE) -> FacebookBusinessConnection:
    with sessions() as db:
        return db.scalar(select(FacebookBusinessConnection).where(FacebookBusinessConnection.workspace_id == workspace))


def do_refresh(sessions, db_url, graph, trigger="manual", **kw) -> lead_forms.FormsRefresh:
    with sessions() as db:
        out = lead_forms.refresh(db, settings_for(db_url), DEV_WORKSPACE, trigger=trigger, client_factory=factory_for(graph), **kw)
        db.commit()
    return out


# --------------------------------------------------------------------------------------------- refresh
def test_refresh_adds_new_forms_keeps_known_ones_and_never_removes(sessions, db_url, graph):
    seed(sessions, forms=[{"id": FORM_A, "name": "Old name", "tasks": []}, {"id": FORM_C, "name": "Retired", "tasks": []}])
    out = do_refresh(sessions, db_url, graph)
    assert out.status == "refreshed" and out.added == [FORM_B] and out.total == 3 and not out.partial, out.error
    forms = {f["id"]: f for f in business_row(sessions).forms}
    assert forms[FORM_A]["name"] == "Loan enquiry" and "discoveredAt" not in forms[FORM_A]
    assert forms[FORM_B]["source"] == "manual" and forms[FORM_B]["discoveredAt"]
    assert forms[FORM_C]["missingSince"]                     # kept, marked, never removed
    graph.forms.append({"id": FORM_C, "name": "Retired", "status": "ACTIVE"})
    do_refresh(sessions, db_url, graph)
    assert "missingSince" not in {f["id"]: f for f in business_row(sessions).forms}[FORM_C]
    assert {r.method for r in graph.requests} == {"GET"}     # read-only towards Meta
    sync_state = business_row(sessions).forms_sync
    assert sync_state["error"] is None and sync_state["refreshedAt"] and sync_state["trigger"] == "manual"


def test_refresh_follows_pagination_and_reports_a_partial_read(sessions, db_url, graph, monkeypatch):
    seed(sessions, forms=[{"id": FORM_C, "name": "Retired", "tasks": []}])
    graph.forms = [{"id": f"72000000000{i:05d}", "name": f"Form {i}", "status": "ACTIVE"} for i in range(5)]
    graph.per_page = 2
    out = do_refresh(sessions, db_url, graph)
    assert out.status == "refreshed" and len(out.added) == 5 and graph.paths.count(f"{PAGE}/leadgen_forms") == 3
    assert {r.url.params.get("after") for r in graph.requests} == {None, "2", "4"}

    monkeypatch.setattr(lead_forms, "MAX_PAGES", 2)
    graph.forms.append({"id": "7200000000099999", "name": "Late", "status": "ACTIVE"})
    with sessions() as db:
        row = db.scalar(select(FacebookBusinessConnection))
        row.forms = [f for f in row.forms if f["id"] != FORM_C] + [{"id": FORM_C, "name": "Retired", "tasks": []}]
        row.forms_sync = {}
        db.commit()
    out = do_refresh(sessions, db_url, graph)
    assert out.partial and out.error == "pagination_incomplete"
    forms = {f["id"]: f for f in business_row(sessions).forms}
    assert "missingSince" not in forms[FORM_C]               # an incomplete read never marks anything missing
    assert business_row(sessions).forms_sync["partial"] is True


def test_refresh_is_rate_limited_and_records_errors(sessions, db_url, graph):
    seed(sessions)
    do_refresh(sessions, db_url, graph)
    before = len(graph.requests)
    assert do_refresh(sessions, db_url, graph, min_interval=lead_forms.MANUAL_INTERVAL).status == "throttled"
    assert len(graph.requests) == before                     # no Meta call when throttled
    later = utcnow() + timedelta(minutes=2)
    graph.form_error = {"code": 200, "message": "Requires leads_retrieval permission"}
    out = do_refresh(sessions, db_url, graph, min_interval=lead_forms.MANUAL_INTERVAL, now=later)
    assert out.status == "error" and out.error == "permission_missing"
    graph.form_error = {"code": 2, "message": "Service temporarily unavailable"}
    assert do_refresh(sessions, db_url, graph, now=later + timedelta(minutes=2)).error == "meta_error"
    row = business_row(sessions)
    assert row.forms_sync["error"] == "meta_error" and {f["id"] for f in row.forms} == {FORM_A, FORM_B}  # known forms kept


def test_refresh_without_the_lead_permission_or_page_token_never_calls_meta(sessions, db_url, graph):
    seed(sessions, page_scopes=())
    assert do_refresh(sessions, db_url, graph).error == "permission_missing"
    with sessions() as db:
        db.execute(FacebookBusinessConnection.__table__.update().values(scopes=["ads_read"]))
        db.commit()
    assert do_refresh(sessions, db_url, graph).error == "permission_missing"
    assert graph.requests == []
    with pytest.raises(ValueError):
        do_refresh(sessions, db_url, graph, trigger="anything")


def test_refresh_touches_only_its_own_workspace(sessions, db_url, graph, connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=OTHER_WS, name="Other Co", plan="Starter", timezone="UTC", currency="USD", reporting_start=date(2024, 10, 1),
                        reporting_end=date(2024, 10, 31), reporting_label="Oct 2024", baseline_start=date(2024, 9, 1),
                        baseline_end=date(2024, 9, 30), baseline_label="Sep 2024", last_synced_label="never"))
        s.commit()
    seed(sessions)
    seed(sessions, workspace=OTHER_WS, page_id="5550000000000099", forms=[{"id": "7300000000000001", "name": "Theirs", "tasks": []}],
         business_id="87002", ad_account="2")
    do_refresh(sessions, db_url, graph)
    other = business_row(sessions, OTHER_WS)
    assert other.forms == [{"id": "7300000000000001", "name": "Theirs", "tasks": []}] and other.forms_sync == {}
    assert all(PAGE in p for p in graph.paths)


# ------------------------------------------------------------------------------------------------ sync
def run_sync(sessions, db_url, graph) -> dict:
    settings = settings_for(db_url, meta_ads_access_token="EAABlfsynctesttoken1234567890")
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        client = MetaAdsClient(settings, transport=httpx.MockTransport(graph), sleep=lambda _s: None)
        with client:
            counts = sync.run_meta_sync(db, settings, client, page_client_factory=factory_for(graph))
        db.commit()
    return counts


def stored_leads(sessions) -> dict[str, AdsLead]:
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        return {row.meta_lead_id: row for row in db.scalars(select(AdsLead))}


def ad_lead_count(sessions) -> int:
    """The stored-ad filter every ad-lead KPI uses (X-3)."""
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        return db.scalar(select(func.count()).select_from(AdsLead).where(AdsLead.ad_id.in_(select(AdsMetaAd.ad_id))))


def test_sync_finds_new_forms_and_assigns_every_meta_attributed_lead_without_the_insights_cap(sessions, db_url, graph):
    seed(sessions)
    graph.insight_leads = 1                                   # insights report 1 lead; Meta attributes 2 to the campaign
    counts = run_sync(sessions, db_url, graph)
    assert counts["leadForms"]["added"] == 1 and counts["leadForms"]["total"] == 2
    assert f"{FORM_B}/leads" in graph.paths and f"{FORM_A}/leads" in graph.paths
    rows = stored_leads(sessions)
    assert set(rows) == {"9100001", "9100002", "9100003", "9100004"}   # every real lead is stored
    assert rows["9100001"].ad_id == "6200000000000001"                 # Meta's own lead object names the campaign
    assert rows["9100002"].ad_id == "6200000000000001"                 # ADS-LEADS-CAP: beyond the lagging insights count, still assigned
    assert rows["9100003"].ad_id is None and rows["9100004"].ad_id is None
    assert rows["9100004"].form_id == FORM_B and counts["unattributedLeads"] == 2 and counts["newLeads"] == 4
    assert rows["9100002"].meta_campaign_id == "6100000000000001" and rows["9100003"].meta_campaign_id == "6100000000000999"  # Meta's fields, as given
    assert {r.method for r in graph.requests} == {"GET"}
    assert ad_lead_count(sessions) == 2                                # every Meta-attributed lead; insights (1) stays a separate count
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        status = lead_forms.status_out(db, db.scalar(select(FacebookBusinessConnection)))
    assert status["stored_leads"] == 4 and status["unattributed_leads"] == 2 and status["total"] == 2


def test_a_zero_insight_campaign_still_gets_its_meta_attributed_leads(sessions, db_url, graph):
    seed(sessions)
    graph.insight_leads = 0                                   # insights say 0 (or are late)
    counts = run_sync(sessions, db_url, graph)
    assert len(stored_leads(sessions)) == 4 and counts["unattributedLeads"] == 2
    assert ad_lead_count(sessions) == 2                       # ADS-LEADS-CAP: lagging insights no longer hide real, Meta-attributed leads


def test_a_repeated_sync_is_idempotent_and_leaves_stored_leads_as_they_are(sessions, db_url, graph):
    seed(sessions)
    graph.insight_leads = 1
    run_sync(sessions, db_url, graph)
    before = {k: (v.ad_id, v.form_id) for k, v in stored_leads(sessions).items()}
    again = run_sync(sessions, db_url, graph)
    assert again["newLeads"] == 0 and again["leadForms"]["added"] == 0 and again["unattributedLeads"] == 0
    assert {k: (v.ad_id, v.form_id) for k, v in stored_leads(sessions).items()} == before
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        assert db.scalar(select(func.count()).select_from(AdsLead)) == 4


def test_a_new_lead_meta_attributes_to_a_stored_ad_outside_this_pull_gets_that_ad(sessions, db_url, graph):
    seed(sessions)
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        db.add(AdsMetaAd(ad_id="6200000000000999", campaign_id="6100000000000999", ad_name="Paused ad", last_seen_at=utcnow()))
        db.commit()
    counts = run_sync(sessions, db_url, graph)
    assert stored_leads(sessions)["9100003"].ad_id == "6200000000000999"   # Meta's own ad id, an ad NADIA has stored
    assert stored_leads(sessions)["9100002"].ad_id == "6200000000000001"   # a pulled ad gets every lead Meta attributes to it
    assert counts["unattributedLeads"] == 1


def test_leads_are_stored_when_meta_returns_no_campaign_or_ad_and_stored_ads_are_untouched(sessions, db_url, graph):
    seed(sessions)
    seen_at = utcnow() - timedelta(days=3)
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        db.add(AdsMetaAd(ad_id="6200000000000777", campaign_id="6100000000000777", ad_name="Earlier ad", last_seen_at=seen_at))
        db.commit()
    graph.no_campaigns = True
    counts = run_sync(sessions, db_url, graph)
    assert counts["ads"] == 0 and counts["adsEmptyPull"] is True and counts["newLeads"] == 4 and counts["unattributedLeads"] == 4
    rows = stored_leads(sessions)
    assert set(rows) == {"9100001", "9100002", "9100003", "9100004"} and all(r.ad_id is None for r in rows.values())
    assert ad_lead_count(sessions) == 0
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        ad = db.scalar(select(AdsMetaAd).where(AdsMetaAd.ad_id == "6200000000000777"))
        assert ad.last_seen_at == seen_at and ad.ad_name == "Earlier ad"          # an empty pull overwrites no stored ad
    again = run_sync(sessions, db_url, graph)
    assert again["newLeads"] == 0 and len(stored_leads(sessions)) == 4          # no duplicate on a repeated run
    assert {r.method for r in graph.requests} == {"GET"}


def test_a_sync_never_touches_what_people_entered_on_a_lead(sessions, db_url, graph):
    seed(sessions)
    graph.insight_leads = 1
    run_sync(sessions, db_url, graph)
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        db.add(TeamMember(id="usr-lf3-caller", workspace_id=DEV_WORKSPACE, name="Synthetic Caller", email="lf3.caller@eko.example",
                          role="Caller", access="Editor", status="active", last_active_label="now"))
        db.flush()
        for lead_id in ("9100001", "9100002"):                    # one assigned to a pulled ad, one stored without an ad
            row = db.scalar(select(AdsLead).where(AdsLead.meta_lead_id == lead_id))
            row.notes, row.status, row.assignee_member_id, row.workflow_version = f"Called {lead_id}", "contacted", "usr-lf3-caller", 3
        db.commit()
    assert stored_leads(sessions)["9100002"].ad_id == "6200000000000001"  # assigned on the first sync (no insights cap)
    graph.insight_leads = 2                                       # insights catch up: nothing changes for staff fields
    run_sync(sessions, db_url, graph)
    rows = stored_leads(sessions)
    for lead_id in ("9100001", "9100002"):
        r = rows[lead_id]
        assert (r.notes, r.status, r.assignee_member_id, r.workflow_version) == (f"Called {lead_id}", "contacted", "usr-lf3-caller", 3)
    assert rows["9100002"].ad_id == "6200000000000001" and ad_lead_count(sessions) == 2


def test_a_form_whose_leads_cannot_be_read_keeps_its_stored_leads(sessions, db_url, graph):
    seed(sessions)
    run_sync(sessions, db_url, graph)
    real = graph.__call__

    def failing(request):
        if FakeGraph.path(request) == f"{FORM_B}/leads":
            return httpx.Response(400, json={"error": {"code": 2, "message": "temporary"}})
        return real(request)

    graph.__class__ = type("Failing", (FakeGraph,), {"__call__": lambda self, r: failing(r)})
    counts = run_sync(sessions, db_url, graph)
    assert counts["failedLeadForms"] == 1 and stored_leads(sessions)["9100004"].form_id == FORM_B


# --------------------------------------------------------------------------------------------- webhooks
def leadgen(sessions, leadgen_id: str, form_id: str) -> str:
    value = {"leadgen_id": leadgen_id, "page_id": PAGE, "form_id": form_id, "created_time": 1764835200}
    body = json.dumps({"object": "page", "entry": [{"id": PAGE, "time": 1764835200, "changes": [{"field": "leadgen", "value": value}]}]}).encode()
    with sessions() as db:
        [event_id] = intake.accept(db, source="facebook", app_id="1", drafts=intake.parse_body(body), now=utcnow())
        db.commit()
    return event_id


def execute(sessions, db_url, graph, event_id: str) -> str:
    return processing.execute_event(sessions, settings_for(db_url), event_id, clients={"meta_ads": factory_for(graph)})


def event(sessions, event_id: str) -> MetaWebhookEvent:
    with sessions() as db:
        return db.get(MetaWebhookEvent, event_id)


def organic(leadgen_id: str, form_id: str) -> dict:
    return {**lead(leadgen_id), "form_id": form_id, "is_organic": True}


def test_a_lead_for_a_form_created_outside_nadia_is_processed_after_discovery(sessions, db_url, graph):
    seed(sessions)
    graph.webhook_leads["9200001"] = organic("9200001", FORM_B)
    event_id = leadgen(sessions, "9200001", FORM_B)
    assert execute(sessions, db_url, graph, event_id) == "processed"
    assert graph.paths.index(f"{PAGE}/leadgen_forms") < graph.paths.index("9200001")
    assert stored_leads(sessions)["9200001"].form_id == FORM_B
    assert FORM_B in {f["id"] for f in business_row(sessions).forms} and business_row(sessions).forms_sync["trigger"] == "webhook"


def test_a_lead_for_a_still_unknown_form_waits_without_reading_the_lead_and_is_requeued_on_discovery(sessions, db_url, graph):
    seed(sessions)
    graph.forms = [f for f in graph.forms if f["id"] != FORM_B]
    graph.webhook_leads["9200002"] = organic("9200002", FORM_B)
    event_id = leadgen(sessions, "9200002", FORM_B)
    assert execute(sessions, db_url, graph, event_id) == "retrying"
    pending = event(sessions, event_id)
    assert pending.result_code == lead_forms.PENDING_CODE and "9200002" not in graph.paths   # no lead answers read
    assert "9200002" not in stored_leads(sessions)
    assert business_row(sessions).forms_sync["attemptedAt"]                                  # survived the retry rollback

    # A second notification within 10 minutes does not ask Meta again.
    calls = len(graph.requests)
    other_id = leadgen(sessions, "9200003", FORM_B)
    assert execute(sessions, db_url, graph, other_id) == "retrying" and len(graph.requests) == calls

    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        assert lead_forms.status_out(db, db.scalar(select(FacebookBusinessConnection)))["pending_lead_events"] == 2

    # The form appears; a later refresh puts exactly the waiting events back in the queue.
    graph.forms.append({"id": FORM_B, "name": "Made in Ads Manager", "status": "ACTIVE"})
    with sessions() as db:  # the 10-minute webhook window has passed
        row = db.scalar(select(FacebookBusinessConnection))
        row.forms_sync = {**row.forms_sync, "attemptedAt": (utcnow() - timedelta(minutes=11)).isoformat(timespec="seconds")}
        db.commit()
    out = do_refresh(sessions, db_url, graph)
    assert out.added == [FORM_B] and out.requeued == 2
    again = event(sessions, event_id)
    assert again.status == "retrying" and again.attempts == 0 and again.next_attempt_at is not None
    assert execute(sessions, db_url, graph, event_id) == "processed"
    assert "9200002" in stored_leads(sessions)


def test_pending_events_hold_identifiers_only(sessions, db_url, graph):
    seed(sessions)
    graph.forms = graph.forms[:1]
    event_id = leadgen(sessions, "9200004", FORM_B)
    execute(sessions, db_url, graph, event_id)
    payload = event(sessions, event_id).payload
    assert set(payload) <= {"leadgen_id", "page_id", "form_id", "ad_id", "adgroup_id", "created_time"}


def test_a_lead_for_a_page_other_than_the_selected_one_is_rejected(sessions, db_url, graph):
    seed(sessions)
    value = {"leadgen_id": "9200005", "page_id": "5550000000000777", "form_id": FORM_B, "created_time": 1764835200}
    body = json.dumps({"object": "page", "entry": [{"id": "5550000000000777", "time": 1, "changes": [{"field": "leadgen", "value": value}]}]}).encode()
    with sessions() as db:
        [event_id] = intake.accept(db, source="facebook", app_id="1", drafts=intake.parse_body(body), now=utcnow())
        db.commit()
    assert execute(sessions, db_url, graph, event_id) == "ignored"
    assert event(sessions, event_id).result_code == "page_not_selected" and graph.requests == []


# ------------------------------------------------------------------------------------------------- API
@pytest.fixture
def app_client(connection, db_url, graph):
    from fastapi.testclient import TestClient

    from app.main import create_app

    from .conftest import sign_in

    app = create_app(settings_for(db_url))
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    app.state.lead_forms_meta_transport = httpx.MockTransport(graph)
    opened = []

    def _as(member_id: str, access: str | None = None):
        if access is not None:
            from app.models import TeamMember, User
            from app.services.auth import hash_password

            from .conftest import TEST_PASSWORD

            with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
                user = User(id=f"usr_test_{member_id}", email=f"{member_id}@eko.example", name=f"Test {access}",
                            password_hash=hash_password(TEST_PASSWORD))
                s.add(user)
                s.flush()
                s.add(TeamMember(id=member_id, workspace_id=DEV_WORKSPACE, user_id=user.id, name=user.name, email=user.email, role="Analyst",
                                 access=access, status="active", last_active_label="Active now", position=97))
                s.commit()
        client = TestClient(app, follow_redirects=False)
        client.__enter__()
        opened.append(client)
        return sign_in(app, client, connection, user_id=f"usr_test_{member_id}")

    yield _as
    for c in opened:
        c.__exit__(None, None, None)


def test_only_admins_can_refresh_and_the_card_shows_the_forms_state(sessions, app_client, graph):
    seed(sessions)
    owner = app_client("usr-mansi")
    r = owner.post(api("/facebook/business/forms/refresh"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["formsStatus"]["total"] == 2 and body["formsStatus"]["lastTrigger"] == "manual" and body["formsStatus"]["lastError"] is None
    assert {f["id"] for f in body["forms"]} == {FORM_A, FORM_B}
    assert owner.post(api("/facebook/business/forms/refresh")).status_code == 200     # throttled: no second Meta call
    assert [p for p in graph.paths if p.endswith("leadgen_forms")] == [f"{PAGE}/leadgen_forms"]

    admin = app_client("usr-lfadmin", access="Admin")
    assert admin.post(api("/facebook/business/forms/refresh")).status_code == 200
    viewer = app_client("usr-lfviewer", access="Viewer")
    assert viewer.post(api("/facebook/business/forms/refresh")).status_code == 403
    editor = app_client("usr-lfeditor", access="Editor")
    assert editor.post(api("/facebook/business/forms/refresh")).status_code == 403
    assert "formsStatus" in viewer.get(api("/facebook/status")).json()["business"]      # everyone sees the state


def test_a_demonstration_workspace_never_reads_forms_from_meta(sessions, db_url, app_client, graph):
    seed(sessions)
    with sessions() as db:
        db.get(Workspace, DEV_WORKSPACE).is_demo = True
        db.commit()
    assert do_refresh(sessions, db_url, graph).error == "demo_workspace"
    r = app_client("usr-mansi").post(api("/facebook/business/forms/refresh"))
    assert r.status_code in (403, 409) and graph.requests == []


# ---------------------------------------------------------------------------------------------- ADS-LEADS-CAP
def test_the_five_lead_counts_stay_separate(sessions, db_url, graph):
    seed(sessions)
    graph.insight_leads = 1
    run_sync(sessions, db_url, graph)
    rows = stored_leads(sessions)
    assert rows["9100001"].meta_ad_id == "6200000000000001" and rows["9100003"].meta_ad_id == "6200000000000999"
    assert rows["9100004"].meta_ad_id is None                     # Meta named no ad: nothing is inferred
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        status = lead_forms.status_out(db, db.scalar(select(FacebookBusinessConnection)))
    assert status["insights_leads"] == 1                          # Meta's insights count, unchanged and shown apart
    assert status["stored_leads"] == 4
    assert status["verified_attributed_leads"] == 3               # 9100001-3: Meta's lead object names the ad/campaign
    assert status["unattributed_leads"] == 2                      # not linked to a stored ad (9100003's ad is not stored)
    assert status["unique_people"] + status["leads_without_mobile"] == 4  # every lead is either a person or not de-duplicable


def test_a_stored_unlinked_lead_is_relinked_when_meta_names_a_stored_ad(sessions, db_url, graph):
    seed(sessions)
    run_sync(sessions, db_url, graph)
    assert stored_leads(sessions)["9100003"].ad_id is None        # its ad is not stored yet
    with sessions() as db:
        bind_workspace(db, DEV_WORKSPACE)
        row = db.scalar(select(AdsLead).where(AdsLead.meta_lead_id == "9100003"))
        row.notes, row.status = "Called once", "contacted"
        db.add(AdsMetaAd(ad_id="6200000000000999", campaign_id="6100000000000999", ad_name="Paused ad", last_seen_at=utcnow()))
        db.commit()
    counts = run_sync(sessions, db_url, graph)
    row = stored_leads(sessions)["9100003"]
    assert row.ad_id == "6200000000000999" and counts["relinkedLeads"] == 1   # Meta's own ad id, now a stored ad
    assert (row.notes, row.status) == ("Called once", "contacted")            # staff fields untouched
    assert stored_leads(sessions)["9100004"].ad_id is None                    # no Meta ad id: never linked by a guess


def test_a_campaign_with_one_ad_does_not_attract_leads_meta_did_not_attribute(sessions, db_url, graph):
    seed(sessions)
    graph.insight_leads = 5                                       # insights claim more leads than Meta attributes
    run_sync(sessions, db_url, graph)
    rows = stored_leads(sessions)
    assert rows["9100004"].ad_id is None                          # an unattributed lead never fills the campaign's count
    assert ad_lead_count(sessions) == 2
