"""Unit 5 — advertising safety and provider reconciliation (P0-1, P0-2, P0-3, P0-9, X-13, ADS-R).

Provider-backed pause / resume, the durable operation journal (idempotency, uniqueness, unknown outcomes never resent),
reconciliation (read-only, conservative) and manual resolution, account eligibility and the D-11 spending policy, the
objective compatibility matrix, special ad categories (D-12 pending), campaigns managed by Meta, duplication as local
drafts, and secret / PII protection. Meta is always the simulated Graph API (``httpx.MockTransport``); every value is
synthetic. The demo-workspace families are in ``tests/test_demo_provider_mutations.py``.
"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.tenancy import bind_workspace
from app.models import ActivityEvent, AdsOperation, AdsStudioDraft, Campaign, Notification, Workspace
from app.services.ads import controls, operations
from app.services.ads.studio import compatibility, rules as studio_rules, special_categories
from app.services.ads.studio.meta import MetaConfig, MetaStudioClient, ReadOnlyViolation
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api, make_settings
from .test_ads_studio_api import LIVE, declare, make_draft, reference, set_limit, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import PNG, TOKEN, FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture(autouse=True)
def _reconcile_settings(db_url):
    RECONCILE_SETTINGS["settings"] = make_settings(db_url, **LIVE)


# ------------------------------------------------------------------------------------------------ fake Meta
def _path(request: httpx.Request) -> str:
    return request.url.path.split("/", 2)[2]


class Scripted(FakeMeta):
    """FakeMeta plus scripted outcomes: ``timeout`` / ``reject`` for a (method, path), and lookup rows for edges."""

    def __init__(self, *, timeout=(), reject=(), lookups=None, read_timeout=(), **kw):
        super().__init__(**kw)
        self.timeout, self.reject, self.read_timeout = set(timeout), set(reject), set(read_timeout)
        self.lookups = lookups or {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = _path(request), request.method
        body = json.loads(request.content) if request.headers.get("content-type", "").startswith("application/json") else None
        if (method, path) in self.timeout or (method, path) in self.read_timeout:
            self.requests.append((method, path, body, request))
            raise httpx.ReadTimeout("no answer")
        if (method, path) in self.reject:
            self.requests.append((method, path, body, request))
            return httpx.Response(400, json={"error": {"message": f"Invalid parameter (access_token={TOKEN})", "code": 100}})
        if method == "GET" and path in self.lookups:
            self.requests.append((method, path, body, request))
            return httpx.Response(200, json={"data": self.lookups[path]})
        return super().handle(request)


def posts(meta) -> list:
    return [(m, p, b) for m, p, b, _r in meta.requests if m == "POST"]


# ------------------------------------------------------------------------------------------------ helpers
def ready(client, **over) -> dict:
    """A dry-run draft that may be published: picture + special ad category declared (synthetic)."""
    d = make_draft(client, **over)
    assert client.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"}).status_code == 200
    declare(client, d["id"])
    return d


def published(client, meta=None, **over) -> dict:
    d = ready(client, **over)
    r = client.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 200 and r.json()["status"] == "built", r.text
    return r.json()


def running(client, meta=None, budget=400, **over) -> dict:
    d = published(client, meta, **over)
    set_limit(client, 1000)
    r = client.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": budget})
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    return r.json()


def delivery(client, draft_id: str, status: str, *, budget=None, key=None):
    body = {"status": status, **({"confirmDailyBudget": budget} if budget is not None else {})}
    return client.post(api(f"/ads/studio/drafts/{draft_id}/delivery"), json=body, headers={"Idempotency-Key": key} if key else {})


@contextmanager
def bound(connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        yield s


def op_rows(connection, draft_id: str) -> list[AdsOperation]:
    with bound(connection) as s:
        return list(s.scalars(select(AdsOperation).where(AdsOperation.draft_id == draft_id).order_by(AdsOperation.attempt_started_at)))


# ======================================================================================= P0-1 controls
def test_provider_backed_pause_and_resume_change_status_only_after_meta_confirms(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta)
    assert d["canPause"] is True and d["canResume"] is False
    meta.requests.clear()
    paused = delivery(admin, d["id"], "paused")
    assert paused.status_code == 200, paused.text
    out = paused.json()
    assert out["status"] == "built" and out["operation"]["state"] == "confirmed" and out["operation"]["operation"] == "pause"
    assert posts(meta) == [("POST", "id_campaigns", {"status": "PAUSED"})]  # the parent campaign stops all spending
    objects = out["providerState"]["objects"]
    assert objects["campaign"]["status"] == "PAUSED" and out["providerState"]["source"] == "read_back"
    assert out["canResume"] is True and out["canPause"] is False
    # Resuming spends money: the daily budget must be confirmed, and eligibility is re-checked.
    assert delivery(admin, d["id"], "active").status_code == 422
    meta.requests.clear()
    resumed = delivery(admin, d["id"], "active", budget=400)
    assert resumed.status_code == 200 and resumed.json()["status"] == "active" and resumed.json()["operation"]["operation"] == "resume"
    assert [p for _m, p, _b in posts(meta)] == ["id_campaigns", "id_adsets", "id_ads"]
    assert meta.requests[0][:2] == ("GET", "act_42")  # current eligibility read before any write


def test_provider_rejection_leaves_the_local_status_unchanged(studio, reference, live_dev_workspace, connection):
    admin = studio("usr-rahul", meta=FakeMeta(), **LIVE)
    d = running(admin)
    meta = Scripted(reject={("POST", "id_campaigns")})  # from now on Meta refuses the campaign write
    admin.app.state.ads_studio_meta_transport = meta.transport
    r = delivery(admin, d["id"], "paused")
    assert r.status_code == 502 and r.json()["error"]["code"] == "meta_error"
    assert TOKEN not in r.text and "access_token=REDACTED" in r.text
    again = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert again["status"] == "active" and again["operation"]["state"] == "rejected" and again["operation"]["errorClass"] == "provider_rejected"


def test_a_timeout_after_a_status_write_is_unknown_never_resent_and_blocks_everything(studio, reference, live_dev_workspace, connection):
    meta = Scripted(timeout={("POST", "id_adsets")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "unresolved" and out["operation"]["state"] == "unknown" and out["canResolve"] is True
    assert "will not resend" in out["error"]
    sent = len(meta.requests)
    # Nothing else is sent for this ad: no retry, no pause, no budget change, no second activation.
    assert admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).json()["error"]["code"] == "operation_unresolved"
    assert delivery(admin, d["id"], "paused").json()["error"]["code"] == "operation_unresolved"
    assert admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"name": "x"}).status_code == 409
    assert len(meta.requests) == sent
    # The ads managers were told once (core notifications), without any token.
    with bound(connection) as s:
        rows = list(s.scalars(select(Notification).where(Notification.event_type == "ads.operation_unresolved")))
        assert rows and {r.recipient_member_id for r in rows} >= {"usr-mansi", "usr-rahul"}
        assert all(TOKEN not in (r.body + r.title) for r in rows)


def test_repeated_identical_requests_send_once_and_a_reused_key_is_refused(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta)
    meta.requests.clear()
    first = delivery(admin, d["id"], "paused", key="click-synthetic-1")
    second = delivery(admin, d["id"], "paused", key="click-synthetic-1")  # a double click / retried request
    assert first.status_code == second.status_code == 200
    assert first.json()["operation"]["id"] == second.json()["operation"]["id"]
    assert len(posts(meta)) == 1
    reused = delivery(admin, d["id"], "active", budget=400, key="click-synthetic-1")  # same key, different request
    assert reused.status_code == 422 and reused.json()["error"]["code"] == "idempotency_key_reused", (reused.json().get("operation"), reused.json().get("status"))
    assert len(posts(meta)) == 1


def test_an_open_operation_refuses_a_second_change_for_the_same_ad(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta)
    with bound(connection) as s:  # another request has recorded its intent and is sending right now
        s.add(AdsOperation(id="aop_inflight0001", workspace_id=DEV_WORKSPACE, draft_id=d["id"], target_key=f"draft:{d['id']}",
                           operation="pause", state="pending", idempotency_key="other-request", request_fingerprint="x" * 64,
                           lease_expires_at=utcnow() + timedelta(minutes=5)))
        s.commit()
    meta.requests.clear()
    r = delivery(admin, d["id"], "paused")
    assert r.status_code == 409 and r.json()["error"]["code"] == "operation_in_progress" and not meta.requests


def test_credential_rotation_between_recording_and_sending_sends_nothing(studio, reference, live_dev_workspace, connection, monkeypatch):
    """X-5 fencing for advertising writes: a credential replaced after the intent was recorded is never used for it."""
    from cryptography.fernet import Fernet

    from app.models.facebook_business import FacebookBusinessConnection
    from app.services.instagram.crypto import TokenCipher

    key = Fernet.generate_key().decode()
    encrypted, version = TokenCipher(key, 1).encrypt("SYNTHETIC-BUSINESS-TOKEN")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(FacebookBusinessConnection(workspace_id=DEV_WORKSPACE, business_id="80012", token_ciphertext=encrypted, token_key_version=version,
                                         token_type="system_user", status="connected", scopes=["ads_management", "ads_read"],
                                         granular_scopes={}, pages=[], ad_accounts=[{"id": "42", "tasks": ["ADVERTISE"]}], forms=[], page_id="1010", ad_account_id="42"))
        s.commit()

    real_begin = operations.begin

    def begin_then_reconnect(*a, **kw):
        out = real_begin(*a, **kw)  # the intent is recorded with the current generation …
        with Session(bind=connection, join_transaction_mode="create_savepoint") as s:  # … then a reconnect lands before sending
            s.execute(text("UPDATE facebook_business_connections SET credential_generation = credential_generation + 1 "
                           "WHERE workspace_id = :w"), {"w": DEV_WORKSPACE})
            s.commit()
        return out

    monkeypatch.setattr(operations, "begin", begin_then_reconnect)
    meta = FakeMeta()
    owner = studio(meta=meta, meta_ads_pixel_id="pixel_1", instagram_token_encryption_key=key, instagram_app_id="1234567890",
                   instagram_app_secret="synthetic-instagram-app-secret", instagram_graph_api_version="v26.0",
                   instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback")
    d = ready(owner, platform="facebook")
    r = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "credential_changed", r.text
    assert not posts(meta)
    rows = op_rows(connection, d["id"])
    assert [(o.state, o.error_class) for o in rows] == [("rejected", "credential_changed")]
    assert owner.get(api(f"/ads/studio/drafts/{d['id']}")).json()["mode"] == "dry_run"  # nothing was created: retry is safe


def test_unauthorized_members_cannot_change_resolve_or_configure(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta)
    editor = studio("usr-ananya", meta=meta, **LIVE)
    meta.requests.clear()
    assert delivery(editor, d["id"], "paused").status_code == 403
    assert editor.post(api(f"/ads/studio/drafts/{d['id']}/special-ad-category"),
                       json={"categories": ["NONE"], "statement": "synthetic statement", "confirm": True}).status_code == 403
    assert editor.put(api("/ads/studio/spending-policy"), json={"maxDailyBudget": 5, "confirm": True}).status_code == 403
    op_id = d["operation"]["id"]
    assert editor.post(api(f"/ads/studio/operations/{op_id}/reconcile")).status_code == 403
    assert editor.post(api(f"/ads/studio/operations/{op_id}/resolve"),
                       json={"outcome": "applied", "statement": "synthetic statement", "confirm": True}).status_code == 403
    assert editor.post(api(f"/campaigns/cmp-none/meta-status"), json={"status": "paused"}).status_code == 403
    assert not posts(meta)
    # Reading the journal and eligibility is allowed (no secrets in it).
    assert editor.get(api(f"/ads/studio/operations?draftId={d['id']}")).status_code == 200


def test_another_workspaces_drafts_and_operations_do_not_exist(studio, reference, live_dev_workspace, connection):
    from app.models import Workspace

    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    other = "ws-u5-other"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=other, name="Other", plan="Starter", timezone="UTC", currency="INR", is_demo=False, reporting_start=date(2026, 11, 1),
                        reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1),
                        baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        s.flush()
        bind_workspace(s, other)
        s.add(AdsStudioDraft(id="ads_ffff0000aaaa1111", workspace_id=other, platform="facebook", brief={}, copy={}, targeting={"daily_budget": 1},
                             mode="live", status="active", guardrails={}, payload={}, meta_ids={"campaign_id": "1", "ad_set_id": "2", "ad_id": "3"},
                             result={}))
        s.flush()
        s.add(AdsOperation(id="aop_otherws00001", workspace_id=other, draft_id="ads_ffff0000aaaa1111", target_key="draft:ads_ffff0000aaaa1111",
                           operation="pause", state="unknown", idempotency_key="k", request_fingerprint="x" * 64))
        s.commit()
    assert delivery(admin, "ads_ffff0000aaaa1111", "paused").status_code == 404
    assert admin.get(api("/ads/studio/operations/aop_otherws00001")).status_code == 404
    assert admin.post(api("/ads/studio/operations/aop_otherws00001/resolve"),
                      json={"outcome": "applied", "statement": "synthetic statement", "confirm": True}).status_code == 404
    assert all(o["id"] != "aop_otherws00001" for o in admin.get(api("/ads/studio/operations")).json())
    assert admin.get(api("/ads/studio/drafts?metaAdId=3")).json() == []  # P1-6 lookup is tenant-filtered too
    assert not meta.requests


# ======================================================================================= P0-1 campaigns
def test_an_ad_linked_campaign_changes_status_only_through_meta(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    camp = admin.post(api("/campaigns"), json={"name": "Synthetic Meta campaign", "objective": "Lead Generation", "platform": "facebook",
                                                "status": "draft", "startDate": "2026-12-20", "endDate": "2026-12-30"})
    assert camp.status_code == 201, camp.text
    cid = camp.json()["id"]
    d = running(admin, meta, campaignId=cid)
    c = admin.get(api(f"/campaigns/{cid}")).json()
    assert c["status"] == "active" and c["meta"]["managedByMeta"] is True and c["meta"]["configuredStatus"] == "ACTIVE"
    # A local status change would claim something Meta never did: refused.
    local = admin.patch(api(f"/campaigns/{cid}"), json={"status": "paused"})
    assert local.status_code == 409 and local.json()["error"]["code"] == "managed_by_meta"
    meta.requests.clear()
    paused = admin.post(api(f"/campaigns/{cid}/meta-status"), json={"status": "paused"}, headers={"Idempotency-Key": "camp-pause-1"})
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused" and paused.json()["meta"]["configuredStatus"] == "PAUSED"
    assert posts(meta) == [("POST", "id_campaigns", {"status": "PAUSED"})]
    assert admin.post(api(f"/campaigns/{cid}/meta-status"), json={"status": "active"}).status_code == 422  # budget not confirmed
    resumed = admin.post(api(f"/campaigns/{cid}/meta-status"), json={"status": "active", "confirmDailyBudget": 400})
    assert resumed.status_code == 200 and resumed.json()["status"] == "active"
    assert d["campaignId"] == cid


def test_duplication_creates_local_drafts_only_without_meta_ids(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    camp = admin.post(api("/campaigns"), json={"name": "Synthetic source", "objective": "Lead Generation", "platform": "facebook",
                                                "status": "draft", "startDate": "2026-12-20", "endDate": "2026-12-30"}).json()
    src = running(admin, meta, campaignId=camp["id"])
    meta.requests.clear()
    copy = admin.post(api(f"/ads/studio/drafts/{src['id']}/duplicate"))
    assert copy.status_code == 201, copy.text
    c = copy.json()
    assert c["mode"] == "dry_run" and c["status"] == "built" and c["id"] != src["id"]
    assert not any(c["metaIds"].values()) and c["operation"] is None and c["hasImage"] is True
    assert c["specialAdCategory"]["status"] == "undeclared"  # a per-ad compliance decision is never copied
    dup_campaign = admin.post(api(f"/campaigns/{camp['id']}/duplicate"))
    assert dup_campaign.status_code == 201 and dup_campaign.json()["status"] == "draft" and "meta" not in dup_campaign.json()
    linked = admin.get(api(f"/ads/studio/drafts/{dup_campaign.json()['studioDraftId']}")).json()
    assert linked["mode"] == "dry_run" and not any(linked["metaIds"].values())
    assert meta.requests == []  # duplication never calls Meta


# ======================================================================================= P0-3 eligibility
@pytest.mark.parametrize("account,blocking", [
    ({"account_status": 2, "disable_reason": 1}, "account_status"),
    ({"account_status": 3}, "account_status"),        # unsettled payment
    ({"account_status": 9}, "account_status"),        # grace period
    ({"spend_cap": "50000", "amount_spent": "50000"}, "spend_cap"),
    ({"currency": "USD"}, "currency"),
    ({"account_status": None}, "account_status"),     # not returned → unknown, never healthy
    ({"currency": None}, "currency"),
])
def test_account_restrictions_block_spending(studio, reference, live_dev_workspace, account, blocking):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    meta.account.update(account)
    for k in [k for k, v in account.items() if v is None]:
        meta.account.pop(k)
    meta.requests.clear()
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_eligible"
    assert blocking in r.json()["error"]["details"]["eligibility"]["blocking"]
    assert not posts(meta)
    # Pausing is a safety action: never blocked by spending checks (nothing is running here, so it is refused as such).
    assert delivery(admin, d["id"], "paused").status_code == 409


def test_unavailable_health_data_is_unknown_and_blocks_spending(studio, reference, live_dev_workspace):
    meta = Scripted(read_timeout={("GET", "act_42")})
    admin = studio("usr-rahul", meta=FakeMeta(), **LIVE)
    d = published(admin)
    set_limit(admin, 1000)
    admin.app.state.ads_studio_meta_transport = meta.transport
    e = admin.get(api(f"/ads/studio/drafts/{d['id']}/eligibility"), params={"action": "activate"}).json()
    statuses = {c["key"]: c["status"] for c in e["checks"]}
    assert e["eligible"] is False and statuses["account_status"] == "unknown" and statuses["currency"] == "unknown"
    assert e["account"] is None  # nothing is shown as healthy
    assert admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).status_code == 409
    assert not posts(meta)


def test_the_spending_policy_is_configurable_and_never_invented(studio, live_dev_workspace, connection):
    admin = studio("usr-rahul", **LIVE)
    p = admin.get(api("/ads/studio/spending-policy")).json()
    assert p["configured"] is False and p["maxDailyBudget"] is None and "nothing can start spending" in p["message"]
    assert admin.put(api("/ads/studio/spending-policy"), json={"maxDailyBudget": 750}).status_code == 422  # no confirmation
    set_limit(admin, 750)
    got = admin.get(api("/ads/studio/spending-policy")).json()
    assert got["configured"] is True and got["maxDailyBudget"] == 750 and got["updatedBy"]
    assert set_limit(admin, None)["configured"] is False
    with bound(connection) as s:
        assert s.scalar(select(func.count()).select_from(ActivityEvent).where(ActivityEvent.title == "Advertising spending limit changed")) == 2


def test_the_ads_table_finds_the_draft_that_published_an_ad(studio, reference, live_dev_workspace):
    """P1-6: the Ads table looks up a row's Studio draft by its Meta ad id, regardless of how many drafts exist."""
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta)
    ad_id = d["metaIds"]["adId"]
    r = admin.get(api(f"/ads/studio/drafts?metaAdId={ad_id}"))
    assert r.status_code == 200, (ad_id, r.text)
    found = r.json()
    assert [x["id"] for x in found] == [d["id"]]
    assert admin.get(api("/ads/studio/drafts?metaAdId=999999999999")).json() == []
    assert admin.get(api("/ads/studio/drafts?metaAdId=not-an-id")).status_code == 422


def test_budget_increases_need_eligibility_and_stay_within_the_limit(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta, targeting={"dailyBudget": 400})
    set_limit(admin, 300)  # lowered after activation
    meta.requests.clear()
    down = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 250})  # a decrease: no spending check
    assert down.status_code == 200 and down.json()["dailyBudget"] == 250 and posts(meta) == [("POST", "id_adsets", {"daily_budget": 25000})]
    meta.requests.clear()
    # P1-6 (AC-P1-6b): an increase is refused unless the new amount is confirmed; nothing reaches Meta.
    for confirm in ({}, {"confirmDailyBudget": 299}):
        unconfirmed = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 300, **confirm})
        assert unconfirmed.status_code == 422 and "Confirm the new daily budget" in unconfirmed.json()["error"]["message"]
        assert unconfirmed.json()["error"]["details"] == {"dailyBudget": 300, "previousDailyBudget": 250} and not posts(meta)
    up = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 350, "confirmDailyBudget": 350})  # above the ₹300 limit
    assert up.status_code == 409 and up.json()["error"]["code"] == "not_eligible"
    assert "spending_policy" in up.json()["error"]["details"]["eligibility"]["blocking"] and not posts(meta)
    within = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 300, "confirmDailyBudget": 300})
    assert within.status_code == 200 and posts(meta) == [("POST", "id_adsets", {"daily_budget": 30000})]


# ======================================================================================= P0-9 / X-13
def test_invalid_and_unimplemented_combinations_are_refused_before_any_meta_call(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, meta_ads_access_token=TOKEN, meta_ads_publish_account_id="act_42", meta_ads_page_id="page_1")
    no_pixel = ready(admin)  # Leads → website without a pixel
    r = admin.post(api(f"/ads/studio/drafts/{no_pixel['id']}/publish"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_combination"
    assert r.json()["error"]["details"]["compatibility"]["status"] == "not_implemented"
    eng = ready(admin, brief={"objective": "engagement"})
    assert admin.post(api(f"/ads/studio/drafts/{eng['id']}/publish")).json()["error"]["code"] == "unsupported_combination"
    form = admin.get(api("/ads/studio/options")).json()
    assert any(c["objective"] == "traffic" and c["destination"] == "lead_form" and c["status"] == "unsupported" for c in form["compatibility"])
    assert meta.requests == []
    assert admin.get(api(f"/ads/studio/drafts/{no_pixel['id']}")).json()["canPublish"] is False


def test_the_matrix_per_objective():
    lead_form = compatibility.evaluate("leads", "lead_form", pixel_configured=False)
    assert (lead_form.meta_objective, lead_form.optimization_goal, lead_form.destination_type, lead_form.promoted_object) == \
        ("OUTCOME_LEADS", "LEAD_GENERATION", "ON_AD", "page")
    assert compatibility.evaluate("leads", "website", pixel_configured=True).optimization_goal == "OFFSITE_CONVERSIONS"
    assert compatibility.evaluate("leads", "website", pixel_configured=False).status == "not_implemented"
    assert compatibility.evaluate("traffic", "website", pixel_configured=True).optimization_goal == "LINK_CLICKS"
    assert compatibility.evaluate("awareness", "website", pixel_configured=False).optimization_goal == "REACH"
    assert compatibility.evaluate("traffic", "lead_form", pixel_configured=True).status == "unsupported"
    assert compatibility.evaluate("sales", "website", pixel_configured=True).status == "not_implemented"


def test_a_missing_compliance_decision_blocks_publication(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = make_draft(admin)
    admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert out["specialAdCategory"]["status"] == "undeclared" and "D-12" in out["specialAdCategory"]["note"] and out["canPublish"] is False
    assert out["payload"]["campaign"]["special_ad_categories"] == [] and out["payload"]["review"]["special_ad_category"]["status"] == "undeclared"
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "compliance_decision_required" and meta.requests == []
    # A declared restricted category enforces Meta's targeting restrictions (this draft narrows gender and uses PIN codes).
    fin = declare(admin, d["id"], categories=("FINANCIAL_PRODUCTS_SERVICES",))
    assert fin["payload"]["campaign"]["special_ad_categories"] == ["FINANCIAL_PRODUCTS_SERVICES"]
    assert fin["payload"]["campaign"]["special_ad_category_country"] == ["IN"]
    rules = {v["rule"] for v in fin["payload"]["review"]["special_ad_category_violations"]}
    assert {"age", "gender", "postal_code"} <= rules
    blocked = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert blocked.status_code == 422 and blocked.json()["error"]["details"]["specialAdCategoryViolations"] and meta.requests == []
    bad = admin.post(api(f"/ads/studio/drafts/{d['id']}/special-ad-category"),
                     json={"categories": ["ISSUES_ELECTIONS_POLITICS"], "statement": "synthetic statement", "confirm": True})
    assert bad.status_code == 422
    with bound(connection) as s:
        assert s.scalar(select(func.count()).select_from(ActivityEvent).where(ActivityEvent.title == "Ad Studio: special ad category declared")) == 1


def test_special_category_targeting_rules():
    targeting = {"age_min": 21, "age_max": 45, "genders": [2], "geo_locations": {"zips": [{"key": "IN:110001"}],
                                                                                 "custom_locations": [{"radius": 12, "distance_unit": "kilometer"}]}}
    assert special_categories.violations(["NONE"], targeting) == []
    rules = [v["rule"] for v in special_categories.violations(["EMPLOYMENT"], targeting)]
    assert rules == ["age", "gender", "postal_code", "radius"]
    ok = {"age_min": 18, "age_max": 65, "geo_locations": {"custom_locations": [{"radius": 25, "distance_unit": "kilometer"}]}}
    assert special_categories.violations(["HOUSING"], ok) == []
    with pytest.raises(ValueError):
        special_categories.normalize(["NONE", "HOUSING"])
    assert special_categories.campaign_fields(["NONE"]) == {"special_ad_categories": ["NONE"]}


# ======================================================================================= P0-2 reconciliation
RECONCILE_SETTINGS: dict = {}


def _reconcile(connection, op_id, meta, *, minutes=11):
    with bound(connection) as s:
        out = operations.reconcile(s, RECONCILE_SETTINGS["settings"], op_id, transport=meta.transport, now=utcnow() + timedelta(minutes=minutes))
        s.commit()
        return out


def test_reconciliation_reads_back_and_confirms_without_writing(studio, reference, live_dev_workspace, connection):
    meta = Scripted(timeout={("POST", "id_ads")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    out = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).json()
    op_id = out["operation"]["id"]
    assert out["operation"]["state"] == "unknown"
    # The request did reach Meta: the fake applied the status anyway (an ambiguous success).
    meta.statuses["id_ads"] = "ACTIVE"
    meta.requests.clear()
    early = _reconcile(connection, op_id, meta, minutes=0)
    assert early.decided is False and early.message == "too_early"
    done = _reconcile(connection, op_id, meta)
    assert done.decided and done.state == "confirmed"
    assert not posts(meta)  # reconciliation never writes
    after = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert after["status"] == "active" and after["operation"]["state"] == "confirmed" and after["operation"]["evidenceKind"] == "provider"


def test_insufficient_evidence_never_decides_and_ends_with_a_person(studio, reference, live_dev_workspace, connection):
    meta = Scripted(timeout={("POST", "act_42/campaigns")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin, targeting={"districts": [], "villageCodes": []})
    out = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish")).json()
    op_id = out["operation"]["id"]
    assert out["status"] == "unresolved" and out["operation"]["request"]["pending_step"] == "campaign_id"
    # 1. Lookups unavailable: proves nothing (never "failed").
    reader = Scripted(read_timeout={("GET", "act_42/campaigns")})
    assert _reconcile(connection, op_id, reader).decided is False
    # 2. Nothing found: not proof that nothing was created.
    empty = Scripted(lookups={"act_42/campaigns": []})
    for _ in range(operations.RECONCILE_MAX_AUTO_ATTEMPTS):
        res = _reconcile(connection, op_id, empty)
        if res.state != "unknown":
            break
    assert res.decided is False and res.state == "reconciliation_required"
    assert not posts(empty) and not posts(reader)
    row = op_rows(connection, d["id"])[-1]
    sources = [e["source"] for e in row.reconciliation]
    assert "provider_lookup" in sources and row.state == "reconciliation_required"
    assert admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()["status"] == "unresolved"


def test_a_lookup_finds_the_object_by_its_reference_or_flags_duplicates(studio, reference, live_dev_workspace, connection):
    meta = Scripted(timeout={("POST", "act_42/campaigns")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin, targeting={"districts": [], "villageCodes": []})
    op_id = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish")).json()["operation"]["id"]
    sent_name = next(b for m, p, b in posts(meta) if p == "act_42/campaigns")["name"]
    ref = op_rows(connection, d["id"])[-1].provider_ref
    assert f"[{ref}]" in sent_name  # the operation reference is in the created object's name
    twins = Scripted(lookups={"act_42/campaigns": [{"id": "111", "name": sent_name}, {"id": "222", "name": sent_name}]})
    res = _reconcile(connection, op_id, twins)
    assert res.state == "reconciliation_required" and res.message == "duplicate_detected"
    with bound(connection) as s:
        s.execute(text("UPDATE ads_operations SET state = 'unknown' WHERE id = :i"), {"i": op_id})
        s.commit()
    one = Scripted(lookups={"act_42/campaigns": [{"id": "333", "name": sent_name}, {"id": "444", "name": "Unrelated campaign"}]})
    res = _reconcile(connection, op_id, one)
    assert res.decided and res.state == "rejected"  # the campaign exists (paused); nothing after it was ever sent
    after = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert after["status"] == "failed" and after["metaIds"]["campaignId"] == "333" and "Nothing after them was sent" in after["error"]


def test_reconciliation_clients_cannot_write():
    cfg = MetaConfig(token="synthetic", api_version="v26.0", account_id="act_42", page_id="")
    with MetaStudioClient(cfg, transport=FakeMeta().transport, read_only=True) as client, pytest.raises(ReadOnlyViolation):
        client.set_status("1", "ACTIVE")


def test_lease_recovery_turns_an_interrupted_operation_into_unknown_never_a_retry(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    with bound(connection) as s:  # a worker recorded its intent, then died before Meta's answer was stored
        s.add(AdsOperation(id="aop_crashed00001", workspace_id=DEV_WORKSPACE, draft_id=d["id"], target_key=f"draft:{d['id']}",
                           operation="activate", state="pending", idempotency_key="crashed", request_fingerprint="x" * 64,
                           attempt_started_at=utcnow() - timedelta(minutes=30), lease_expires_at=utcnow() - timedelta(minutes=20)))
        s.commit()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as unbound:
        assert operations.reap_expired(unbound) == 1
        unbound.commit()
    with bound(connection) as s:
        op = s.get(AdsOperation, "aop_crashed00001")
        assert op.state == "unknown" and op.error_class == "interrupted" and op.next_reconcile_at is not None
        assert s.get(AdsStudioDraft, d["id"]).status == "unresolved"
    assert admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).json()["error"]["code"] == "operation_unresolved"
    assert not posts(meta)[5:]  # nothing beyond the publish was ever sent


def test_manual_resolution_is_authorized_explained_audited_and_shown_as_human(studio, reference, live_dev_workspace, connection):
    meta = Scripted(timeout={("POST", "id_adsets")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    op_id = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).json()["operation"]["id"]
    path = api(f"/ads/studio/operations/{op_id}/resolve")
    assert admin.post(path, json={"outcome": "applied", "statement": "short", "confirm": True}).status_code == 422
    assert admin.post(path, json={"outcome": "applied", "statement": "Checked in Ads Manager (synthetic)."}).status_code == 422  # no confirm
    assert admin.post(path, json={"outcome": "created_paused", "statement": "Checked in Ads Manager (synthetic).", "confirm": True}).status_code == 422
    meta.requests.clear()
    r = admin.post(path, json={"outcome": "not_applied", "statement": "Checked in Ads Manager: everything is still paused.", "confirm": True})
    assert r.status_code == 200, r.text
    op = r.json()
    assert op["state"] == "manually_resolved" and op["evidenceKind"] == "human" and op["resolution"]["kind"] == "human"
    assert op["resolution"]["by"] and "member_id" not in op["resolution"]
    assert meta.requests == []  # recording an outcome never calls Meta
    after = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert after["status"] == "built" and after["canActivate"] is True
    with bound(connection) as s:
        draft = s.get(AdsStudioDraft, d["id"])
        assert draft.result["unresolved"]["operation"] == "activate" and draft.result["manual_resolution"]["kind"] == "human"
        assert s.scalar(select(func.count()).select_from(ActivityEvent).where(ActivityEvent.title == "Advertising operation resolved by a person")) == 1
    assert admin.post(path, json={"outcome": "applied", "statement": "Checked again (synthetic).", "confirm": True}).status_code == 409


# ======================================================================================= secrets / PII
def test_no_token_reaches_operations_audit_notifications_or_responses(studio, reference, live_dev_workspace, connection):
    meta = Scripted(timeout={("POST", "id_ads")}, reject={("POST", "id_campaigns")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, FakeMeta())
    set_limit(admin, 1000)
    admin.app.state.ads_studio_meta_transport = Scripted(timeout={("POST", "id_ads")}).transport
    body = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).text
    assert TOKEN not in body
    with bound(connection) as s:
        for op in s.scalars(select(AdsOperation)):
            assert TOKEN not in json.dumps({"r": op.request, "e": op.reconciliation, "m": op.error_message, "p": op.provider_state}, default=str)
        for ev in s.scalars(select(ActivityEvent).where(ActivityEvent.category == "campaigns")):
            assert TOKEN not in json.dumps({"p": ev.payload, "n": ev.narrative, "s": ev.summary}, default=str)
        for n in s.scalars(select(Notification).where(Notification.event_type == "ads.operation_unresolved")):
            assert TOKEN not in n.body and "+91" not in n.body
    listing = admin.get(api("/ads/studio/operations")).text
    assert TOKEN not in listing and "70000" not in listing  # the draft's synthetic phone number is not in the journal


# ======================================================================================= concurrency (committed data)
RACE = "ws-u5-race"


def test_concurrent_publishing_produces_exactly_one_set_of_meta_calls(engine, db_url):
    """Two real sessions publish the same draft at the same time: the journal's unique open-operation index lets exactly
    one send; the other is refused before any Meta call (AC-P0-2c)."""
    from app.models import Workspace
    from app.services.ads.studio import service as studio_service

    settings = make_settings(db_url, **LIVE, meta_ads_workspace_id=RACE)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    in_call, release = threading.Event(), threading.Event()

    class Slow(FakeMeta):
        def handle(self, request):
            if request.method == "POST" and _path(request) == "act_42/campaigns":
                in_call.set()
                release.wait(10)
            return super().handle(request)

    meta = Slow()
    with factory() as s:
        # The background audit actor is a global row created on first use; remove it afterwards only if this test made it,
        # so committed state does not leak into later tests (e.g. the /activity/actors contract).
        actor_existed = s.scalar(text("SELECT count(*) FROM activity_actors WHERE id = :a"), {"a": controls.SYSTEM_ACTOR}) > 0
        s.add(Workspace(id=RACE, name="Unit 5 race", plan="Standard", timezone="Asia/Kolkata", currency="INR", is_demo=False,
                        reporting_start=date(2026, 12, 1), reporting_end=date(2026, 12, 31), reporting_label="Dec 2026",
                        baseline_start=date(2026, 11, 1), baseline_end=date(2026, 11, 30), baseline_label="Nov 2026", last_synced_label="never"))
        s.commit()
    try:
        with factory() as s:
            bind_workspace(s, RACE)
            draft = studio_service.create_draft(s, settings, member_id=None, brief={"objective": "traffic"},
                                                copy={**studio_rules.caption_to_copy(1), "source": "locked_caption"},
                targeting_in={"districts": [], "village_codes": [], "age_min": 21, "age_max": 45, "gender": "all", "daily_budget": 300,
                              "schedule_days": 7, "placements": "advantage"}, destination={"type": "website", "url": "https://kiosk.eko.in/signup"},
                target_cpa=None, platform="facebook")
            studio_service.set_image(s, settings, draft.id, PNG, "image/png", source="upload")
            draft.brief = {**draft.brief, "special_ad_category": {"status": "declared", "categories": ["NONE"], "declared_by": "Test"}}
            s.commit()
            draft_id = draft.id
        results: dict[str, object] = {}

        def publish(name):
            with factory() as s:
                bind_workspace(s, RACE)
                try:
                    results[name] = controls.publish(s, settings, draft_id, transport=meta.transport).operation.state
                    s.commit()
                except Exception as exc:  # noqa: BLE001
                    results[name] = getattr(exc, "code", exc.__class__.__name__)
                    s.rollback()

        first = threading.Thread(target=publish, args=("a",))
        first.start()
        assert in_call.wait(10)  # the first request is inside its Meta call, its intent committed
        publish("b")             # the second click / request / worker
        release.set()
        first.join(10)
        assert results == {"a": "confirmed", "b": "operation_in_progress"}
        assert len([r for r in meta.requests if r[0] == "POST" and r[1] == "act_42/campaigns"]) == 1
        with factory() as s:
            bind_workspace(s, RACE)
            assert s.scalar(select(func.count()).select_from(AdsOperation).where(AdsOperation.draft_id == draft_id)) == 1
    finally:
        release.set()
        with engine.begin() as c:
            c.execute(text("DELETE FROM workspaces WHERE id = :w"), {"w": RACE})
            if not actor_existed:
                c.execute(text("DELETE FROM activity_actors WHERE id = :a"), {"a": controls.SYSTEM_ACTOR})


# ======================================================================================= migration b5d2f8a4c6e1
def test_migration_carries_unit4_evidence_and_refuses_rollback_over_open_operations(engine, db_url):
    """Upgrade turns Unit 4 unresolved drafts into reconciliation_required operations (evidence copied, draft untouched)
    and recorded Unit 4 resolutions into manually_resolved ones. The downgrade is refused while an operation is open
    (nothing changes); once resolved it runs and keeps the journal in holding tables; the re-upgrade restores it without
    duplicates and with no schema drift. No provider call is possible (the session-wide network guard)."""
    from alembic import command
    from sqlalchemy import inspect

    from .conftest import alembic_config

    cfg = alembic_config(db_url)
    unresolved, resolved = "asd_u5mig001", "asd_u5mig002"
    command.downgrade(cfg, "a7c3e9d1f5b2")
    try:
        with engine.begin() as c:
            names = set(inspect(c).get_table_names())  # an empty journal is dropped, not held
            assert not names & {"ads_operations", "ads_operations_rollback_hold", "ads_spending_policies_rollback_hold"}
            c.execute(text("INSERT INTO ads_studio_drafts (id, workspace_id, mode, status, error, result, meta_ids) VALUES "
                           "(:d, :w, 'live', 'unresolved', 'Meta did not confirm', CAST(:r AS jsonb), '{\"campaign_id\": \"c1\"}')"),
                      {"d": unresolved, "w": DEV_WORKSPACE, "r": '{"unresolved": {"operation": "activate", "detail": "Meta did not respond in time."}}'})
            c.execute(text("INSERT INTO ads_studio_drafts (id, workspace_id, mode, status, result, meta_ids) VALUES "
                           "(:d, :w, 'live', 'built', CAST(:r AS jsonb), '{}')"),
                      {"d": resolved, "w": DEV_WORKSPACE, "r": '{"unresolved": {"operation": "publish"}, "manual_resolution": {"outcome": "built", '
                                                               '"verified_by": "test operator"}}'})
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            rows = {r.draft_id: r for r in c.execute(text("SELECT * FROM ads_operations WHERE draft_id IN (:a, :b)"), {"a": unresolved, "b": resolved})}
            u4 = rows[unresolved]
            assert (u4.state, u4.operation, u4.provider_ids, u4.reconciliation[0]["detail"]["operation"]) == \
                ("reconciliation_required", "activate", {"campaign_id": "c1"}, "activate")
            assert rows[resolved].state == "manually_resolved" and rows[resolved].resolution["record"]["verified_by"] == "test operator"
            draft = c.execute(text("SELECT status, result FROM ads_studio_drafts WHERE id = :d"), {"d": unresolved}).one()
            assert draft.status == "unresolved" and draft.result["unresolved"]["operation"] == "activate"  # untouched

        # 1. Refused while an operation is open, before any change.
        with pytest.raises(Exception, match="Refusing to downgrade below b5d2f8a4c6e1.*aop_u4"):
            command.downgrade(cfg, "a7c3e9d1f5b2")
        with engine.connect() as c:
            # Rolled back as a whole: still at the head, the merge revision of V1's and main's migration branches.
            assert set(c.execute(text("SELECT version_num FROM alembic_version")).scalars()) == {"cab2b6bc41aa"}
            assert c.execute(text("SELECT count(*) FROM ads_operations WHERE draft_id IN (:a, :b)"), {"a": unresolved, "b": resolved}).scalar() == 2

        # 2. Resolved (as the Owner/Admin workflow records it) → the downgrade runs and holds the journal.
        with engine.begin() as c:
            c.execute(text("UPDATE ads_operations SET state = 'manually_resolved', resolution = '{\"kind\": \"human\"}' WHERE id = :i"), {"i": u4.id})
        command.downgrade(cfg, "a7c3e9d1f5b2")
        with engine.connect() as c:
            names = set(inspect(c).get_table_names())
            assert "ads_operations" not in names and "ads_operations_rollback_hold" in names
            # The held table keeps its rows but no foreign keys, so older migrations can still drop the tables it pointed to.
            assert inspect(c).get_foreign_keys("ads_operations_rollback_hold") == []
            assert c.execute(text("SELECT count(*) FROM ads_operations_rollback_hold WHERE draft_id IN (:a, :b)"),
                             {"a": unresolved, "b": resolved}).scalar() == 2
    finally:
        # 3. Re-upgrade restores the journal (no duplicate backfill), then clean up.
        command.upgrade(cfg, "head")
        with engine.begin() as c:
            assert c.execute(text("SELECT count(*) FROM ads_operations WHERE draft_id IN (:a, :b)"), {"a": unresolved, "b": resolved}).scalar() == 2
            assert "ads_operations_rollback_hold" not in inspect(c).get_table_names()
            fks = {fk["name"] for fk in inspect(c).get_foreign_keys("ads_operations")}
            assert "fk_ads_operations_draft_id_ads_studio_drafts" in fks and "fk_ads_operations_workspace_id_workspaces" in fks
            c.execute(text("DELETE FROM ads_operations WHERE draft_id IN (:a, :b)"), {"a": unresolved, "b": resolved})
            c.execute(text("DELETE FROM ads_studio_drafts WHERE id IN (:a, :b)"), {"a": unresolved, "b": resolved})
    command.check(cfg)
    with engine.connect() as c:
        assert set(c.execute(text("SELECT version_num FROM alembic_version")).scalars()) == {"cab2b6bc41aa"}


# ======================================================================================= safety review (A, B, C)
def _synced_ad(connection, ad_id: str, campaign_id: str, account: str = "act_42") -> None:
    from app.models import AdsMetaAd

    with bound(connection) as s:
        s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id=ad_id, campaign_id=campaign_id, account_id=account, status="ACTIVE", channel="other",
                        metrics={}, breakdowns={}, targeting={}, last_seen_at=utcnow()))
        s.commit()


def test_one_provider_tree_has_one_operation_key_across_entry_points(studio, reference, live_dev_workspace, connection):
    """A: an ad synced from Ads Manager under a campaign NADIA published maps to that draft's operation key, so an
    unresolved change on the draft blocks a change addressed through the synced ad (and vice versa)."""
    meta = Scripted(timeout={("POST", "id_campaigns")})
    admin = studio("usr-rahul", meta=FakeMeta(), **LIVE)
    d = running(admin)
    admin.app.state.ads_studio_meta_transport = meta.transport
    assert delivery(admin, d["id"], "paused").json()["operation"]["state"] == "unknown"
    _synced_ad(connection, "ad_extra_1", "id_campaigns")  # another ad added in Ads Manager under the same campaign
    with bound(connection) as s:
        assert controls.canonical_target(s, campaign_id="id_campaigns", ad_id="ad_extra_1") == f"draft:{d['id']}"
        assert controls.canonical_target(s, campaign_id="777", ad_id="ad_x") == "meta_campaign:777"
        meta.requests.clear()
        with pytest.raises(operations.OperationUnresolved):
            controls.pause_synced_ad(s, RECONCILE_SETTINGS["settings"], DEV_WORKSPACE, "ad_extra_1", transport=meta.transport,
                                     actor=controls.Actor("usr-rahul", initiated_by="agent:ads_watchdog", agent_action_id="aga_tree"))
    assert meta.requests == []


def test_the_workspace_limit_is_an_aggregate_including_changes_in_flight(studio, reference, live_dev_workspace, connection):
    """B: the limit caps the sum of the configured daily budgets of NADIA-managed running ads (not actual spend), and
    an activation still in flight (open operation) counts, so concurrent starts cannot together exceed it."""
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    first = published(admin, meta)
    second = published(admin, meta)
    third = published(admin, meta)
    set_limit(admin, 600)
    assert admin.post(api(f"/ads/studio/drafts/{first['id']}/activate"), json={"confirmDailyBudget": 400}).json()["status"] == "active"
    meta.requests.clear()
    over = admin.post(api(f"/ads/studio/drafts/{second['id']}/activate"), json={"confirmDailyBudget": 400})
    assert over.status_code == 409 and over.json()["error"]["code"] == "not_eligible"
    assert "workspace_aggregate" in over.json()["error"]["details"]["eligibility"]["blocking"] and not posts(meta)
    # Pause the first; now an activation of the second is admitted but still in flight (recorded, not yet answered) …
    assert delivery(admin, first["id"], "paused").json()["status"] == "built"
    with bound(connection) as s:
        s.add(AdsOperation(id="aop_inflight_act1", workspace_id=DEV_WORKSPACE, draft_id=second["id"], target_key=f"draft:{second['id']}",
                           operation="activate", state="pending", idempotency_key="inflight-activate", request_fingerprint="x" * 64,
                           lease_expires_at=utcnow() + timedelta(minutes=5)))
        s.commit()
        from app.services.ads import eligibility as elig

        assert elig.configured_exposure(s) == 400.0
    meta.requests.clear()
    third_try = admin.post(api(f"/ads/studio/drafts/{third['id']}/activate"), json={"confirmDailyBudget": 400})
    assert third_try.status_code == 409 and "workspace_aggregate" in third_try.json()["error"]["details"]["eligibility"]["blocking"]
    assert not posts(meta)


@pytest.mark.parametrize("change", ["policy_lowered", "role_downgraded", "workspace_became_demo"])
def test_checks_hold_at_execution_time(studio, reference, live_dev_workspace, connection, monkeypatch, change):
    """C: a spending-policy change, a role change or a demo-mode change between recording the intent and sending
    stops the operation: nothing is sent and the operation ends rejected (not sent), never pending or unknown."""
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    real_begin = operations.begin

    def begin_then_change(*a, **kw):
        out = real_begin(*a, **kw)
        with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
            if change == "policy_lowered":
                s.execute(text("UPDATE ads_spending_policies SET max_daily_budget = 100 WHERE workspace_id = :w"), {"w": DEV_WORKSPACE})
            elif change == "role_downgraded":
                s.execute(text("UPDATE team_members SET access = 'Editor' WHERE id = 'usr-rahul'"))
            else:
                s.execute(text("UPDATE workspaces SET is_demo = true WHERE id = :w"), {"w": DEV_WORKSPACE})
            s.commit()
        return out

    monkeypatch.setattr(operations, "begin", begin_then_change)
    meta.requests.clear()
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400})
    assert r.status_code == 409, r.text
    assert not posts(meta)
    with Session(bind=connection) as s:
        state, error_class = s.execute(text("SELECT state, error_class FROM ads_operations WHERE draft_id = :d AND operation = 'activate'"),
                                       {"d": d["id"]}).one()
    assert (state, error_class) == ("rejected", "not_sent")


# ======================================================================================= final review: A (unknown outcomes)
def test_the_previous_status_after_the_settle_time_goes_to_a_person_and_keeps_the_ad_blocked(studio, reference, live_dev_workspace, connection):
    """A: Meta documents no deadline after which an accepted write can no longer apply. "Still the previous status"
    is evidence for a person, never proof of failure: the operation is not closed, nothing is resent, the ad stays
    blocked, and a late execution that Meta reports afterwards is confirmed by a read, not collided with."""
    meta = Scripted(timeout={("POST", "id_campaigns")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    op_id = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).json()["operation"]["id"]
    meta.requests.clear()
    early = _reconcile(connection, op_id, meta, minutes=5)  # before the settle time: not even escalated
    assert early.decided is False and early.state == "unknown"
    res = _reconcile(connection, op_id, meta, minutes=11)
    assert res.decided is False and res.state == "reconciliation_required" and res.message == "previous_value_observed"
    row = op_rows(connection, d["id"])[-1]
    assert row.state == "reconciliation_required" and row.error_class != "not_applied"
    assert {k: v["status"] for k, v in row.provider_state.items() if k in ("campaign", "ad_set", "ad")} == {
        "campaign": "PAUSED", "ad_set": "PAUSED", "ad": "PAUSED"}  # per-object reads kept
    assert row.provider_ids.get("campaign_id") == "id_campaigns"  # known ids kept
    # Still blocked: no second activation, pause or budget change can collide with a late execution.
    assert admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).json()["error"]["code"] == "operation_unresolved"
    assert delivery(admin, d["id"], "paused").json()["error"]["code"] == "operation_unresolved"
    assert not posts(meta)  # reconciliation never writes, nothing resent
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert out["status"] == "unresolved" and out["operation"]["evidenceKind"] is None
    # Meta executes the write late: a later read confirms it (provider evidence), with no second write ever sent.
    meta.statuses.update({"id_campaigns": "ACTIVE", "id_adsets": "ACTIVE", "id_ads": "ACTIVE"})
    late = _reconcile(connection, op_id, meta, minutes=40)
    assert late.decided and late.state == "confirmed" and not posts(meta)
    after = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert after["status"] == "active" and after["operation"]["evidenceKind"] == "provider"


def test_a_partially_observed_status_change_goes_to_a_person_with_each_objects_state(studio, reference, live_dev_workspace, connection):
    meta = Scripted(timeout={("POST", "id_ads")})  # campaign and ad set answered, the ad's answer never arrived
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    op_id = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).json()["operation"]["id"]
    res = _reconcile(connection, op_id, meta, minutes=11)
    assert res.decided is False and res.state == "reconciliation_required" and res.message == "partial_observed"
    row = op_rows(connection, d["id"])[-1]
    assert row.provider_state["campaign"]["status"] == "ACTIVE" and row.provider_state["ad"]["status"] == "PAUSED"
    with bound(connection) as s:
        from app.services.ads import eligibility as elig

        assert elig.configured_exposure(s) == 400.0  # may be spending: still counted
    # A person records what Ads Manager shows: human evidence, distinguishable from Meta's.
    r = admin.post(api(f"/ads/studio/operations/{op_id}/resolve"),
                   json={"outcome": "not_applied", "statement": "Checked in Ads Manager: the ad is paused (synthetic).", "confirm": True})
    assert r.status_code == 200 and r.json()["evidenceKind"] == "human" and r.json()["resolution"]["kind"] == "human"


def test_a_budget_still_at_its_previous_value_goes_to_a_person(studio, reference, live_dev_workspace, connection):
    meta = Scripted()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta, budget=400)
    meta.timeout.add(("POST", "id_adsets"))
    r = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 300})
    assert r.status_code == 200 and r.json()["operation"]["state"] == "unknown", r.text
    op_id = r.json()["operation"]["id"]
    meta.requests.clear()
    res = _reconcile(connection, op_id, meta, minutes=11)  # the fake still reports ₹400
    assert res.decided is False and res.state == "reconciliation_required" and res.message == "previous_value_observed"
    assert not posts(meta)
    with bound(connection) as s:
        from app.services.ads import eligibility as elig

        assert elig.configured_exposure(s) == 400.0  # the higher of current and requested while undecided


# ======================================================================================= final review: B (aggregate)
def test_an_unconfirmed_pause_releases_no_budget_exposure(studio, reference, live_dev_workspace, connection):
    meta = Scripted()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    first = running(admin, meta, budget=400)
    second = published(admin, meta)
    meta.timeout.add(("POST", "id_campaigns"))
    paused = delivery(admin, first["id"], "paused").json()
    assert paused["status"] == "unresolved" and paused["operation"]["state"] == "unknown"
    with bound(connection) as s:
        from app.services.ads import eligibility as elig

        assert elig.configured_exposure(s) == 400.0  # the first ad may still be running
    set_limit(admin, 700)
    meta.requests.clear()
    refused = admin.post(api(f"/ads/studio/drafts/{second['id']}/activate"), json={"confirmDailyBudget": 400})
    assert refused.status_code == 409 and "workspace_aggregate" in refused.json()["error"]["details"]["eligibility"]["blocking"]
    assert not posts(meta)


def test_a_partial_activation_keeps_its_budget_exposure(studio, reference, live_dev_workspace, connection):
    meta = Scripted(reject={("POST", "id_adsets")})  # the campaign was set active, then Meta refused the ad set
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    set_limit(admin, 1000)
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400})
    assert r.status_code >= 400
    row = op_rows(connection, d["id"])[-1]
    assert row.state == "rejected" and row.error_class == "partial"
    with bound(connection) as s:
        from app.services.ads import eligibility as elig

        assert elig.configured_exposure(s) == 400.0


# ======================================================================================= Wave 0 B1: verified manual ids
class Verifying(Scripted):
    """Scripted plus objects Meta returns for ``GET /{id}`` (the read-back that verifies manually entered ids)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.objects: dict[str, dict] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = _path(request)
        if request.method == "GET" and path in self.objects:
            self.requests.append(("GET", path, None, request))
            return httpx.Response(200, json=self.objects[path])
        return super().handle(request)


def test_manual_publish_ids_are_verified_for_account_hierarchy_and_provenance(studio, reference, live_dev_workspace, connection):
    meta = Verifying(timeout={("POST", "act_42/ads")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin)
    out = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish")).json()
    op_id = out["operation"]["id"]
    with bound(connection) as s:
        ref = s.get(AdsOperation, op_id).provider_ref
    assert ref
    tag = f"[{ref}]"
    meta.objects = {
        "id_campaigns": {"id": "id_campaigns", "name": f"C {tag}", "account_id": "42"},
        "id_adsets": {"id": "id_adsets", "name": f"S {tag}", "account_id": "42", "campaign_id": "id_campaigns"},
        "id_adcreatives": {"id": "id_adcreatives", "name": f"K {tag}", "account_id": "42"},
    }
    ad = {"id": "777000111", "name": f"A {tag}", "account_id": "42", "campaign_id": "id_campaigns", "adset_id": "id_adsets",
          "creative": {"id": "id_adcreatives"}}
    path = api(f"/ads/studio/operations/{op_id}/resolve")
    body = {"outcome": "created_paused", "statement": "Checked in Ads Manager (synthetic).", "providerIds": {"ad_id": "777000111"},
            "confirm": True}
    sent_before = len(posts(meta))

    def refused(obj: dict, reason: str, **extra) -> None:
        meta.objects["777000111"] = obj
        r = admin.post(path, json={**body, **extra})
        assert r.status_code == 422 and r.json()["error"]["code"] == "provider_ids_rejected", r.text
        assert r.json()["error"]["details"]["reason"] == reason
        assert op_rows(connection, d["id"])[-1].state == "unknown"  # nothing recorded

    refused({**ad, "account_id": "999"}, "account_mismatch")
    refused({**ad, "adset_id": "other"}, "hierarchy")
    refused({**ad, "campaign_id": "other"}, "hierarchy")
    refused({**ad, "creative": {"id": "other"}}, "hierarchy")
    refused({**ad, "name": "An ad someone made by hand"}, "provenance")
    assert len(posts(meta)) == sent_before  # verification only reads

    meta.objects["777000111"] = ad
    r = admin.post(path, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["resolution"]["verified"]["provenance"] == "tagged" and r.json()["resolution"]["external"] is False
    with bound(connection) as s:
        assert not (s.get(AdsStudioDraft, d["id"]).result or {}).get("external_objects")


def test_untagged_manual_ids_can_be_recorded_only_as_external(studio, reference, live_dev_workspace, connection):
    meta = Verifying(timeout={("POST", "act_42/ads")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin)
    op_id = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish")).json()["operation"]["id"]
    meta.objects = {
        "id_campaigns": {"id": "id_campaigns", "name": "Made in Ads Manager", "account_id": "42"},
        "id_adsets": {"id": "id_adsets", "name": "S", "account_id": "42", "campaign_id": "id_campaigns"},
        "id_adcreatives": {"id": "id_adcreatives", "name": "K", "account_id": "42"},
        "777000222": {"id": "777000222", "name": "Made by hand", "account_id": "42", "campaign_id": "id_campaigns",
                      "adset_id": "id_adsets", "creative": {"id": "id_adcreatives"}},
    }
    r = admin.post(api(f"/ads/studio/operations/{op_id}/resolve"), json={
        "outcome": "created_paused", "statement": "Checked in Ads Manager (synthetic).", "providerIds": {"ad_id": "777000222"},
        "external": True, "confirm": True})
    assert r.status_code == 200, r.text
    assert r.json()["resolution"]["verified"]["provenance"] == "external" and r.json()["resolution"]["external"] is True
    with bound(connection) as s:
        assert s.get(AdsStudioDraft, d["id"]).result["external_objects"] is True
    # From now on the draft's objects follow the Owner's external setting (default off): activating is refused, nothing sent.
    set_limit(admin, 1000)
    before = len(posts(meta))
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ad_write_refused", r.text
    assert r.json()["error"]["details"]["reason"] == "external_not_allowed"
    assert len(posts(meta)) == before


def test_only_the_owner_changes_the_external_setting_and_it_is_audited(studio, reference, live_dev_workspace, connection):
    owner, admin, editor = studio("usr-mansi", **LIVE), studio("usr-rahul", **LIVE), studio("usr-ananya", **LIVE)
    url = api("/ads/studio/external-control")
    assert owner.get(url).json() == {"externalAdsControl": "off", "canChange": True}
    assert admin.get(url).json() == {"externalAdsControl": "off", "canChange": False}
    assert admin.put(url, json={"externalAdsControl": "full", "confirm": True}).status_code == 403
    assert editor.put(url, json={"externalAdsControl": "full", "confirm": True}).status_code == 403
    assert owner.put(url, json={"externalAdsControl": "full"}).status_code == 422  # no confirm
    assert owner.put(url, json={"externalAdsControl": "everything", "confirm": True}).status_code == 422
    r = owner.put(url, json={"externalAdsControl": "pause_only", "confirm": True})
    assert r.status_code == 200 and r.json()["externalAdsControl"] == "pause_only", r.text
    with bound(connection) as s:
        assert s.get(Workspace, DEV_WORKSPACE).external_ads_control == "pause_only"
        assert s.scalar(select(func.count()).select_from(ActivityEvent).where(ActivityEvent.title.ilike("%external%"))) >= 1


def test_the_database_refuses_an_unknown_external_setting(connection):
    from sqlalchemy.exc import IntegrityError

    with bound(connection) as s:
        s.get(Workspace, DEV_WORKSPACE).external_ads_control = "sometimes"
        with pytest.raises(IntegrityError):
            s.flush()
