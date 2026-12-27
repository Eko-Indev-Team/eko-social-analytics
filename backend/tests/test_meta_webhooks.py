"""Meta webhooks (Facebook app + Instagram app) against a *fake* Graph API (httpx.MockTransport).

No real Meta app, token, Page, Instagram account or network is used: every payload and Graph response below is
synthetic test data shaped like Meta's documented webhook / Lead Ads payloads. Passing these tests proves the local
behaviour (verification, signatures, durable intake, deduplication, processing, retries, isolation) — not that a live
Meta app delivers to the deployed server.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.tenancy import bind_workspace
from app.main import create_app
from app.models import (
    AdsLead, AdsMetaAd, FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramMedia, InstagramMention, InstagramToken,
    InstagramSyncRun, MetaWebhookEvent, Workspace,
)
from app.services import housekeeping
from app.services.ads.meta.client import MetaAdsClient
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher
from app.services.instagram.provider import InstagramClient
from app.services.webhooks import intake, processing
from app.services.webhooks.security import sign, signature_valid, verified_challenge

from .conftest import DEV_WORKSPACE, UNREACHABLE_DB, make_app, make_settings

# Real Meta synchronization only happens in live workspaces (demo_policy): these tests run in a live dev workspace.
pytestmark = [pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.usefixtures("live_dev_workspace")]

FB_SECRET = "test-facebook-app-secret-kiosk-0001"
IG_SECRET = "test-instagram-app-secret-social-0001"
FB_VERIFY = "fb-verify-token-for-tests-0000000001"
IG_VERIFY = "ig-verify-token-for-tests-0000000002"
FERNET_KEY = Fernet.generate_key().decode()
PAGE_ID = "1049000000000001"
IG_ACCOUNT = "17841400000000001"
OTHER = "ws-webhook-other"
INV = "Can you invest minimum Rs 5,00,000?"
EDU = "Highest education qualification"
WEBHOOK_URL = "/api/v1/webhooks"


def settings_for(db_url: str = UNREACHABLE_DB, **overrides):
    base = dict(facebook_app_id="1110001", facebook_app_secret=FB_SECRET, facebook_webhook_verify_token=FB_VERIFY,
                instagram_webhook_verify_token=IG_VERIFY, instagram_app_id="2220002", instagram_app_secret=IG_SECRET,
                instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback",
                instagram_graph_api_version="v26.0", instagram_token_encryption_key=FERNET_KEY,
                meta_ads_access_token="EAABwebhooktesttoken1234567890", meta_ads_workspace_id=DEV_WORKSPACE, meta_ads_page_id=PAGE_ID)
    base.update(overrides)
    return make_settings(db_url, **base)


def leadgen_body(leadgen_id: str = "880001", page_id: str = PAGE_ID, **extra) -> bytes:
    value = {"leadgen_id": leadgen_id, "page_id": page_id, "form_id": "F77", "ad_id": "AD9", "adgroup_id": "AG9", "created_time": 1764835200, **extra}
    return json.dumps({"object": "page", "entry": [{"id": page_id, "time": 1764835200, "changes": [{"field": "leadgen", "value": value}]}]}).encode()


def ig_comment_body(comment_id: str = "c-ig-1", media_id: str = "M1", text: str = "Is this available in Bihar?", account: str = IG_ACCOUNT) -> bytes:
    value = {"id": comment_id, "text": text, "from": {"id": "IGSID-PRIVATE-123", "username": "test_commenter"},
             "media": {"id": media_id, "media_product_type": "FEED"}}
    return json.dumps({"object": "instagram", "entry": [{"id": account, "time": 1, "changes": [{"field": "comments", "value": value}]}]}).encode()


def ig_mention_body(comment_id: str | None = "c-mention-1", media_id: str = "M-MENTION", account: str = IG_ACCOUNT) -> bytes:
    value = {"media_id": media_id, **({"comment_id": comment_id} if comment_id else {})}
    return json.dumps({"object": "instagram", "entry": [{"id": account, "time": 2, "changes": [{"field": "mentions", "value": value}]}]}).encode()


# ================================================================== GET verification (no database)
@pytest.fixture
def offline():
    with TestClient(create_app(settings_for())) as client:
        yield client


def verify(client, source: str, token: str | None, mode: str | None = "subscribe", challenge: str | None = "1158201444"):
    params = {k: v for k, v in {"hub.mode": mode, "hub.verify_token": token, "hub.challenge": challenge}.items() if v is not None}
    return client.get(f"{WEBHOOK_URL}/{source}", params=params)


def test_facebook_and_instagram_verification_return_the_plain_text_challenge(offline):
    for source, token in (("facebook", FB_VERIFY), ("instagram", IG_VERIFY)):
        r = verify(offline, source, token)
        assert r.status_code == 200 and r.text == "1158201444"
        assert r.headers["content-type"].startswith("text/plain")  # not JSON, not the SPA


def test_wrong_and_cross_app_verify_tokens_are_refused(offline):
    assert verify(offline, "facebook", "wrong-token-value-000000").status_code == 403
    assert verify(offline, "instagram", "wrong-token-value-000000").status_code == 403
    assert verify(offline, "facebook", IG_VERIFY).status_code == 403  # Instagram's token on the Facebook endpoint
    assert verify(offline, "instagram", FB_VERIFY).status_code == 403
    r = verify(offline, "facebook", "wrong-token-value-000000")
    assert FB_VERIFY not in r.text and "wrong-token" not in r.text


def test_missing_or_invalid_verification_parameters_are_refused(offline):
    assert verify(offline, "facebook", FB_VERIFY, mode="unsubscribe").status_code == 403
    assert verify(offline, "facebook", FB_VERIFY, mode=None).status_code == 403
    assert verify(offline, "facebook", None).status_code == 403
    assert verify(offline, "facebook", FB_VERIFY, challenge=None).status_code == 403
    assert verify(offline, "facebook", FB_VERIFY, challenge="<script>alert(1)</script>").status_code == 403
    assert offline.get(f"{WEBHOOK_URL}/facebook").status_code == 403


def test_unconfigured_endpoints_refuse_verification_and_events():
    with TestClient(create_app(make_settings(UNREACHABLE_DB))) as client:
        assert verify(client, "facebook", FB_VERIFY).status_code == 403
        assert verify(client, "instagram", IG_VERIFY).status_code == 403
        body = leadgen_body()
        r = client.post(f"{WEBHOOK_URL}/facebook", content=body, headers={"X-Hub-Signature-256": sign(body, FB_SECRET)})
        assert r.status_code == 503 and r.json()["error"]["code"] == "webhook_not_configured"


def test_instagram_endpoint_needs_its_own_secret_not_facebooks():
    # Only the Facebook app is configured: the Instagram endpoint stays disabled even though a verify token exists.
    s = make_settings(UNREACHABLE_DB, facebook_app_secret=FB_SECRET, facebook_webhook_verify_token=FB_VERIFY, instagram_webhook_verify_token=IG_VERIFY)
    assert s.webhook_credentials("facebook") == (FB_VERIFY, FB_SECRET)
    assert s.webhook_credentials("instagram") is None
    s2 = settings_for(instagram_webhook_app_secret="ig-webhook-override-secret")
    assert s2.webhook_credentials("instagram") == (IG_VERIFY, "ig-webhook-override-secret")


def test_verify_tokens_must_be_long_and_different():
    with pytest.raises(ValidationError):
        make_settings(UNREACHABLE_DB, facebook_webhook_verify_token="short")
    with pytest.raises(ValidationError):
        make_settings(UNREACHABLE_DB, facebook_webhook_verify_token=FB_VERIFY, instagram_webhook_verify_token=FB_VERIFY)
    assert make_settings(UNREACHABLE_DB, facebook_webhook_verify_token="  ").facebook_webhook_verify_token is None


def test_verification_helpers():
    assert verified_challenge("subscribe", "a" * 20, "123", "a" * 20) == "123"
    assert verified_challenge("subscribe", "a" * 20, "123", "b" * 20) is None
    assert verified_challenge("subscribe", "", "123", "") is None


# ======================================================================= POST signatures (no database)
def post(client, source: str, body: bytes, signature: str | None):
    headers = {"Content-Type": "application/json"}
    if signature is not None:
        headers["X-Hub-Signature-256"] = signature
    return client.post(f"{WEBHOOK_URL}/{source}", content=body, headers=headers)


def test_invalid_missing_malformed_and_cross_app_signatures_are_rejected(offline):
    body = leadgen_body()
    assert post(offline, "facebook", body, None).status_code == 403
    assert post(offline, "facebook", body, "sha256=" + "0" * 64).status_code == 403
    assert post(offline, "facebook", body, "sha1=abcdef").status_code == 403
    assert post(offline, "facebook", body, "garbage").status_code == 403
    assert post(offline, "facebook", body, sign(body, "some-other-secret")).status_code == 403
    assert post(offline, "facebook", body, sign(body, IG_SECRET)).status_code == 403   # Instagram's secret on Facebook
    ig = ig_comment_body()
    assert post(offline, "instagram", ig, sign(ig, FB_SECRET)).status_code == 403     # Facebook's secret on Instagram
    assert post(offline, "facebook", body + b" ", sign(body, FB_SECRET)).status_code == 403  # body modified after signing
    r = post(offline, "facebook", body, sign(body, "some-other-secret"))
    assert r.json()["error"]["code"] == "invalid_signature" and FB_SECRET not in r.text


def test_signature_check_is_on_the_raw_body():
    body = b'{"object":"page","entry":[]}'
    assert signature_valid(body, sign(body, FB_SECRET), FB_SECRET)
    assert signature_valid(body, sign(body, FB_SECRET).upper().replace("SHA256=", "sha256="), FB_SECRET)
    assert not signature_valid(json.dumps(json.loads(body)).encode(), sign(body, FB_SECRET), FB_SECRET)  # re-serialised ≠ raw


def test_malformed_json_or_envelope_with_a_valid_signature_is_400(offline):
    for body in (b"not json", b"[]", b'{"object": "page"}', b'{"object": "page", "entry": [{"changes": [{"value": {}}]}]}'):
        r = post(offline, "facebook", body, sign(body, FB_SECRET))
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_payload"


def test_database_unavailable_answers_503_so_meta_retries(offline):
    body = leadgen_body()
    r = post(offline, "facebook", body, sign(body, FB_SECRET))  # app points at an unreachable database
    assert r.status_code == 503 and r.json()["error"]["code"] == "temporarily_unavailable"


def test_repeated_bad_signatures_are_throttled(offline):
    body = leadgen_body()
    codes = [post(offline, "facebook", body, "sha256=" + "1" * 64).status_code for _ in range(32)]
    assert codes[0] == 403 and codes[-1] == 429


# ============================================================================== parsing (no database)
def test_multiple_entries_and_changes_become_separate_sanitized_events():
    payload = {"object": "page", "entry": [
        {"id": PAGE_ID, "changes": [
            {"field": "leadgen", "value": {"leadgen_id": "1", "page_id": PAGE_ID, "form_id": "F", "ad_id": "A", "created_time": 1}},
            {"field": "feed", "value": {"item": "comment", "verb": "add", "comment_id": "c1", "post_id": f"{PAGE_ID}_1",
                                        "message": "hello", "from": {"id": "USER-ID-PRIVATE", "name": "Asha"}}},
        ]},
        {"id": PAGE_ID, "changes": [{"field": "leadgen", "value": {"leadgen_id": "2", "page_id": PAGE_ID}}]},
    ]}
    drafts = intake.parse_body(json.dumps(payload).encode())
    assert [d.field for d in drafts] == ["leadgen", "feed", "leadgen"]
    feed = drafts[1].payload
    assert feed["from"] == {"name": "Asha", "is_page": False} and "USER-ID-PRIVATE" not in json.dumps(feed)
    # Same lead notified again (even with a different envelope) → same dedup key.
    again = intake.parse_body(leadgen_body("1", form_id="F"))
    assert again[0].dedup_key == drafts[0].dedup_key


def test_messaging_events_keep_no_text_and_no_user_ids():
    payload = {"object": "instagram", "entry": [{"id": IG_ACCOUNT, "time": 1, "messaging": [
        {"sender": {"id": "IGSID-SENDER"}, "recipient": {"id": IG_ACCOUNT}, "timestamp": 1,
         "message": {"mid": "m_1", "text": "my phone is 9999999999"}}]}]}
    [draft] = intake.parse_body(json.dumps(payload).encode())
    assert draft.field == "messages" and draft.payload == {"kind": "message", "timestamp": 1, "mid": "m_1", "is_echo": False, "has_attachments": False}


def test_permission_events_do_not_store_the_facebook_user_id():
    payload = {"object": "permissions", "entry": [{"id": "USER-123", "changes": [{"field": "connected", "value": {"verb": "disconnected"}}]}]}
    [draft] = intake.parse_body(json.dumps(payload).encode())
    assert draft.account_id is None and draft.payload == {"verb": "disconnected"}


def test_backoff_grows_and_is_capped():
    s = settings_for(meta_webhook_retry_base_seconds=10, meta_webhook_retry_max_seconds=100)
    assert 8 <= processing.backoff_seconds(s, 1) <= 12
    assert processing.backoff_seconds(s, 10) <= 100
    assert processing.backoff_seconds(s, 1, retry_after=60) >= 60


# ===================================================================================== database
class FakeGraph:
    """Synthetic Graph API: one lead + its form questions. ``status`` / ``error`` force failures."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.status: int | None = None
        self.error: dict | None = None
        self.leads = {"880001": self.lead("880001")}

    @staticmethod
    def lead(lead_id: str, pin: str = "110001", invest: str = "Yes", edu: str = "12th pass") -> dict:
        fields = {"full_name": "Test Lead", "phone_number": "+910000000001", "pin": pin, "inv": invest, "edu": edu, "custom_q": "Kirana shop"}
        return {"id": lead_id, "created_time": "2026-12-04T10:00:00+0000", "ad_id": "AD9", "form_id": "F77", "platform": "fb",
                "field_data": [{"name": k, "values": [v]} for k, v in fields.items()]}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.status:
            return httpx.Response(self.status, json={"error": self.error or {"code": 2, "message": "Service temporarily unavailable"}})
        path = request.url.path.rsplit("/", 1)[-1]
        if path == "F77":
            return httpx.Response(200, json={"questions": [
                {"key": "full_name", "label": "Full name"}, {"key": "phone_number", "label": "Phone number"},
                {"key": "pin", "label": "Pin code"}, {"key": "inv", "label": INV}, {"key": "edu", "label": EDU}]})
        if path in self.leads:
            return httpx.Response(200, json=self.leads[path])
        return httpx.Response(400, json={"error": {"code": 100, "message": "Unsupported get request"}})


@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


@pytest.fixture
def other_workspace(connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=OTHER, name="Other Co", plan="Starter", timezone="UTC", currency="USD", reporting_start=date(2024, 10, 1),
                        reporting_end=date(2024, 10, 31), reporting_label="Oct 2024", baseline_start=date(2024, 9, 1),
                        baseline_end=date(2024, 9, 30), baseline_label="Sep 2024", last_synced_label="never"))
        s.commit()
    return OTHER


class Dispatched(list):
    def __call__(self, job_id: str, countdown: float = 0.0) -> None:
        self.append((job_id, countdown))


@pytest.fixture
def web(connection, db_url):
    """API client wired to the test database with a recording dispatcher."""
    app = make_app(connection, db_url)
    app.state.settings = settings_for(db_url)
    sent = Dispatched()
    with TestClient(app) as client:
        app.state.settings = settings_for(db_url)
        app.state.job_dispatcher = sent
        yield client, sent


def run(factory, db_url, event_id: str, graph: FakeGraph | None = None, dispatcher=None, extra_clients=None, **overrides) -> str:
    settings = settings_for(db_url, **overrides)
    clients = {"meta_ads": lambda s: MetaAdsClient(s, transport=httpx.MockTransport(graph or FakeGraph()), sleep=lambda _s: None),
               "cipher": lambda: TokenCipher(FERNET_KEY, 1)}
    clients.update(extra_clients or {})
    return processing.execute_event(factory, settings, event_id, dispatcher=dispatcher, clients=clients)


def accept(factory, source: str, body: bytes) -> list[str]:
    with factory() as db:
        ids = intake.accept(db, source=source, app_id="1", drafts=intake.parse_body(body), now=utcnow())
        db.commit()
    return ids


def event(factory, event_id: str) -> MetaWebhookEvent:
    with factory() as db:
        return db.get(MetaWebhookEvent, event_id)


def leads(factory, workspace: str = DEV_WORKSPACE, lead_id: str = "880001") -> list[AdsLead]:
    with factory() as db:
        bind_workspace(db, workspace)
        return list(db.scalars(select(AdsLead).where(AdsLead.meta_lead_id == lead_id)))


# ---------------------------------------------------------------------------------- intake
def test_signed_event_is_stored_before_200_and_dispatched_once(web, factory):
    client, sent = web
    body = leadgen_body()
    r = post(client, "facebook", body, sign(body, FB_SECRET))
    assert r.status_code == 200 and r.text == "EVENT_RECEIVED"
    with factory() as db:
        rows = list(db.scalars(select(MetaWebhookEvent)))
    assert len(rows) == 1 and rows[0].status == "queued" and rows[0].field == "leadgen" and rows[0].source == "facebook"
    assert rows[0].app_id == "1110001" and rows[0].account_id == PAGE_ID
    assert sent == [(rows[0].id, 0.0)]
    # Meta redelivers the same notification: accepted again (200) but nothing new is stored or dispatched.
    assert post(client, "facebook", body, sign(body, FB_SECRET)).status_code == 200
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(MetaWebhookEvent)) == 1
    assert len(sent) == 1


def test_duplicate_events_in_one_batch_and_across_batches_insert_once(factory):
    body = leadgen_body("990001")
    assert len(accept(factory, "facebook", body)) == 1
    assert accept(factory, "facebook", body) == []
    # The same lead from the Instagram endpoint is a different source (separate app) — kept separately.
    assert len(accept(factory, "instagram", body)) == 1


def test_signed_instagram_event_is_accepted(web, factory):
    client, _ = web
    body = ig_comment_body()
    assert post(client, "instagram", body, sign(body, IG_SECRET)).status_code == 200
    with factory() as db:
        row = db.scalar(select(MetaWebhookEvent).where(MetaWebhookEvent.source == "instagram"))
    assert row.field == "comments" and "IGSID-PRIVATE-123" not in json.dumps(row.payload)


# ----------------------------------------------------------------------------------- leads
def test_leadgen_fetches_the_lead_and_stores_it_in_the_existing_leads_pipeline(factory, db_url, graph):
    [event_id] = accept(factory, "facebook", leadgen_body())
    assert run(factory, db_url, event_id, graph) == "processed"
    ev = event(factory, event_id)
    assert ev.result_code == "lead_saved" and ev.workspace_id == DEV_WORKSPACE and ev.attempts == 1
    [lead] = leads(factory)
    assert lead.answers["Full name"] == "Test Lead" and lead.answers[INV] == "Yes" and lead.answers["custom_q"] == "Kirana shop"
    assert (lead.name, lead.phone, lead.submitted_pincode) == ("Test Lead", "+910000000001", "110001")
    assert lead.ad_id == "AD9" and lead.form_id == "F77" and lead.platform == "facebook"
    assert lead.can_invest is True and lead.qualification_status  # SBI / ESAF rules ran
    assert graph.calls[0].url.params["access_token"] == "EAABwebhooktesttoken1234567890"
    assert "ad_id" in graph.calls[0].url.params["fields"]


def test_a_second_notification_for_the_same_lead_updates_instead_of_duplicating(factory, db_url, graph, connection):
    [first] = accept(factory, "facebook", leadgen_body())
    run(factory, db_url, first, graph)
    with factory() as db:  # a staff-set ESAF answer must survive
        bind_workspace(db, DEV_WORKSPACE)
        row = db.scalar(select(AdsLead).where(AdsLead.meta_lead_id == "880001"))
        row.esaf_response, row.esaf_response_source = "yes", "staff"
        db.commit()
    with factory() as db:  # a separate event row for the same lead (e.g. delivered to a second subscription)
        db.add(MetaWebhookEvent(id="mwh_second", source="facebook", object="page", field="leadgen", account_id=PAGE_ID,
                                dedup_key="x" * 64, payload={"leadgen_id": "880001", "page_id": PAGE_ID}, status="queued"))
        db.commit()
    assert run(factory, db_url, "mwh_second", graph) == "processed"
    assert event(factory, "mwh_second").result_code == "lead_updated"
    [lead] = leads(factory)
    assert lead.esaf_response == "yes" and lead.esaf_response_source == "staff"


def test_lead_uses_the_synced_ads_targeting_for_the_pincode_check(factory, db_url, graph):
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        db.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="AD9", campaign_id="C9", targeting={"targeted_pincodes": ["110001"]}, last_seen_at=utcnow()))
        db.commit()
    [event_id] = accept(factory, "facebook", leadgen_body())
    run(factory, db_url, event_id, graph)
    [lead] = leads(factory)
    assert lead.pincode_match is True and lead.pincode_qualified is True


def test_missing_attribution_is_not_invented(factory, db_url, graph):
    graph.leads["880001"] = {k: v for k, v in FakeGraph.lead("880001").items() if k not in ("ad_id", "platform")}
    body = json.dumps({"object": "page", "entry": [{"id": PAGE_ID, "changes": [{"field": "leadgen", "value": {"leadgen_id": "880001", "page_id": PAGE_ID}}]}]}).encode()
    [event_id] = accept(factory, "facebook", body)
    run(factory, db_url, event_id, graph)
    [lead] = leads(factory)
    assert lead.ad_id is None and lead.platform is None


def test_lead_for_an_unknown_page_is_ignored(factory, db_url, graph):
    [event_id] = accept(factory, "facebook", leadgen_body(page_id="5550000000000009"))
    assert run(factory, db_url, event_id, graph) == "ignored"
    assert event(factory, event_id).result_code == "unknown_account"
    assert graph.calls == [] and leads(factory) == []


def test_lead_for_a_page_connected_only_in_another_workspace_is_not_stored(factory, db_url, graph, other_workspace):
    page_id = "5550000000000008"
    with factory() as db:
        db.add(FacebookPage(id="fbpg_other01", workspace_id=OTHER, page_id=page_id, name="Other", status="connected", connected_at=utcnow()))
        db.commit()
    [event_id] = accept(factory, "facebook", leadgen_body(page_id=page_id))
    assert run(factory, db_url, event_id, graph) == "ignored"
    assert event(factory, event_id).result_code == "unauthorized_account"
    assert graph.calls == [] and leads(factory, OTHER) == [] and leads(factory) == []


def test_lead_with_a_connected_page_token_when_no_system_user_token(factory, db_url, graph):
    page_id = "5550000000000007"
    ciphertext, version = TokenCipher(FERNET_KEY, 1).encrypt("PAGE-TOKEN-FOR-TESTS")
    with factory() as db:
        db.add(FacebookPage(id="fbpg_own01", workspace_id=DEV_WORKSPACE, page_id=page_id, name="Own", status="connected", connected_at=utcnow(),
                            token_ciphertext=ciphertext, token_key_version=version))
        db.commit()
    [event_id] = accept(factory, "facebook", leadgen_body(page_id=page_id))
    assert run(factory, db_url, event_id, graph, meta_ads_access_token=None, meta_ads_page_id=None) == "processed"
    assert graph.calls[0].url.params["access_token"] == "PAGE-TOKEN-FOR-TESTS"
    assert len(leads(factory)) == 1


def test_expired_page_token_is_marked_in_the_terminal_event_transaction(factory, db_url, graph):
    page_id = "5550000000000009"
    ciphertext, version = TokenCipher(FERNET_KEY, 1).encrypt("PAGE-TOKEN-FOR-TESTS")
    with factory() as db:
        db.add(FacebookPage(id="fbpg_expired", workspace_id=DEV_WORKSPACE, page_id=page_id, name="Own",
                            status="connected", connected_at=utcnow(), token_ciphertext=ciphertext, token_key_version=version))
        db.commit()
    graph.status, graph.error = 400, {"code": 190, "message": "Error validating access token: Session has expired"}
    [event_id] = accept(factory, "facebook", leadgen_body(page_id=page_id))
    assert run(factory, db_url, event_id, graph, meta_ads_access_token=None, meta_ads_page_id=None) == "failed"
    assert event(factory, event_id).result_code == "token_expired"
    with factory() as db:
        assert db.get(FacebookPage, "fbpg_expired").status == "expired"


def test_business_leads_use_selected_page_token_and_ad_account(factory, db_url):
    from app.models.facebook_business import FacebookBusinessAsset, FacebookBusinessConnection

    cipher = TokenCipher(FERNET_KEY, 1)
    page_id = "5550000000000010"
    page_token, version = cipher.encrypt("MOCK-PAGE-CREDENTIAL")
    system_token, _ = cipher.encrypt("MOCK-SYSTEM-CREDENTIAL")
    with factory() as db:
        db.add(FacebookPage(id="fbpg_business", workspace_id=DEV_WORKSPACE, page_id=page_id, name="Business Page",
                            status="connected", connected_at=utcnow(), token_ciphertext=page_token,
                            token_key_version=version, granted_scopes=["leads_retrieval"]))
        db.add(FacebookBusinessConnection(workspace_id=DEV_WORKSPACE, business_id="87001", token_ciphertext=system_token,
                                         token_key_version=version, token_type="system_user", status="connected",
                                         scopes=["ads_read", "leads_retrieval"], granular_scopes={}, pages=[], ad_accounts=[],
                                         forms=[{"id": "F77"}], page_id=page_id, ad_account_id="100"))
        db.flush()
        db.add(FacebookBusinessAsset(workspace_id=DEV_WORKSPACE, asset_type="page", asset_id=page_id))
        db.commit()

    account = "999"
    calls = []

    def meta(request):
        path = request.url.path.rsplit("/", 1)[-1]
        token = request.url.params["access_token"]
        calls.append((path, token))
        if path == "AD9":
            assert token == "MOCK-SYSTEM-CREDENTIAL"
            return httpx.Response(200, json={"account_id": account})
        assert token == "MOCK-PAGE-CREDENTIAL"
        if path in {"880001", "880002"}:
            return httpx.Response(200, json={"id": path, "ad_id": "AD9", "form_id": "F77", "field_data": []})
        assert path == "F77"
        return httpx.Response(200, json={"questions": []})

    settings = settings_for(db_url)
    clients = {"meta_ads": lambda settings: MetaAdsClient(settings, transport=httpx.MockTransport(meta))}
    [foreign_id] = accept(factory, "facebook", leadgen_body(page_id=page_id))
    assert processing.execute_event(factory, settings, foreign_id, clients=clients) == "ignored"
    assert event(factory, foreign_id).result_code == "ad_account_not_authorized" and leads(factory) == []

    account = "100"
    [own_id] = accept(factory, "facebook", leadgen_body(leadgen_id="880002", page_id=page_id))
    assert processing.execute_event(factory, settings, own_id, clients=clients) == "processed"
    with factory() as db:
        assert db.scalar(select(AdsLead).where(AdsLead.meta_lead_id == "880002")).workspace_id == DEV_WORKSPACE
    assert event(factory, own_id).workspace_id == DEV_WORKSPACE
    assert ("AD9", "MOCK-SYSTEM-CREDENTIAL") in calls


def test_no_token_at_all_fails_without_retrying(factory, db_url, graph):
    [event_id] = accept(factory, "facebook", leadgen_body())
    sent = Dispatched()
    assert run(factory, db_url, event_id, graph, dispatcher=sent, meta_ads_access_token=None) == "failed"
    assert event(factory, event_id).result_code == "token_missing" and sent == []


def test_temporary_graph_failure_is_retried_with_backoff_then_gives_up(factory, db_url, graph):
    graph.status = 500
    [event_id] = accept(factory, "facebook", leadgen_body())
    sent = Dispatched()
    assert run(factory, db_url, event_id, graph, dispatcher=sent, meta_webhook_max_retries=1) == "retrying"
    ev = event(factory, event_id)
    assert ev.result_code == "provider_unavailable" and ev.next_attempt_at is not None and sent and sent[-1][0] == event_id
    assert sent[-1][1] > 0 and leads(factory) == []
    with factory() as db:  # the retry is due now
        db.get(MetaWebhookEvent, event_id).next_attempt_at = utcnow()
        db.commit()
    assert run(factory, db_url, event_id, graph, dispatcher=sent, meta_webhook_max_retries=1) == "failed"
    assert event(factory, event_id).attempts == 2 and leads(factory) == []


def test_retry_succeeds_once_meta_recovers(factory, db_url, graph):
    graph.status = 503
    [event_id] = accept(factory, "facebook", leadgen_body())
    assert run(factory, db_url, event_id, graph, dispatcher=Dispatched()) == "retrying"
    graph.status = None
    with factory() as db:
        db.get(MetaWebhookEvent, event_id).next_attempt_at = utcnow()
        db.commit()
    assert run(factory, db_url, event_id, graph) == "processed" and len(leads(factory)) == 1


def test_rate_limit_is_retried_later(factory, db_url, graph):
    graph.status, graph.error = 400, {"code": 17, "message": "User request limit reached"}
    [event_id] = accept(factory, "facebook", leadgen_body())
    assert run(factory, db_url, event_id, graph, dispatcher=Dispatched()) == "retrying"
    ev = event(factory, event_id)
    assert ev.result_code == "rate_limited" and ev.next_attempt_at > utcnow() + timedelta(seconds=200)


def test_expired_token_fails_permanently_and_is_redacted(factory, db_url, graph):
    graph.status, graph.error = 400, {"code": 190, "message": "Error validating access token: Session has expired"}
    [event_id] = accept(factory, "facebook", leadgen_body())
    sent = Dispatched()
    assert run(factory, db_url, event_id, graph, dispatcher=sent) == "failed"
    ev = event(factory, event_id)
    assert ev.result_code == "token_expired" and sent == []
    assert "EAAB" not in (ev.error_message or "")


def test_worker_crash_is_recovered(factory, db_url):
    [event_id] = accept(factory, "facebook", leadgen_body())
    with factory() as db:
        processing.claim(db, event_id)
        db.get(MetaWebhookEvent, event_id).lease_expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
        assert processing.reap_stale(db) == 1
    assert event(factory, event_id).status == "retrying"
    with factory() as db:
        db.get(MetaWebhookEvent, event_id).next_attempt_at = utcnow() - timedelta(minutes=5)
        db.commit()
        sent = Dispatched()
        assert processing.dispatch_due(db, sent) >= 1 and (event_id, 0.0) in sent


def test_reclaimed_event_rejects_the_original_worker_attempt(factory):
    [event_id] = accept(factory, "facebook", leadgen_body())
    with factory() as db:
        original = processing.claim(db, event_id)
        assert original is not None
        old_attempt = original.attempts
        original.lease_expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
        assert processing.reap_stale(db) == 1
        replacement = processing.claim(db, event_id)
        assert replacement is not None
        assert processing._lock_claim(db, event_id, old_attempt) is None
        assert processing._lock_claim(db, event_id, replacement.attempts) is replacement


def test_unhandled_crash_inside_a_handler_is_retried(factory, db_url, monkeypatch):
    from app.services.webhooks import facebook_events

    def boom(_ctx):
        raise RuntimeError("bug")

    monkeypatch.setitem(facebook_events.HANDLERS, ("facebook", "page", "leadgen"), boom)
    [event_id] = accept(factory, "facebook", leadgen_body())
    assert run(factory, db_url, event_id, dispatcher=Dispatched()) == "retrying"
    assert event(factory, event_id).result_code == "internal_error"


def test_second_delivery_of_the_same_task_does_nothing(factory, db_url, graph):
    [event_id] = accept(factory, "facebook", leadgen_body())
    assert run(factory, db_url, event_id, graph) == "processed"
    assert run(factory, db_url, event_id, graph) == "skipped"
    assert len(graph.calls) == 2  # lead + form questions, once


def test_unsupported_fields_are_ignored(factory, db_url):
    body = json.dumps({"object": "page", "entry": [{"id": PAGE_ID, "changes": [{"field": "mention", "value": {"post_id": "1"}}]}]}).encode()
    [event_id] = accept(factory, "facebook", body)
    assert run(factory, db_url, event_id) == "ignored"
    assert event(factory, event_id).result_code == "unsupported_field"


def test_permission_and_ad_account_events_without_a_connection_are_recorded(factory, db_url):
    body = json.dumps({"object": "ad_account", "entry": [{"id": "act_1", "changes": [
        {"field": "with_issues_ad_objects", "value": {"id": "1", "level": "AD", "error_code": 1, "error_summary": "x"}}]}]}).encode()
    [event_id] = accept(factory, "facebook", body)
    assert run(factory, db_url, event_id) == "processed" and event(factory, event_id).result_code == "recorded"


# ---------------------------------------------------------------------------------- X-10 re-checks
@pytest.fixture
def business_health(factory):
    """A connected business (synthetic ids) whose credential check is not due for a day."""
    from app.models.credentials import CredentialHealth
    from app.models.facebook_business import FacebookBusinessConnection

    with factory() as db:
        db.add(FacebookBusinessConnection(workspace_id=DEV_WORKSPACE, business_id="88001", token_ciphertext="synthetic-ciphertext-not-a-token",
                                          token_key_version=1, token_type="system_user", status="connected", scopes=[], granular_scopes={},
                                          pages=[], ad_accounts=[], page_id="5550000000000031", ad_account_id="5550000000000042", forms=[],
                                          forms_sync={}))
        db.add(CredentialHealth(id="crh_x10", workspace_id=DEV_WORKSPACE, kind="facebook_business", connection_id=DEV_WORKSPACE, status="valid",
                                next_check_at=utcnow() + timedelta(days=1)))
        db.commit()

    def due() -> bool:
        with factory() as db:
            return db.get(CredentialHealth, "crh_x10").next_check_at <= utcnow()
    return due


def test_an_ad_account_event_makes_that_workspace_credential_check_due(factory, db_url, business_health):
    assert not business_health()
    body = json.dumps({"object": "ad_account", "entry": [{"id": "act_5550000000000042", "changes": [
        {"field": "with_issues_ad_objects", "value": {"id": "1", "level": "AD", "error_code": 1, "error_summary": "x"}}]}]}).encode()
    [event_id] = accept(factory, "facebook", body)
    assert run(factory, db_url, event_id) == "processed" and event(factory, event_id).result_code == "recheck_requested"
    assert business_health()


def test_another_ad_account_event_leaves_the_check_alone(factory, db_url, business_health):
    body = json.dumps({"object": "ad_account", "entry": [{"id": "act_999", "changes": [
        {"field": "with_issues_ad_objects", "value": {"id": "1", "level": "AD", "error_code": 1, "error_summary": "x"}}]}]}).encode()
    [event_id] = accept(factory, "facebook", body)
    assert run(factory, db_url, event_id) == "processed" and event(factory, event_id).result_code == "recorded"
    assert not business_health()


def test_a_permissions_event_rechecks_connected_businesses_and_stores_no_user_id(factory, db_url, business_health):
    body = json.dumps({"object": "permissions", "entry": [{"id": "1000000000001", "changes": [
        {"field": "ads_management", "value": {"verb": "revoked"}}]}]}).encode()
    [event_id] = accept(factory, "facebook", body)
    assert event(factory, event_id).account_id is None  # the Facebook user id is never stored
    assert run(factory, db_url, event_id) == "processed" and event(factory, event_id).result_code == "recheck_requested"
    assert business_health()


# ---------------------------------------------------------------------------------- feed
@pytest.fixture
def page(factory):
    with factory() as db:
        db.add(FacebookPage(id="fbpg_feed01", workspace_id=DEV_WORKSPACE, page_id=PAGE_ID, name="Bank Sakhi (test)", status="connected",
                            connected_at=utcnow(), token_ciphertext="synthetic-ciphertext-not-a-token", token_key_version=1))
        db.flush()
        db.add(FacebookPost(id="fbpo_feed01", workspace_id=DEV_WORKSPACE, page_id="fbpg_feed01", fb_post_id=f"{PAGE_ID}_42", status="published"))
        db.commit()
    return "fbpg_feed01"


def feed_body(verb: str, comment_id: str = "c-fb-1", message: str | None = "How do I apply?", post_id: str = f"{PAGE_ID}_42",
              author_id: str = "USER-1") -> bytes:
    value = {"item": "comment", "verb": verb, "comment_id": comment_id, "post_id": post_id, "parent_id": post_id,
             "from": {"id": author_id, "name": "Asha"}, "created_time": 1764835200}
    if message is not None:
        value["message"] = message
    return json.dumps({"object": "page", "entry": [{"id": PAGE_ID, "changes": [{"field": "feed", "value": value}]}]}).encode()


def fb_comments(factory) -> list[FacebookComment]:
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        return list(db.scalars(select(FacebookComment).where(FacebookComment.page_id == "fbpg_feed01")))


def test_page_comment_add_edit_hide_and_remove(factory, db_url, page):
    [add] = accept(factory, "facebook", feed_body("add"))
    assert run(factory, db_url, add) == "processed"
    [c] = fb_comments(factory)
    assert (c.message, c.author_name, c.from_page, c.parent_id) == ("How do I apply?", "Asha", False, None)
    [edit] = accept(factory, "facebook", feed_body("edited", message="How do I apply for SBI CSP?"))
    run(factory, db_url, edit)
    [hide] = accept(factory, "facebook", feed_body("hide", message=None))
    run(factory, db_url, hide)
    [c] = fb_comments(factory)
    assert c.message == "How do I apply for SBI CSP?" and c.is_hidden is True
    [remove] = accept(factory, "facebook", feed_body("remove", message=None))
    run(factory, db_url, remove)
    assert fb_comments(factory) == []


def test_page_reply_marks_the_parent_as_answered(factory, db_url, page):
    run(factory, db_url, accept(factory, "facebook", feed_body("add"))[0])
    reply = json.loads(feed_body("add", comment_id="c-fb-2", message="Please call us", author_id=PAGE_ID))
    reply["entry"][0]["changes"][0]["value"]["parent_id"] = "c-fb-1"
    run(factory, db_url, accept(factory, "facebook", json.dumps(reply).encode())[0])
    parent = next(c for c in fb_comments(factory) if c.fb_comment_id == "c-fb-1")
    assert parent.replied_by_page is True and parent.our_reply_id == "c-fb-2"


def test_comment_on_an_unsynced_post_requests_one_page_sync(factory, db_url, page):
    sent = Dispatched()
    [first] = accept(factory, "facebook", feed_body("add", post_id=f"{PAGE_ID}_999"))
    run(factory, db_url, first, dispatcher=sent, facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback")
    assert event(factory, first).result_code == "page_sync_requested"
    [(job_id, countdown)] = sent  # a durable job (SYNC-1), sent after its row was committed
    assert job_id.startswith("fbj_") and countdown == 30.0
    with factory() as db:
        assert db.execute(text("SELECT page_id, trigger, status FROM facebook_sync_jobs WHERE id = :id"), {"id": job_id}).one() == \
            ("fbpg_feed01", "webhook", "queued")
    [second] = accept(factory, "facebook", feed_body("add", comment_id="c-fb-9", post_id=f"{PAGE_ID}_999"))
    run(factory, db_url, second, dispatcher=sent, facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback")
    assert event(factory, second).result_code == "page_sync_pending" and len(sent) == 1  # debounced


def test_feed_for_a_page_in_two_workspaces_stays_isolated(factory, db_url, page, other_workspace):
    with factory() as db:
        db.add(FacebookPage(id="fbpg_feed02", workspace_id=OTHER, page_id=PAGE_ID, name="Same Page", status="connected", connected_at=utcnow()))
        db.flush()
        db.add(FacebookPost(id="fbpo_feed02", workspace_id=OTHER, page_id="fbpg_feed02", fb_post_id=f"{PAGE_ID}_42", status="published"))
        db.commit()
    run(factory, db_url, accept(factory, "facebook", feed_body("add"))[0])
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        mine = list(db.scalars(select(FacebookComment).where(FacebookComment.fb_comment_id == "c-fb-1")))
        bind_workspace(db, OTHER)
        theirs = list(db.scalars(select(FacebookComment).where(FacebookComment.fb_comment_id == "c-fb-1")))
    assert [c.page_id for c in mine] == ["fbpg_feed01"] and [c.page_id for c in theirs] == ["fbpg_feed02"]


def test_feed_for_an_unknown_page_is_ignored(factory, db_url):
    [event_id] = accept(factory, "facebook", feed_body("add"))
    assert run(factory, db_url, event_id) == "ignored" and event(factory, event_id).result_code == "unknown_account"


# ----------------------------------------------------------------------------- instagram
@pytest.fixture
def ig_account(factory):
    now = utcnow()
    with factory() as db:
        db.add(InstagramConnection(id="igc_hook01", workspace_id=DEV_WORKSPACE, ig_user_id=IG_ACCOUNT, username="eko_test", status="connected",
                                   granted_scopes=["instagram_business_basic", "instagram_business_manage_comments"], connected_at=now))
        db.flush()
        db.add(InstagramMedia(id="igm_hook01", workspace_id=DEV_WORKSPACE, connection_id="igc_hook01", ig_media_id="M1", first_seen_at=now, last_seen_at=now))
        db.commit()
    return "igc_hook01"


def ig_comments(factory) -> list[InstagramComment]:
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        return list(db.scalars(select(InstagramComment).where(InstagramComment.connection_id == "igc_hook01")))


def test_instagram_comment_is_stored_for_the_independent_account(factory, db_url, ig_account):
    [event_id] = accept(factory, "instagram", ig_comment_body())
    assert run(factory, db_url, event_id) == "processed"
    [c] = ig_comments(factory)
    assert (c.ig_comment_id, c.text, c.username, c.media_id) == ("c-ig-1", "Is this available in Bihar?", "test_commenter", "igm_hook01")
    # Redelivery with an edited text updates the same row.
    run(factory, db_url, accept(factory, "instagram", ig_comment_body(text="Is this available in Patna?"))[0])
    [c] = ig_comments(factory)
    assert c.text == "Is this available in Patna?"


def test_instagram_mention_fetches_referenced_media_and_comment_once(factory, db_url, ig_account):
    ciphertext, version = TokenCipher(FERNET_KEY, 1).encrypt("MOCK-MENTION-TOKEN")
    with factory() as db:
        account = db.get(InstagramConnection, ig_account)
        account.auth_mode = "unified"
        db.add(InstagramToken(connection_id=ig_account, workspace_id=DEV_WORKSPACE, ciphertext=ciphertext,
                              key_version=version, issued_at=utcnow()))
        db.commit()
    calls = []

    def graph(request):
        assert request.url.host == "graph.facebook.com" and request.url.params["access_token"] == "MOCK-MENTION-TOKEN"
        fields = request.url.params["fields"]
        calls.append(fields)
        if fields.startswith("mentioned_media."):
            return httpx.Response(200, json={"mentioned_media": {"id": "M-MENTION", "caption": "A mention", "media_type": "IMAGE",
                                                                 "permalink": "https://instagram.test/mention"}})
        assert fields.startswith("mentioned_comment.")
        return httpx.Response(200, json={"mentioned_comment": {"id": "c-mention-1", "text": "Nice post!", "username": "fan"}})

    client = lambda settings: InstagramClient(settings, transport=httpx.MockTransport(graph))
    [event_id] = accept(factory, "instagram", ig_mention_body())
    assert run(factory, db_url, event_id, extra_clients={"instagram": client}) == "processed"
    assert accept(factory, "instagram", ig_mention_body()) == []  # webhook intake deduplicates redelivery
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        rows = list(db.scalars(select(InstagramMention).where(InstagramMention.connection_id == ig_account)))
        assert len(rows) == 1
        row = rows[0]
        assert (row.kind, row.ig_media_id, row.ig_comment_id, row.caption, row.comment_text) == (
            "comment", "M-MENTION", "c-mention-1", "A mention", "Nice post!")
    assert sum(field.startswith("mentioned_media.") for field in calls) == 1
    assert sum(field.startswith("mentioned_comment.") for field in calls) == 1


def test_instagram_comment_on_unknown_media_queues_one_webhook_sync(factory, db_url, ig_account):
    sent = Dispatched()
    [event_id] = accept(factory, "instagram", ig_comment_body(media_id="M-NEW"))
    run(factory, db_url, event_id, dispatcher=sent)
    assert event(factory, event_id).result_code == "sync_requested"
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        [job] = list(db.scalars(select(InstagramSyncRun).where(InstagramSyncRun.connection_id == "igc_hook01")))
    assert job.trigger == "webhook" and (job.id, 0.0) in sent and ig_comments(factory) == []


def test_instagram_account_needing_reconnection_makes_no_calls(factory, db_url, ig_account):
    with factory() as db:
        db.get(InstagramConnection, "igc_hook01").status = "needs_reauth"
        db.commit()
    [event_id] = accept(factory, "instagram", ig_comment_body(media_id="M-NEW"))
    assert run(factory, db_url, event_id) == "ignored"
    assert event(factory, event_id).result_code == "connection_needs_reauth"


def test_instagram_messages_are_recorded_without_text(factory, db_url, ig_account):
    body = json.dumps({"object": "instagram", "entry": [{"id": IG_ACCOUNT, "time": 1, "messaging": [
        {"sender": {"id": "IGSID-1"}, "recipient": {"id": IG_ACCOUNT}, "timestamp": 1, "message": {"mid": "m_9", "text": "secret text"}}]}]}).encode()
    [event_id] = accept(factory, "instagram", body)
    assert run(factory, db_url, event_id) == "ignored"
    ev = event(factory, event_id)
    assert ev.result_code == "messaging_not_enabled" and ev.workspace_id == DEV_WORKSPACE and "secret text" not in json.dumps(ev.payload)


def test_instagram_messages_are_stored_for_the_dm_responder_only_when_it_is_on(factory, db_url, ig_account):
    """Phase 3: with the DM Responder switched on, intake keeps the DM (minimal fields, 30 days) and wakes it."""
    from app.agents import runner
    from app.models import DirectMessage

    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        runner.ensure_agents(db, DEV_WORKSPACE)["dm_responder"].enabled = True
        db.commit()
    body = json.dumps({"object": "instagram", "entry": [{"id": IG_ACCOUNT, "time": 1, "messaging": [
        {"sender": {"id": "IGSID-2"}, "recipient": {"id": IG_ACCOUNT}, "timestamp": 1766700000000,
         "message": {"mid": "m_10", "text": "apply kaise karein"}}]}]}).encode()
    [event_id] = accept(factory, "instagram", body)
    assert accept(factory, "instagram", body) == []  # a redelivery is not stored twice
    assert run(factory, db_url, event_id) == "processed"
    assert event(factory, event_id).result_code == "dm_saved"
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        rows = list(db.scalars(select(DirectMessage).where(DirectMessage.mid == "m_10")))
    assert len(rows) == 1 and rows[0].thread_id == "IGSID-2" and rows[0].direction == "in" and rows[0].text == "apply kaise karein"


def test_instagram_event_for_an_unknown_account_is_ignored(factory, db_url, ig_account):
    [event_id] = accept(factory, "instagram", ig_comment_body(account="17841499999999999"))
    assert run(factory, db_url, event_id) == "ignored" and event(factory, event_id).result_code == "unknown_account"
    assert ig_comments(factory) == []


# -------------------------------------------------------------------------- housekeeping
def test_finished_events_are_purged_after_the_retention_period(factory, db_url):
    [old] = accept(factory, "facebook", leadgen_body("770001"))
    [fresh] = accept(factory, "facebook", leadgen_body("770002"))
    with factory() as db:
        for event_id in (old, fresh):
            db.get(MetaWebhookEvent, event_id).status = "processed"
        db.get(MetaWebhookEvent, old).received_at = utcnow() - timedelta(days=40)
        db.commit()
        result = housekeeping.run(db, webhook_retention_days=30)
    assert result["webhook_events"] == 1
    with factory() as db:
        assert db.get(MetaWebhookEvent, old) is None and db.get(MetaWebhookEvent, fresh) is not None
