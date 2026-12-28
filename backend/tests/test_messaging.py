"""P1-1 messaging inbox and P1-23 webhook operations, against a *fake* Graph API (httpx.MockTransport).

No real Meta app, Page, Instagram account, token, customer or message is used: every id, text and Graph answer below is
synthetic. Passing proves the local behaviour (dedupe, isolation, reply windows, refusals, idempotency, failure states,
RBAC, the AI draft gate) — not that Meta delivers or accepts messages for a live app (that needs App Review).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.ai.providers import ProviderResult
from app.main import create_app
from app.models import (
    ActivityEvent, Conversation, FacebookPage, InstagramConnection, InstagramToken, Message, MessageAttachment, MetaWebhookEvent,
    Workspace,
)
from app.services.common import utcnow
from app.services.facebook.provider import FacebookClient
from app.services.instagram.crypto import TokenCipher
from app.services.instagram.provider import InstagramClient
from app.services.webhooks import intake, processing

from .conftest import DEV_WORKSPACE, make_settings, sign_in

pytestmark = [pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.usefixtures("live_dev_workspace")]

FERNET_KEY = "k8Hc0Yx3cJ3c3VQz7pWm6yXo1nC2Zr4tS5uV6wX7yZ8="
PAGE_ID = "1049000000000777"
IG_ID = "17841400000000777"
PSID = "PSID-SYNTHETIC-0001"
IGSID = "IGSID-SYNTHETIC-0001"
OTHER = "ws-messaging-other"
SECRET_TEXT = "Synthetic customer text 4417"
BASE = dict(facebook_app_id="1110001", facebook_app_secret="test-facebook-app-secret-kiosk-0001",
            facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback",
            facebook_webhook_verify_token="fb-verify-token-for-tests-0000000001",
            instagram_webhook_verify_token="ig-verify-token-for-tests-0000000002", instagram_app_id="2220002",
            instagram_app_secret="test-instagram-app-secret-social-0001",
            instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback",
            instagram_graph_api_version="v26.0", instagram_token_encryption_key=FERNET_KEY, facebook_retry_backoff_seconds=0,
            instagram_retry_backoff_seconds=0)
AI = dict(ai_provider="anthropic", ai_model="test-model-1", ai_api_key="test-ai-key-not-real", ai_retry_backoff_seconds=0)


def settings_for(db_url: str, **overrides):
    return make_settings(db_url, **{**BASE, "messaging_enabled": True, **overrides})


def api(path: str) -> str:
    return f"/api/v1{path}"


# ------------------------------------------------------------------------------------------ fake Graph API
class FakeGraph:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.messages: dict[str, dict] = {}
        self.fail: tuple[int, dict] | None = None
        self.sent = 0

    def add(self, mid: str, *, sender: str, recipient: str, text: str | None = SECRET_TEXT, attachments: list | None = None,
            at: str = "2026-12-20T10:00:00+0000") -> None:
        body = {"id": mid, "created_time": at, "from": {"id": sender, "name": "Synthetic Customer"},
                "to": {"data": [{"id": recipient}]}}
        if text is not None:
            body["message"] = text
        if attachments:
            body["attachments"] = {"data": attachments}
        self.messages[mid] = body

    def posts(self) -> list[httpx.Request]:
        return [r for r in self.calls if r.method == "POST"]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.fail:
            return httpx.Response(self.fail[0], json=self.fail[1])
        last = request.url.path.rsplit("/", 1)[-1]
        if request.method == "POST" and last == "messages":
            self.sent += 1
            return httpx.Response(200, json={"recipient_id": "x", "message_id": f"m_sent_{self.sent}"})
        if request.method == "GET" and last in self.messages:
            return httpx.Response(200, json=self.messages[last])
        return httpx.Response(400, json={"error": {"code": 100, "message": "Unsupported get request", "error_subcode": 33}})


@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher(FERNET_KEY, 1)


@pytest.fixture
def other_workspace(connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=OTHER, name="Other Co", plan="Starter", timezone="UTC", currency="USD", reporting_start=date(2024, 10, 1),
                        reporting_end=date(2024, 10, 31), reporting_label="Oct 2024", baseline_start=date(2024, 9, 1),
                        baseline_end=date(2024, 9, 30), baseline_label="Sep 2024", last_synced_label="never", is_demo=False))
        s.commit()
    return OTHER


@pytest.fixture
def page(factory, cipher):
    ciphertext, version = cipher.encrypt("EAAsyntheticpagetoken0001")
    with factory() as db:
        db.add(FacebookPage(id="fbpg_msg001", workspace_id=DEV_WORKSPACE, page_id=PAGE_ID, name="Synthetic Page", status="connected",
                            connected_at=utcnow(), token_ciphertext=ciphertext, token_key_version=version,
                            granted_scopes=["pages_show_list", "pages_read_engagement", "pages_messaging"]))
        db.commit()
    return "fbpg_msg001"


@pytest.fixture
def ig(factory, cipher):
    ciphertext, version = cipher.encrypt("IGsyntheticaccounttoken0001")
    now = utcnow()
    with factory() as db:
        db.add(InstagramConnection(id="igc_msg001", workspace_id=DEV_WORKSPACE, ig_user_id=IG_ID, username="synthetic_ig", status="connected",
                                   auth_mode="instagram_login", connected_at=now,
                                   granted_scopes=["instagram_business_basic", "instagram_business_manage_messages"]))
        db.flush()
        db.add(InstagramToken(connection_id="igc_msg001", workspace_id=DEV_WORKSPACE, ciphertext=ciphertext, key_version=version, issued_at=now,
                              expires_at=now + timedelta(days=50)))
        db.commit()
    return "igc_msg001"


def message_body(mid: str, *, obj: str = "page", account: str = PAGE_ID, sender: str = PSID, echo: bool = False) -> bytes:
    msg = {"mid": mid, "text": SECRET_TEXT}
    if echo:
        msg["is_echo"] = True
    item = {"sender": {"id": sender}, "recipient": {"id": account}, "timestamp": 1766224800000, "message": msg}
    return json.dumps({"object": obj, "entry": [{"id": account, "time": 1, "messaging": [item]}]}).encode()


def accept(factory, source: str, body: bytes) -> list[str]:
    with factory() as db:
        ids = intake.accept(db, source=source, app_id="1", drafts=intake.parse_body(body), now=utcnow())
        db.commit()
    return ids


def run(factory, db_url, event_id: str, graph: FakeGraph, **overrides) -> str:
    settings = settings_for(db_url, **overrides)
    clients = {"facebook": lambda s: FacebookClient(s, transport=httpx.MockTransport(graph), sleep=lambda _s: None),
               "instagram": lambda s: InstagramClient(s, transport=httpx.MockTransport(graph), sleep=lambda _s: None),
               "cipher": lambda: TokenCipher(FERNET_KEY, 1)}
    return processing.execute_event(factory, settings, event_id, clients=clients)


def event(factory, event_id: str) -> MetaWebhookEvent:
    with factory() as db:
        return db.get(MetaWebhookEvent, event_id)


def all_messages(connection) -> list[tuple]:
    return list(connection.execute(text("SELECT workspace_id, provider_message_id, direction, origin, text, status FROM messages "
                                        "ORDER BY sent_at, id")))


# =========================================================================================== webhooks (AC a, c)
def test_flag_off_records_the_event_without_fetching_or_storing_text(factory, db_url, page, graph, connection):
    [eid] = accept(factory, "facebook", message_body("m_flag_off"))
    graph.add("m_flag_off", sender=PSID, recipient=PAGE_ID)
    assert run(factory, db_url, eid, graph, messaging_enabled=False) == "ignored"
    ev = event(factory, eid)
    assert ev.result_code == "messaging_not_enabled" and ev.workspace_id == DEV_WORKSPACE
    assert graph.calls == [] and all_messages(connection) == []
    assert SECRET_TEXT not in json.dumps(ev.payload) and PSID not in json.dumps(ev.payload)


def test_page_message_is_fetched_by_id_and_stored_once(factory, db_url, page, graph, connection):
    graph.add("m_once", sender=PSID, recipient=PAGE_ID, attachments=[{"image_data": {"url": "https://example.invalid/x.jpg"}}])
    [eid] = accept(factory, "facebook", message_body("m_once"))
    assert run(factory, db_url, eid, graph) == "processed"
    assert event(factory, eid).result_code == "message_saved"
    assert SECRET_TEXT not in json.dumps(event(factory, eid).payload)  # the log still holds no text
    # Meta redelivers the same body: the log deduplicates it …
    assert accept(factory, "facebook", message_body("m_once")) == []
    # … and a replay that reaches processing again (e.g. after the log row was purged) stores nothing new.
    with factory() as db:
        db.add(MetaWebhookEvent(id="mwh_replay01", source="facebook", object="page", field="messages", account_id=PAGE_ID,
                                dedup_key="f" * 64, payload={"kind": "message", "mid": "m_once"}))
        db.commit()
    assert run(factory, db_url, "mwh_replay01", graph) == "ignored"
    assert event(factory, "mwh_replay01").result_code == "message_duplicate"
    rows = all_messages(connection)
    assert rows == [(DEV_WORKSPACE, "m_once", "inbound", "customer", SECRET_TEXT, "received")]
    assert connection.execute(text("SELECT attachment_type FROM message_attachments")).scalars().all() == ["image"]
    conv = connection.execute(text("SELECT participant_id, unread_count, last_inbound_at IS NOT NULL FROM conversations")).one()
    assert tuple(conv) == (PSID, 1, True)
    fetch = [r for r in graph.calls if r.method == "GET"]
    assert len(fetch) == 2 and all(r.url.path.endswith("/m_once") for r in fetch)  # second fetch found the duplicate


def test_unknown_page_is_never_fetched(factory, db_url, graph, connection):
    [eid] = accept(factory, "facebook", message_body("m_unknown", account="999000999"))
    assert run(factory, db_url, eid, graph) == "ignored"
    assert event(factory, eid).result_code == "unknown_account" and graph.calls == [] and all_messages(connection) == []


def test_instagram_message_and_page_echo(factory, db_url, ig, graph, connection):
    graph.add("ig_in_1", sender=IGSID, recipient=IG_ID, text="Synthetic hello")
    graph.add("ig_echo_1", sender=IG_ID, recipient=IGSID, text="Synthetic answer", at="2026-12-20T10:05:00+0000")
    [a] = accept(factory, "instagram", message_body("ig_in_1", obj="instagram", account=IG_ID, sender=IGSID))
    [b] = accept(factory, "instagram", message_body("ig_echo_1", obj="instagram", account=IG_ID, sender=IG_ID, echo=True))
    assert run(factory, db_url, a, graph) == "processed" and run(factory, db_url, b, graph) == "processed"
    rows = all_messages(connection)
    assert [(r[1], r[2], r[3]) for r in rows] == [("ig_in_1", "inbound", "customer"), ("ig_echo_1", "outbound", "page_echo")]
    assert connection.execute(text("SELECT count(*), max(unread_count) FROM conversations")).one() == (1, 1)
    assert all(r.url.host == "graph.instagram.com" for r in graph.calls)


def test_provider_errors_fail_or_retry_without_storing(factory, db_url, page, graph, connection):
    [eid] = accept(factory, "facebook", message_body("m_err"))
    graph.fail = (500, {"error": {"code": 2, "message": "Temporary"}})
    assert run(factory, db_url, eid, graph) == "retrying"
    graph.fail = (403, {"error": {"code": 10, "message": "Permission"}})
    with factory() as db:
        db.execute(update(MetaWebhookEvent).where(MetaWebhookEvent.id == eid).values(next_attempt_at=None))
        db.commit()
    assert run(factory, db_url, eid, graph) == "failed"
    assert event(factory, eid).result_code == "permission_denied" and all_messages(connection) == []


# =========================================================================================== API helpers
def seed_conversation(connection, *, workspace_id: str = DEV_WORKSPACE, platform: str = "facebook", account_ref: str = "fbpg_msg001",
                      account_external_id: str = PAGE_ID, participant: str = PSID, inbound_ago: timedelta | None = timedelta(hours=1),
                      conv_id: str = "mcv_aaaa0001") -> str:
    now = utcnow()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        last = now - inbound_ago if inbound_ago is not None else None
        s.add(Conversation(id=conv_id, workspace_id=workspace_id, platform=platform, account_ref=account_ref,
                           account_external_id=account_external_id, participant_id=participant, participant_name="Synthetic Customer",
                           last_inbound_at=last, last_message_at=last or now, unread_count=2 if last else 0))
        s.flush()
        if last:
            s.add(Message(id=f"msg_{conv_id[-8:]}", workspace_id=workspace_id, conversation_id=conv_id, platform=platform,
                          provider_message_id=f"m_in_{conv_id}", direction="inbound", origin="customer", text=SECRET_TEXT,
                          status="received", sent_at=last))
        s.commit()
    return conv_id


@pytest.fixture
def inbox(connection, db_url, graph):
    """Factory: inbox(member_id, provider=None, **settings) → signed-in client with the fake Graph attached."""
    opened = []

    def _make(member_id: str = "usr-mansi", provider=None, user_id: str | None = None, **overrides):
        app = create_app(settings_for(db_url, **overrides))
        app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
        app.state.messaging_transport = httpx.MockTransport(graph)
        app.state.messaging_sleep = lambda _s: None
        if provider is not None:
            app.state.messaging_ai_provider_factory = lambda: provider
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        return sign_in(app, client, connection, user_id=user_id or f"usr_test_{member_id}")

    yield _make
    for c in opened:
        c.__exit__(None, None, None)


def send(client, conv_id: str, key: str = "key-0000-0001", body: str = "Synthetic reply", **extra):
    return client.post(api(f"/messaging/conversations/{conv_id}/messages"), json={"text": body, "idempotencyKey": key, **extra})


def count(connection, sql: str) -> int:
    return connection.execute(text(sql)).scalar()


# =========================================================================================== send (AC b, c)
def test_reply_inside_the_window_is_sent_once_per_key_and_audited(connection, inbox, page, graph):
    conv = seed_conversation(connection)
    client = inbox()
    r = send(client, conv)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["message"]["status"] == "sent" and body["message"]["origin"] == "staff" and body["conversation"]["unreadCount"] == 0
    posts = graph.posts()
    assert len(posts) == 1 and posts[0].url.path.endswith(f"/{PAGE_ID}/messages")
    form = parse_qs(posts[0].content.decode())
    assert json.loads(form["recipient"][0]) == {"id": PSID} and form["messaging_type"] == ["RESPONSE"] and "tag" not in form
    # The same request again (double click / client retry): the stored message, nothing sent again.
    again = send(client, conv)
    assert again.status_code == 200 and again.json()["message"]["id"] == body["message"]["id"]
    assert len(graph.posts()) == 1
    assert count(connection, "SELECT count(*) FROM messages WHERE direction = 'outbound'") == 1
    audit = connection.execute(select(ActivityEvent.payload).where(ActivityEvent.kind == "Message Reply")).scalars().all()
    assert len(audit) == 1 and audit[0]["status"] == "sent" and "Synthetic reply" not in json.dumps(audit[0])


def test_a_key_reused_for_another_conversation_is_refused(connection, inbox, page, graph):
    a = seed_conversation(connection)
    b = seed_conversation(connection, participant="PSID-SYNTHETIC-0002", conv_id="mcv_aaaa0002")
    client = inbox()
    assert send(client, a).status_code == 200
    r = send(client, b)
    assert r.status_code == 422 and len(graph.posts()) == 1


def test_no_send_with_the_flag_off(connection, inbox, page, graph):
    conv = seed_conversation(connection)
    r = send(inbox(messaging_enabled=False), conv)
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "messaging_disabled"
    assert graph.calls == [] and count(connection, "SELECT count(*) FROM messages WHERE direction = 'outbound'") == 0


def test_reply_outside_the_window_is_refused_with_the_reason(connection, inbox, page, graph):
    conv = seed_conversation(connection, inbound_ago=timedelta(hours=25))
    r = send(inbox(), conv)
    assert r.status_code == 409
    details = r.json()["error"]["details"]
    assert details["reason"] == "outside_window" and details["windowEndsAt"]
    assert graph.calls == []


def test_human_agent_tag_only_when_approved_and_within_seven_days(connection, inbox, page, graph):
    conv = seed_conversation(connection, inbound_ago=timedelta(days=3))
    r = send(inbox(messaging_human_agent_approved=True), conv)
    assert r.status_code == 200 and r.json()["message"]["messageTag"] == "HUMAN_AGENT"
    form = parse_qs(graph.posts()[0].content.decode())
    assert form["messaging_type"] == ["MESSAGE_TAG"] and form["tag"] == ["HUMAN_AGENT"]
    late = seed_conversation(connection, participant="PSID-SYNTHETIC-0003", conv_id="mcv_aaaa0003", inbound_ago=timedelta(days=8))
    r = send(inbox(messaging_human_agent_approved=True), late, key="key-0000-0002")
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "outside_window"


def test_a_business_cannot_start_a_conversation(connection, inbox, page, graph):
    conv = seed_conversation(connection, inbound_ago=None)
    r = send(inbox(), conv)
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "no_customer_message" and graph.calls == []


def test_demo_workspace_and_read_only_mode_refuse(connection, inbox, page, graph):
    from app.services import demo_policy

    conv = seed_conversation(connection)
    client = inbox()
    demo_policy._mode = "read_only"
    r = send(client, conv)
    assert r.status_code == 409 and r.json()["error"]["code"] == "integration_read_only"
    demo_policy._mode = "live"
    connection.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(is_demo=True))
    r = send(client, conv, key="key-0000-0002")
    assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace"
    assert graph.calls == [] and count(connection, "SELECT count(*) FROM messages WHERE direction = 'outbound'") == 0


def test_unusable_credentials_refuse_before_anything_is_written(connection, inbox, page, graph, factory):
    conv = seed_conversation(connection)
    with factory() as db:
        db.execute(update(FacebookPage).where(FacebookPage.id == page).values(granted_scopes=["pages_show_list"]))
        db.commit()
    r = send(inbox(), conv)
    assert r.status_code == 409 and r.json()["error"]["details"] == {"reason": "credential_unusable", "credential": "scope_missing"}
    with factory() as db:
        db.execute(update(FacebookPage).where(FacebookPage.id == page).values(granted_scopes=["pages_messaging"], status="expired"))
        db.commit()
    r = send(inbox(), conv, key="key-0000-0002")
    assert r.json()["error"]["details"]["credential"] == "connection_unavailable"
    assert graph.calls == [] and count(connection, "SELECT count(*) FROM messages WHERE direction = 'outbound'") == 0


def test_provider_failures_are_explicit_and_never_retried(connection, inbox, page, graph, factory):
    conv = seed_conversation(connection)
    client = inbox()
    graph.fail = (400, {"error": {"code": 10, "message": "Synthetic: outside allowed window", "error_subcode": 2018278}})
    r = send(client, conv)
    assert r.status_code == 200 and r.json()["message"]["status"] == "failed" and r.json()["message"]["failureCode"]
    graph.fail = (503, {"error": {"code": 2, "message": "Synthetic temporary"}})
    r = send(client, conv, key="key-0000-0002")
    assert r.json()["message"]["status"] == "unknown"  # may have been delivered: never retried automatically
    assert len(graph.posts()) == 2  # one attempt each
    graph.fail = (401, {"error": {"code": 190, "message": "Synthetic expired"}})
    r = send(client, conv, key="key-0000-0003")
    assert r.json()["message"]["status"] == "failed" and r.json()["message"]["failureCode"] == "token_invalid"
    with factory() as db:
        assert db.get(FacebookPage, page).status == "expired"


def test_instagram_reply_goes_to_the_instagram_host(connection, inbox, ig, graph):
    conv = seed_conversation(connection, platform="instagram", account_ref=ig, account_external_id=IG_ID, participant=IGSID)
    r = send(inbox(), conv)
    assert r.status_code == 200 and r.json()["message"]["status"] == "sent"
    [post] = graph.posts()
    assert post.url.host == "graph.instagram.com" and post.url.path.endswith(f"/{IG_ID}/messages")
    too_long = send(inbox(), conv, key="key-0000-0002", body="x" * 1001)
    assert too_long.status_code == 422


# =========================================================================================== isolation + RBAC (AC a, e)
def test_conversations_are_visible_only_in_their_workspace(connection, inbox, page, other_workspace):
    seed_conversation(connection)
    seed_conversation(connection, workspace_id=OTHER, account_ref="fbpg_other", account_external_id="555", conv_id="mcv_bbbb0001")
    client = inbox()
    listed = client.get(api("/messaging/conversations")).json()
    assert [c["id"] for c in listed["items"]] == ["mcv_aaaa0001"] and listed["unreadTotal"] == 2
    assert client.get(api("/messaging/conversations/mcv_bbbb0001")).status_code == 404
    assert send(client, "mcv_bbbb0001").status_code == 404
    detail = client.get(api("/messaging/conversations/mcv_aaaa0001")).json()
    assert [m["text"] for m in detail["messages"]] == [SECRET_TEXT] and detail["conversation"]["window"]["open"] is True
    assert client.post(api("/messaging/conversations/mcv_aaaa0001/read")).json()["unreadCount"] == 0


def test_viewer_has_no_access_and_editor_can_reply(connection, inbox, page, graph, viewer_client):
    conv = seed_conversation(connection)
    viewer = inbox("usr-viewer", user_id="usr_test_viewer")
    assert viewer.get(api("/messaging/conversations")).status_code == 403
    assert viewer.get(api("/messaging/status")).status_code == 403
    assert send(viewer, conv).status_code == 403
    editor = inbox("usr-ananya")
    assert editor.get(api("/messaging/status")).json()["canReply"] is True
    assert send(editor, conv).status_code == 200


def test_status_reports_why_replies_are_unavailable(connection, inbox):
    from app.services import demo_policy

    client = inbox(messaging_enabled=False)
    demo_policy._mode = "read_only"  # after create_app, which applies NADIA_INTEGRATION_MODE from settings
    status = client.get(api("/messaging/status")).json()
    assert status == {"enabled": False, "readOnly": True, "demoWorkspace": False, "humanAgentApproved": False,
                      "aiDraftsAvailable": False, "aiDraftsReason": "ai_disabled", "canReply": False}


# =========================================================================================== AI drafts (AC d, D-2)
class FakeAI:
    name, model = "fake", "test-model-1"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def complete_structured(self, *, system, user, schema_name, schema, max_output_tokens):
        self.calls.append({"user": user, "schema": schema_name})
        return ProviderResult(data={"reply": "Synthetic draft reply", "uncertainty": "low"}, model=self.model, input_tokens=10,
                              output_tokens=5, latency_ms=1)

    def close(self) -> None:
        pass


def test_ai_draft_is_refused_without_customer_data_approval(connection, inbox, page):
    conv = seed_conversation(connection)
    r = inbox().post(api(f"/messaging/conversations/{conv}/draft"))
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "ai_disabled"
    fake = FakeAI()
    r = inbox(provider=fake, **AI).post(api(f"/messaging/conversations/{conv}/draft"))
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "processing_not_approved" and fake.calls == []


def test_ai_draft_is_text_only_and_needs_a_human_send(connection, inbox, page, graph):
    conv = seed_conversation(connection)
    fake = FakeAI()
    client = inbox(provider=fake, ai_customer_data_approved=True, **AI)
    r = client.post(api(f"/messaging/conversations/{conv}/draft"))
    assert r.status_code == 200 and r.json() == {"text": "Synthetic draft reply", "uncertainty": "low", "injectionSuspected": False,
                                                 "requiresHumanSend": True}
    assert len(fake.calls) == 1 and graph.calls == []  # nothing was sent
    assert count(connection, "SELECT count(*) FROM messages WHERE direction = 'outbound'") == 0
    r = send(client, conv, body=r.json()["text"], origin="ai_draft")  # the explicit human click
    assert r.status_code == 200 and r.json()["message"]["origin"] == "ai_draft" and len(graph.posts()) == 1


# =========================================================================================== P1-23 webhook operations
def add_event(factory, eid: str, workspace_id: str | None, *, source="facebook", field="messages", status="processed") -> None:
    with factory() as db:
        db.add(MetaWebhookEvent(id=eid, source=source, object="page" if source == "facebook" else "instagram", field=field,
                                account_id="1", dedup_key=eid.ljust(64, "0")[:64], payload={"kind": "message"},
                                workspace_id=workspace_id, status=status, result_code="message_saved"))
        db.commit()


def test_webhook_events_are_admin_only_and_workspace_scoped(connection, factory, client_as, viewer_client, other_workspace):
    add_event(factory, "mwh_mine01", DEV_WORKSPACE)
    add_event(factory, "mwh_mine02", DEV_WORKSPACE, source="instagram", field="comments", status="failed")
    add_event(factory, "mwh_theirs", OTHER)
    add_event(factory, "mwh_unmatched", None)
    admin = client_as("usr-rahul")
    body = admin.get(api("/webhooks/events")).json()
    assert sorted(e["id"] for e in body["items"]) == ["mwh_mine01", "mwh_mine02"] and body["total"] == 2
    assert body["counts"]["failed"] == 1 and body["counts"]["processed"] == 1 and "payload" not in body["items"][0]
    assert [e["id"] for e in admin.get(api("/webhooks/events?source=instagram")).json()["items"]] == ["mwh_mine02"]
    assert [e["id"] for e in admin.get(api("/webhooks/events?status=processed&field=messages")).json()["items"]] == ["mwh_mine01"]
    assert admin.get(api("/webhooks/events?status=bogus")).status_code == 422
    assert client_as("usr-mansi").get(api("/webhooks/events")).status_code == 200
    assert client_as("usr-ananya").get(api("/webhooks/events")).status_code == 403
    assert viewer_client.get(api("/webhooks/events")).status_code == 403
    assert client_as("usr-ananya").get(api("/webhooks/status")).status_code == 403


def test_webhook_status_explains_each_refusal(connection, inbox, page, ig):
    from app.services import demo_policy

    client = inbox("usr-rahul")
    subs = {s["source"]: s for s in client.get(api("/webhooks/status")).json()["subscriptions"]}
    assert subs["facebook"]["canSubscribe"] is True and subs["facebook"]["accountLabel"] == "Synthetic Page"
    assert subs["instagram"]["canSubscribe"] is False and subs["instagram"]["refusal"] == "instagram_login_dashboard"
    demo_policy._mode = "read_only"
    subs = {s["source"]: s for s in client.get(api("/webhooks/status")).json()["subscriptions"]}
    assert subs["facebook"]["refusal"] == "integration_read_only" and subs["facebook"]["refusalMessage"]


# =========================================================================================== DM Responder + inbox: one copy
def test_with_the_inbox_on_the_dm_responder_uses_the_inbox_copy_so_each_dm_is_stored_once(factory, db_url, page, graph, connection):
    """MESSAGING_ENABLED on and the DM Responder on: intake keeps no ``direct_messages`` copy (the route passes
    keep_dms=False), the inbox stores the DM once, the agent is woken and reads that copy, and its sent reply is one
    inbox message that Meta's echo does not duplicate."""
    from app.agents import dm_store, runner
    from app.core.tenancy import bind_workspace
    from app.models import AgentRun, DirectMessage

    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        runner.ensure_agents(db, DEV_WORKSPACE)["dm_responder"].enabled = True
        db.commit()
    graph.add("m_dm_once", sender=PSID, recipient=PAGE_ID)
    with factory() as db:
        [eid] = intake.accept(db, source="facebook", app_id="1", drafts=intake.parse_body(message_body("m_dm_once")), now=utcnow(),
                              keep_dms=False)
        db.commit()
    assert run(factory, db_url, eid, graph) == "processed"
    assert event(factory, eid).result_code == "message_saved"
    settings = settings_for(db_url)
    with factory() as db:
        bind_workspace(db, DEV_WORKSPACE)
        assert db.scalar(select(func.count()).select_from(DirectMessage)) == 0
        assert db.scalar(select(func.count()).select_from(Message).where(Message.provider_message_id == "m_dm_once")) == 1
        woken = list(db.scalars(select(AgentRun.event_ref).where(AgentRun.agent_key == "dm_responder", AgentRun.trigger == "event")))
        assert woken == [f"direct_message.received:facebook:{PSID}"]
        [dm] = [d for d in dm_store.recent(db, settings, utcnow() - timedelta(days=3650)) if d.mid == "m_dm_once"]
        assert (dm.platform, dm.account_id, dm.thread_id, dm.direction) == ("facebook", PAGE_ID, PSID, "in")
        assert dm_store.last_inbound(db, settings, "facebook", PSID) == dm.sent_at
        dm_store.record_outbound(db, settings, platform="facebook", account_id=PAGE_ID, thread_id=PSID, provider_mid="m_dm_reply",
                                 text="Apply here", now=utcnow(), workspace_id=DEV_WORKSPACE, account_ref=page)
        db.commit()
        assert dm_store.agent_reply_texts(db, settings, utcnow() - timedelta(days=1)) == ["Apply here"]
    # Meta echoes the agent's reply back to the Page: recognised, not stored a second time.
    graph.add("m_dm_reply", sender=PAGE_ID, recipient=PSID)
    [echo] = accept(factory, "facebook", message_body("m_dm_reply", sender=PAGE_ID, echo=True))
    run(factory, db_url, echo, graph)
    assert event(factory, echo).result_code == "message_duplicate"
    rows = [r for r in all_messages(connection) if r[1] in ("m_dm_once", "m_dm_reply")]
    assert [(r[1], r[2], r[3]) for r in rows] == [("m_dm_once", "inbound", "customer"), ("m_dm_reply", "outbound", "ai_draft")]


# =========================================================================================== import old conversations
class HistoryGraph(FakeGraph):
    """Adds Meta's Conversations API to the fake: ``GET /<ACCOUNT>/conversations`` (cursor pages) and
    ``GET /<CONVERSATION_ID>?fields=messages`` (ids, newest first); message details come from ``FakeGraph.messages``."""

    def __init__(self) -> None:
        super().__init__()
        self.threads: dict[str, list[tuple[str, list[str]]]] = {}  # account id → [(conversation id, mids newest first)]
        self.rate_limit_on: str | None = None  # a path ending that answers with Meta's rate-limit error
        self.pages: list[dict] = []  # GET /me/accounts rows (unified login: Pages with their Page tokens)
        self.fail_on: dict[str, tuple[int, dict]] = {}  # path ending → error answer

    def thread(self, account: str, conv_id: str, mids: list[str]) -> None:
        self.threads.setdefault(account, []).append((conv_id, mids))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        if self.rate_limit_on and request.url.path.endswith(self.rate_limit_on):
            self.calls.append(request)
            return httpx.Response(400, json={"error": {"code": 613, "message": "Calls to this api have exceeded the rate limit."}})
        for ending, (status, body) in self.fail_on.items():
            if request.url.path.endswith(ending):
                self.calls.append(request)
                return httpx.Response(status, json=body)
        if request.method == "GET" and parts[-2:] == ["me", "accounts"]:
            self.calls.append(request)
            return httpx.Response(200, json={"data": self.pages})
        if request.method == "GET" and parts[-1] == "conversations":
            self.calls.append(request)
            rows = self.threads.get(parts[-2], [])
            start = int(request.url.params.get("after") or 0)
            size = int(request.url.params.get("limit") or 25)
            chunk = rows[start:start + size]
            body: dict = {"data": [{"id": cid, "updated_time": "2026-12-20T10:00:00+0000"} for cid, _ in chunk]}
            if start + size < len(rows):
                body["paging"] = {"cursors": {"after": str(start + size)}, "next": "https://graph.example.invalid/next"}
            return httpx.Response(200, json=body)
        if request.method == "GET" and request.url.params.get("fields") == "messages":
            self.calls.append(request)
            for rows in self.threads.values():
                for cid, mids in rows:
                    if cid == parts[-1]:
                        return httpx.Response(200, json={"id": cid, "messages": {"data": [
                            {"id": m, "created_time": "2026-12-20T10:00:00+0000"} for m in mids]}})
        return super().__call__(request)


@pytest.fixture
def history_graph() -> HistoryGraph:
    return HistoryGraph()


def import_clients(graph: HistoryGraph, settings):
    from app.services.messaging.history import Clients

    return Clients(facebook=lambda: FacebookClient(settings, transport=httpx.MockTransport(graph), sleep=lambda _s: None),
                   instagram=lambda: InstagramClient(settings, transport=httpx.MockTransport(graph), sleep=lambda _s: None),
                   cipher=lambda: TokenCipher(FERNET_KEY, 1))


def start_and_run(client, factory, db_url, graph: HistoryGraph, **overrides) -> dict:
    """POST /messaging/import (queues; the dispatcher only records the id), then the worker step, then GET the status."""
    from app.services.messaging import history

    sent: list[str] = []
    client.app.state.job_dispatcher = lambda job_id, countdown=0.0: sent.append(job_id)
    r = client.post(api("/messaging/import"))
    assert r.status_code == 202, r.text
    assert r.json()["run"]["status"] == "queued" and sent == [r.json()["run"]["id"]] and sent[0].startswith("mir_")
    settings = settings_for(db_url, **overrides)
    history.execute_run(factory, settings, sent[0], clients=import_clients(graph, settings))
    status = client.get(api("/messaging/import"))
    assert status.status_code == 200
    return status.json()["run"]


def seed_history(graph: HistoryGraph) -> None:
    graph.add("m_old_1", sender=PSID, recipient=PAGE_ID, at="2026-11-01T10:00:00+0000")
    graph.add("m_old_2", sender=PAGE_ID, recipient=PSID, text="Synthetic page answer", at="2026-11-01T10:05:00+0000")
    graph.add("m_old_3", sender="PSID-SYNTHETIC-0002", recipient=PAGE_ID, at="2026-11-02T09:00:00+0000")
    graph.thread(PAGE_ID, "t_fb_1", ["m_old_2", "m_old_1"])
    graph.thread(PAGE_ID, "t_fb_2", ["m_old_3"])
    graph.add("ig_old_1", sender=IGSID, recipient=IG_ID, text="Synthetic IG history", at="2026-11-03T08:00:00+0000")
    graph.thread(IG_ID, "t_ig_1", ["ig_old_1"])


def test_import_stores_old_conversations_without_unread_or_agent_events(connection, inbox, factory, db_url, page, ig, history_graph,
                                                                        monkeypatch):
    from app.agents import events as agent_events

    emitted: list[str] = []
    monkeypatch.setattr(agent_events, "emit", lambda event, *a, **k: emitted.append(event) or [])
    seed_history(history_graph)
    result = start_and_run(inbox(), factory, db_url, history_graph)
    assert result["status"] == "succeeded" and result["errorCode"] is None
    counts = result["counts"]
    assert (counts["conversations"], counts["messagesSaved"], counts["duplicates"], counts["capped"]) == (3, 4, 0, False)
    assert {(a["platform"], a["status"], a["messagesSaved"]) for a in counts["accounts"]} == {("facebook", "imported", 3),
                                                                                             ("instagram", "imported", 1)}
    rows = all_messages(connection)
    assert {(r[0], r[1], r[2], r[3]) for r in rows} == {
        (DEV_WORKSPACE, "m_old_1", "inbound", "customer"), (DEV_WORKSPACE, "m_old_2", "outbound", "page_echo"),
        (DEV_WORKSPACE, "m_old_3", "inbound", "customer"), (DEV_WORKSPACE, "ig_old_1", "inbound", "customer")}
    # History is not news: no unread badge, no agent woken, nothing in the agents' own direct_messages table.
    assert connection.execute(text("SELECT count(*), coalesce(sum(unread_count), 0) FROM conversations")).one() == (3, 0)
    assert emitted == [] and count(connection, "SELECT count(*) FROM direct_messages") == 0
    assert count(connection, "SELECT count(*) FROM agent_runs WHERE trigger = 'event'") == 0
    # Only reads reached Meta; Facebook on graph.facebook.com with the Page token, Instagram on graph.instagram.com.
    assert {r.method for r in history_graph.calls} == {"GET"}
    fb_list = [r for r in history_graph.calls if r.url.path.endswith(f"{PAGE_ID}/conversations")]
    assert fb_list and fb_list[0].url.host == "graph.facebook.com" and fb_list[0].url.params["platform"] == "messenger"
    ig_list = [r for r in history_graph.calls if r.url.path.endswith(f"{IG_ID}/conversations")]
    assert ig_list and ig_list[0].url.host == "graph.instagram.com" and ig_list[0].url.params["platform"] == "instagram"


def test_import_rerun_stores_nothing_twice(connection, inbox, factory, db_url, page, history_graph):
    seed_history(history_graph)
    client = inbox()
    assert start_and_run(client, factory, db_url, history_graph)["counts"]["messagesSaved"] == 3
    again = start_and_run(client, factory, db_url, history_graph)
    assert again["status"] == "succeeded"
    assert (again["counts"]["messagesSaved"], again["counts"]["duplicates"]) == (0, 3)
    assert count(connection, "SELECT count(*) FROM messages") == 3


def test_import_keeps_unread_from_webhooks_unchanged(connection, inbox, factory, db_url, page, history_graph):
    seed_conversation(connection)  # a live conversation with 2 unread from webhooks
    history_graph.add("m_hist_same", sender=PSID, recipient=PAGE_ID, at="2026-10-01T10:00:00+0000")
    history_graph.thread(PAGE_ID, "t_same", ["m_hist_same"])
    assert start_and_run(inbox(), factory, db_url, history_graph)["counts"]["messagesSaved"] == 1
    assert connection.execute(text("SELECT count(*), max(unread_count) FROM conversations")).one() == (1, 2)


def test_import_refused_when_messaging_is_off_and_in_the_demo_workspace(connection, inbox, page, history_graph):
    client = inbox(messaging_enabled=False)
    client.app.state.job_dispatcher = lambda job_id, countdown=0.0: None
    r = client.post(api("/messaging/import"))
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "messaging_disabled"
    demo = inbox()
    demo.app.state.job_dispatcher = lambda job_id, countdown=0.0: None
    connection.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(is_demo=True))
    r = demo.post(api("/messaging/import"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace"
    assert history_graph.calls == [] and count(connection, "SELECT count(*) FROM messaging_import_runs") == 0


def test_worker_rechecks_the_flag_before_calling_meta(connection, inbox, factory, db_url, page, history_graph):
    seed_history(history_graph)
    result = start_and_run(inbox(), factory, db_url, history_graph, messaging_enabled=False)
    assert result["status"] == "failed" and result["errorCode"] == "messaging_disabled"
    assert history_graph.calls == [] and all_messages(connection) == []


def test_import_runs_in_read_only_integration_mode(connection, inbox, factory, db_url, page, history_graph):
    from app.services import demo_policy

    seed_history(history_graph)
    client = inbox()
    previous = demo_policy._mode
    demo_policy._mode = "read_only"
    try:
        assert demo_policy.integration_read_only()
        result = start_and_run(client, factory, db_url, history_graph)
    finally:
        demo_policy._mode = previous
    assert result["status"] == "succeeded" and result["counts"]["messagesSaved"] == 3


def test_import_follows_paging_up_to_the_caps(connection, inbox, factory, db_url, page, history_graph):
    for i in range(5):
        mids = [f"m_cap_{i}_b", f"m_cap_{i}_a"]
        history_graph.add(mids[1], sender=f"PSID-CAP-{i}", recipient=PAGE_ID, at=f"2026-11-0{i + 1}T10:00:00+0000")
        history_graph.add(mids[0], sender=f"PSID-CAP-{i}", recipient=PAGE_ID, at=f"2026-11-0{i + 1}T11:00:00+0000")
        history_graph.thread(PAGE_ID, f"t_cap_{i}", mids)
    result = start_and_run(inbox(), factory, db_url, history_graph, messaging_import_max_conversations=3, messaging_import_max_messages=1)
    counts = result["counts"]
    assert result["status"] == "succeeded" and counts["capped"] is True
    assert (counts["conversations"], counts["messagesSaved"]) == (3, 3)
    # Only the newest message of each conversation (cap 1), and only 3 conversations over two cursor pages.
    assert sorted(r[1] for r in all_messages(connection)) == ["m_cap_0_b", "m_cap_1_b", "m_cap_2_b"]
    pages = [r for r in history_graph.calls if r.url.path.endswith("/conversations")]
    assert [r.url.params.get("after") for r in pages] == [None] and pages[0].url.params["limit"] == "3"


def test_import_paging_follows_the_cursor(connection, inbox, factory, db_url, page, history_graph, monkeypatch):
    from app.services.messaging import history

    monkeypatch.setattr(history, "PAGE_SIZE", 2)
    for i in range(3):
        history_graph.add(f"m_pg_{i}", sender=f"PSID-PG-{i}", recipient=PAGE_ID)
        history_graph.thread(PAGE_ID, f"t_pg_{i}", [f"m_pg_{i}"])
    result = start_and_run(inbox(), factory, db_url, history_graph)
    assert result["counts"]["conversations"] == 3 and result["counts"]["capped"] is False
    pages = [r for r in history_graph.calls if r.url.path.endswith("/conversations")]
    assert [r.url.params.get("after") for r in pages] == [None, "2"]


def test_import_stops_on_rate_limit_keeping_what_was_read(connection, inbox, factory, db_url, page, history_graph):
    seed_history(history_graph)
    history_graph.rate_limit_on = "/m_old_3"  # the second conversation's message
    result = start_and_run(inbox(), factory, db_url, history_graph)
    assert result["status"] == "failed" and result["errorCode"] == "rate_limited" and "saved" in result["errorMessage"]
    assert sorted(r[1] for r in all_messages(connection)) == ["m_old_1", "m_old_2"]


def test_import_skips_accounts_it_cannot_read(connection, inbox, factory, db_url, page, ig, history_graph):
    connection.execute(update(FacebookPage).where(FacebookPage.id == page).values(granted_scopes=["pages_show_list", "pages_read_engagement"]))
    # Unified (Facebook Login) without instagram_manage_messages: the linked Page's token could not read messages.
    connection.execute(update(InstagramConnection).where(InstagramConnection.id == ig).values(auth_mode="unified"))
    seed_history(history_graph)
    result = start_and_run(inbox(), factory, db_url, history_graph)
    assert result["status"] == "succeeded"
    assert {(a["platform"], a["status"]) for a in result["counts"]["accounts"]} == {("facebook", "scope_missing"),
                                                                                   ("instagram", "scope_missing")}
    assert history_graph.calls == [] and all_messages(connection) == []


def test_import_permissions_and_queue(connection, inbox, page, viewer_client):
    viewer = inbox("usr-viewer", user_id="usr_test_viewer")
    assert viewer.post(api("/messaging/import")).status_code == 403
    client = inbox()
    client.app.state.job_dispatcher = None
    r = client.post(api("/messaging/import"))
    assert r.status_code == 503 and r.json()["error"]["code"] == "messaging_import_unavailable"
    assert client.get(api("/messaging/import")).json() == {"run": None, "deduplicated": False}
    sent: list[str] = []
    client.app.state.job_dispatcher = lambda job_id, countdown=0.0: sent.append(job_id)
    first, second = client.post(api("/messaging/import")).json(), client.post(api("/messaging/import")).json()
    assert first["run"]["id"] == second["run"]["id"] and second["deduplicated"] is True and len(sent) == 1


LINKED_PAGE = "1049000000000888"
PAGE_TOKEN = "EAApagetokenfromMEACCOUNTS0001"  # synthetic


def make_unified(connection, ig: str) -> None:
    connection.execute(update(InstagramConnection).where(InstagramConnection.id == ig).values(
        auth_mode="unified", granted_scopes=["instagram_basic", "instagram_manage_messages", "pages_show_list", "pages_manage_metadata"]))


def test_unified_instagram_imports_through_the_linked_page_token(connection, inbox, factory, db_url, ig, history_graph, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    make_unified(connection, ig)
    history_graph.pages = [
        {"id": "1049000000000999", "access_token": "EAAotherpagetoken", "instagram_business_account": {"id": "17841400000000999"}},
        {"id": LINKED_PAGE, "access_token": PAGE_TOKEN, "instagram_business_account": {"id": IG_ID}},
    ]
    history_graph.add("ig_uni_1", sender=IGSID, recipient=IG_ID, text="Synthetic unified history", at="2026-11-03T08:00:00+0000")
    history_graph.add("ig_uni_2", sender=IG_ID, recipient=IGSID, text="Synthetic unified answer", at="2026-11-03T08:05:00+0000")
    history_graph.thread(LINKED_PAGE, "t_uni_1", ["ig_uni_2", "ig_uni_1"])
    result = start_and_run(inbox(), factory, db_url, history_graph)
    assert result["status"] == "succeeded"
    assert [(a["platform"], a["status"], a["messagesSaved"]) for a in result["counts"]["accounts"]] == [("instagram", "imported", 2)]
    assert {(r[1], r[2], r[3]) for r in all_messages(connection)} == {("ig_uni_1", "inbound", "customer"),
                                                                       ("ig_uni_2", "outbound", "page_echo")}
    conv = connection.execute(text("SELECT platform, account_ref, account_external_id, unread_count FROM conversations")).one()
    assert tuple(conv) == ("instagram", ig, IG_ID, 0)
    assert all(r.url.host == "graph.facebook.com" and r.method == "GET" for r in history_graph.calls)
    [accounts] = [r for r in history_graph.calls if r.url.path.endswith("/me/accounts")]
    assert accounts.url.params["access_token"] == "IGsyntheticaccounttoken0001"  # the stored (unified) token
    [listing] = [r for r in history_graph.calls if r.url.path.endswith(f"/{LINKED_PAGE}/conversations")]
    assert listing.url.params["platform"] == "instagram" and listing.url.params["access_token"] == PAGE_TOKEN
    reads = [r for r in history_graph.calls if not r.url.path.endswith(("/me/accounts", "/conversations"))]
    assert reads and all(r.url.params["access_token"] == PAGE_TOKEN for r in reads)
    # The Page token is used in memory only: never stored, never logged.
    dump = connection.execute(text("SELECT string_agg(t::text, ' ') FROM (SELECT * FROM messaging_import_runs) t")).scalar() or ""
    stored = connection.execute(text("SELECT string_agg(t::text, ' ') FROM (SELECT * FROM instagram_tokens) t")).scalar() or ""
    assert PAGE_TOKEN not in dump and PAGE_TOKEN not in stored and PAGE_TOKEN not in caplog.text


def test_unified_instagram_without_a_linked_page_is_skipped(connection, inbox, factory, db_url, ig, history_graph):
    make_unified(connection, ig)
    history_graph.pages = [{"id": "1049000000000999", "access_token": "EAAotherpagetoken",
                            "instagram_business_account": {"id": "17841400000000999"}}, {"id": "1049000000000111"}]
    result = start_and_run(inbox(), factory, db_url, history_graph)
    assert result["status"] == "succeeded"
    assert [(a["platform"], a["status"]) for a in result["counts"]["accounts"]] == [("instagram", "no_linked_page")]
    assert [r.url.path.rsplit("/", 2)[-2:] for r in history_graph.calls] == [["me", "accounts"]] and all_messages(connection) == []


def test_unified_instagram_permission_error_skips_the_account(connection, inbox, factory, db_url, ig, history_graph):
    make_unified(connection, ig)
    history_graph.fail_on["/me/accounts"] = (403, {"error": {"code": 10, "message": "Permission denied"}})
    result = start_and_run(inbox(), factory, db_url, history_graph)
    assert result["status"] == "succeeded"
    assert [(a["platform"], a["status"]) for a in result["counts"]["accounts"]] == [("instagram", "permission_denied")]
    assert all_messages(connection) == []
