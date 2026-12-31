"""Unit 4 — credential lifecycle (P1-20, X-5, SYNC-1) against PostgreSQL with a *mocked* Meta (httpx.MockTransport).

* P1-20: scheduled revalidation of stored Meta credentials (``debug_token`` / Instagram Login probe): statuses, expiry
  only as reported, backoff on unavailable checks, notifications once per credential, overlap protection.
* X-5: credential generations: a check, sync job or ads run started with one credential never changes, expires or
  writes results for another (disconnect / reconnect / revocation between queueing, claim, the call and commit).
* SYNC-1: durable Facebook Page sync jobs: one active job per Page, duplicate delivery, retries, lease recovery and
  fencing, cancellation on disconnect.
* OAuth attempt ordering, ambiguous Ad Studio outcomes, API exposure (no secrets), migration roundtrip.

No live Meta call, no e-mail, no spend: every provider answer here is a synthetic fixture.
"""

from __future__ import annotations

import threading
from contextlib import ExitStack, contextmanager
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker, undefer

from app.core.tenancy import bind_workspace
from app.models import (
    AdsSyncRun, CredentialHealth, FacebookBusinessConnection, FacebookPage, FacebookPost, FacebookSyncJob, InstagramConnection,
    InstagramToken, Notification,
)
from app.services.common import utcnow
from app.services.credentials import health
from app.services.facebook import business, jobs as fb_jobs, sync as fb_sync
from app.services.facebook.provider import FacebookClient
from app.services.instagram.crypto import TokenCipher
from app.services.instagram.provider import InstagramClient

from .conftest import DEV_WORKSPACE, api
from .test_facebook import (  # noqa: F401 — fixtures
    APP_ID, APP_SECRET, PAGE2_ID, PAGE_ID, PAGE_TOKEN, FakeGraph, connect, fb_app, fb_client_as, owner, page_by_meta_id, run_sync,
)

# Real Meta synchronization only happens in live workspaces (demo_policy): these tests run in a live dev workspace.
pytestmark = [pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.usefixtures("live_dev_workspace")]

ALL_PAGE_SCOPES = ["pages_show_list", "pages_read_engagement", "pages_manage_posts", "pages_manage_engagement", "read_insights",
                   "pages_read_user_content"]
IG_TOKEN = "IG-LOGIN-TEST-TOKEN-0001"
ACCOUNT_MANAGERS = {"usr-mansi", "usr-rahul"}  # Owner + Admin of the dev workspace (accounts:manage)


class MetaGraph(FakeGraph):
    """FakeGraph + ``debug_token`` (app-token authenticated) and the Instagram Login ``/me`` probe.

    ``debug[input_token]`` is the ``data`` object (dict), an ``httpx.Response`` or an exception; ``on_debug`` runs
    while Meta is "answering" (to interleave a disconnect / reconnect with the in-flight check)."""

    def __init__(self) -> None:
        super().__init__()
        self.debug: dict[str, object] = {}
        self.on_debug = None
        self.ig_me: object = {"user_id": "17841400000000001", "username": "real_brand"}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.instagram.com":
            self.calls.append(request)
            item = self.ig_me
            if isinstance(item, Exception):
                raise item
            return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)
        if request.url.path.endswith("/debug_token"):
            self.calls.append(request)
            params = dict(request.url.params)
            assert params["access_token"].startswith(f"{APP_ID}|") or params["access_token"].startswith("1234567890|")  # app token only
            if self.on_debug is not None:
                hook, self.on_debug = self.on_debug, None
                hook()
            item = self.debug.get(params["input_token"], {"is_valid": True, "app_id": APP_ID, "scopes": ALL_PAGE_SCOPES, "expires_at": 0})
            if isinstance(item, Exception):
                raise item
            return item if isinstance(item, httpx.Response) else httpx.Response(200, json={"data": item})
        return super().handle(request)

    def debug_calls(self) -> int:
        return sum(1 for r in self.calls if r.url.path.endswith("/debug_token"))


@pytest.fixture
def graph() -> MetaGraph:  # overrides test_facebook.graph for every fixture built on it
    return MetaGraph()


def factories(app, graph: MetaGraph) -> health.Factories:
    settings = app.state.settings
    return health.Factories(facebook=lambda: FacebookClient(settings, transport=graph.transport, sleep=lambda _s: None),
                            instagram=lambda: InstagramClient(settings, transport=graph.transport, sleep=lambda _s: None),
                            cipher=lambda: TokenCipher.from_settings(settings))


def check(app, graph, kind: str, connection_id: str, *, now=None) -> str:
    target = health.Target(kind, connection_id, DEV_WORKSPACE)
    return health.check_target(app.state.session_factory, app.state.settings, factories(app, graph), target, now=now)


def row(connection, kind: str, connection_id: str) -> CredentialHealth | None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        found = s.scalar(select(CredentialHealth).where(CredentialHealth.kind == kind, CredentialHealth.connection_id == connection_id))
        if found is not None:
            s.expunge(found)
        return found


def page(connection, page_id: str) -> FacebookPage:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        p = s.get(FacebookPage, page_id, options=[undefer(FacebookPage.token_ciphertext)])
        s.expunge(p)
        return p


def notices(connection, event_type: str, entity_id: str) -> list[Notification]:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        return list(s.scalars(select(Notification).where(Notification.event_type == event_type, Notification.entity_id == entity_id)))


def jobs_of(connection, page_id: str) -> list[tuple]:
    return list(connection.execute(text("SELECT id, status, error_category, retry_count FROM facebook_sync_jobs WHERE page_id = :p "
                                        "ORDER BY queued_at, id"), {"p": page_id}).all())


@pytest.fixture
def pages(owner, connection):
    """Both test Pages connected (tokens stored encrypted); their post-connect jobs are left queued."""
    ids = connect(owner)
    first = page_by_meta_id(connection).id
    return first, next(i for i in ids if i != first)


# ======================================================================= P1-20: scheduled revalidation
def test_valid_page_token_is_recorded_without_an_invented_expiry(owner, graph, pages, connection):
    page_id, _ = pages
    now = utcnow()
    assert check(owner.app, graph, "facebook_page", page_id, now=now) == "valid"
    h = row(connection, "facebook_page", page_id)
    assert (h.status, h.method, h.expires_at, h.missing_scopes, h.consecutive_failures) == ("valid", "debug_token", None, [], 0)
    assert h.checked_at == now and h.next_check_at == now + timedelta(hours=24) and h.claimed_until is None
    assert h.credential_generation == page(connection, page_id).credential_generation
    # The row never holds a token (only ids, statuses and dates), and the debug_token call used the app token.
    assert PAGE_TOKEN not in str(connection.execute(text("SELECT row_to_json(c) FROM credential_health c")).all())
    assert notices(connection, "connection.reauth_required", page_id) == []


def test_revoked_page_token_flips_status_in_one_cycle_and_notifies_account_managers_once(owner, graph, pages, connection):
    """AC-P1-20a: an expired or revoked token flips status within one cycle and raises a notification."""
    page_id, _ = pages
    graph.debug[PAGE_TOKEN] = {"is_valid": False, "app_id": APP_ID, "error": {"code": 190, "message": "Session has expired"}}
    assert check(owner.app, graph, "facebook_page", page_id) == "invalid"
    p = page(connection, page_id)
    assert (p.status, p.last_error_code) == ("expired", "token_invalid")
    assert row(connection, "facebook_page", page_id).status == "invalid"
    sent = notices(connection, "connection.reauth_required", page_id)
    assert {n.recipient_member_id for n in sent} == ACCOUNT_MANAGERS
    assert all(f":g{p.credential_generation}:" in n.event_key for n in sent)  # keyed to this credential
    # The Page is no longer checked (it needs a reconnect), and a repeated answer never repeats the notice.
    assert all(t.connection_id != page_id for t in health.due_targets(Session(bind=connection), owner.app.state.settings, now=utcnow()))
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        target = health.Target("facebook_page", page_id, DEV_WORKSPACE)
        health.claim(s, target, utcnow())
        bind_workspace(s, DEV_WORKSPACE)
        health.apply(s, owner.app.state.settings, target, s.get(FacebookPage, page_id), health.Assessment("invalid", "debug_token"),
                     generation=p.credential_generation, name="x", now=utcnow())
        s.commit()
    assert len(notices(connection, "connection.reauth_required", page_id)) == len(ACCOUNT_MANAGERS)


def test_wrong_app_id_is_invalid(owner, graph, pages, connection):
    page_id, _ = pages
    graph.debug[PAGE_TOKEN] = {"is_valid": True, "app_id": "999", "scopes": ALL_PAGE_SCOPES}
    assert check(owner.app, graph, "facebook_page", page_id) == "invalid"


def test_lost_page_permission_needs_reconnect_and_says_which(owner, graph, pages, connection):
    page_id, _ = pages
    graph.debug[PAGE_TOKEN] = {"is_valid": True, "app_id": APP_ID, "scopes": [s for s in ALL_PAGE_SCOPES if s != "read_insights"]}
    assert check(owner.app, graph, "facebook_page", page_id) == "insufficient_permissions"
    h = row(connection, "facebook_page", page_id)
    assert h.missing_scopes == ["read_insights"] and h.error_code == "permission_missing"
    p = page(connection, page_id)
    assert p.status == "action_required" and "read_insights" in p.last_error and p.token_ciphertext is not None
    lost = notices(connection, "connection.permission_lost", page_id)
    assert {n.recipient_member_id for n in lost} == ACCOUNT_MANAGERS


@pytest.mark.parametrize("answer, code", [
    (httpx.Response(503, json={}), "unavailable"),
    (httpx.Response(400, json={"error": {"message": "rate", "type": "OAuthException", "code": 4}}), "rate_limited"),
    (httpx.Response(200, json={"data": "not-an-object"}), "bad_response"),
    (httpx.Response(400, json={"error": {"message": "bad app token", "type": "OAuthException", "code": 102}}), "inspection_refused"),
    (httpx.ReadTimeout("slow"), "unavailable"),
])
def test_a_failed_check_is_unavailable_and_never_invalidates_the_credential(owner, graph, pages, connection, answer, code):
    page_id, _ = pages
    graph.debug[PAGE_TOKEN] = answer
    before = page(connection, page_id)
    now = utcnow()
    assert check(owner.app, graph, "facebook_page", page_id, now=now) == "unavailable"
    h = row(connection, "facebook_page", page_id)
    assert (h.status, h.error_code, h.consecutive_failures, h.checked_at) == ("unavailable", code, 1, None)
    after = page(connection, page_id)
    assert (after.status, after.token_ciphertext, after.credential_generation) == (before.status, before.token_ciphertext,
                                                                                   before.credential_generation)
    assert h.next_check_at >= now + timedelta(seconds=300) and h.next_check_at <= now + timedelta(hours=24)
    assert notices(connection, "connection.reauth_required", page_id) == []


def test_unavailable_checks_back_off_and_honour_retry_after(owner, graph, pages, connection):
    page_id, _ = pages
    graph.debug[PAGE_TOKEN] = httpx.Response(503, json={})
    now = utcnow()
    check(owner.app, graph, "facebook_page", page_id, now=now)
    assert row(connection, "facebook_page", page_id).next_check_at == now + timedelta(seconds=300)
    later = now + timedelta(minutes=10)
    check(owner.app, graph, "facebook_page", page_id, now=later)
    assert row(connection, "facebook_page", page_id).next_check_at == later + timedelta(seconds=600)
    graph.debug[PAGE_TOKEN] = httpx.Response(429, json={"error": {"message": "x", "type": "OAuthException", "code": 4}},
                                             headers={"retry-after": "3000"})
    third = later + timedelta(minutes=20)
    check(owner.app, graph, "facebook_page", page_id, now=third)
    assert row(connection, "facebook_page", page_id).next_check_at == third + timedelta(seconds=3000)
    graph.debug.pop(PAGE_TOKEN)
    check(owner.app, graph, "facebook_page", page_id, now=third + timedelta(hours=1))
    h = row(connection, "facebook_page", page_id)
    assert (h.status, h.consecutive_failures) == ("valid", 0)


def test_expiring_uses_the_workspace_threshold_and_notifies_once_per_expiry(owner, graph, pages, connection):
    page_id, _ = pages
    now = utcnow()
    soon = int((now + timedelta(days=3)).timestamp())
    graph.debug[PAGE_TOKEN] = {"is_valid": True, "app_id": APP_ID, "scopes": ALL_PAGE_SCOPES, "expires_at": 0, "data_access_expires_at": soon}
    assert check(owner.app, graph, "facebook_page", page_id, now=now) == "expiring"
    h = row(connection, "facebook_page", page_id)
    assert h.expires_at is None and int(h.data_access_expires_at.timestamp()) == soon  # only what Meta reported
    assert page(connection, page_id).status == "connected"  # expiring is a warning, not a disconnect
    assert {n.recipient_member_id for n in notices(connection, "connection.token_expiring", page_id)} == ACCOUNT_MANAGERS
    check(owner.app, graph, "facebook_page", page_id, now=now + timedelta(days=1))
    assert len(notices(connection, "connection.token_expiring", page_id)) == len(ACCOUNT_MANAGERS)  # same expiry: no repeat
    # With a 2-day threshold (Settings → Notifications) the same token is simply valid.
    from app.models import WorkspaceSettings

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        ws = s.get(WorkspaceSettings, DEV_WORKSPACE)
        ws.notification_preferences = {**(ws.notification_preferences or {}), "thresholds": {"tokenExpiryDays": 2}}
        s.commit()
        assert health.expiry_days(s) == 2
    assert check(owner.app, graph, "facebook_page", page_id, now=now + timedelta(hours=1)) == "valid"  # ~2.96 days left


def test_a_reported_expiry_in_the_past_is_invalid(owner, graph, pages, connection):
    page_id, _ = pages
    past = int((utcnow() - timedelta(hours=1)).timestamp())
    graph.debug[PAGE_TOKEN] = {"is_valid": True, "app_id": APP_ID, "scopes": ALL_PAGE_SCOPES, "expires_at": past}
    assert check(owner.app, graph, "facebook_page", page_id) == "invalid"
    assert row(connection, "facebook_page", page_id).error_code == "token_expired"
    assert page(connection, page_id).status == "expired"


# ----------------------------------------------------------------------- business / Meta Ads credential
BUSINESS_TOKEN = "SYSTEM-USER-TEST-TOKEN-0001"
BUSINESS_SCOPES = ["business_management", "pages_show_list", "pages_read_engagement", "pages_manage_metadata", "pages_manage_posts",
                   "pages_manage_engagement", "read_insights", "pages_read_user_content", "ads_management", "ads_read", "leads_retrieval"]


@pytest.fixture
def business_row(owner, connection):
    """A connected Business Integration credential (also the workspace's Meta Ads credential) + its Page token."""
    settings = owner.app.state.settings
    cipher = TokenCipher.from_settings(settings)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        ct, kv = cipher.encrypt(BUSINESS_TOKEN)
        scopes = sorted(set(business.REQUIRED_SCOPES) | {business.ADS_SCOPE})
        s.add(FacebookBusinessConnection(workspace_id=DEV_WORKSPACE, business_id="80012", token_ciphertext=ct, token_key_version=kv,
                                         token_type="system_user", status="connected", scopes=scopes, granular_scopes={},
                                         pages=[], ad_accounts=[{"id": "42", "tasks": ["ADVERTISE"]}], forms=[], page_id=PAGE_ID, ad_account_id="42"))
        pct, pkv = cipher.encrypt(PAGE_TOKEN)
        s.add(FacebookPage(id="fbpg_biz0001", workspace_id=DEV_WORKSPACE, page_id=PAGE_ID, name="Business Page", status="connected",
                           connected_at=utcnow(), granted_scopes=ALL_PAGE_SCOPES, token_ciphertext=pct, token_key_version=pkv))
        s.commit()
    return scopes


def test_business_credential_revocation_drops_it_and_its_page_token_and_notifies(owner, graph, business_row, connection):
    graph.debug[BUSINESS_TOKEN] = {"is_valid": False, "app_id": APP_ID}
    assert check(owner.app, graph, "facebook_business", DEV_WORKSPACE) == "invalid"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        b = s.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert b.status == "expired" and b.token_ciphertext is None and b.credential_generation == 1
        p = s.get(FacebookPage, "fbpg_biz0001")
        assert p.token_ciphertext is None and p.credential_generation == 1
    assert {n.recipient_member_id for n in notices(connection, "connection.reauth_required", DEV_WORKSPACE)} == ACCOUNT_MANAGERS
    # The revoked workspace credential never falls back to the server-level (legacy) Meta Ads token.
    from app.services.ads import sync as ads_sync

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        legacy = owner.app.state.settings.model_copy(update={"meta_ads_access_token": "SERVER-LEVEL-LEGACY-TOKEN",
                                                             "meta_ads_workspace_id": DEV_WORKSPACE})
        with pytest.raises(business.BusinessAccessError):
            ads_sync.credentials(s, legacy, DEV_WORKSPACE, publish=True)
        with pytest.raises(business.BusinessAccessError):
            ads_sync.credentials(s, legacy, DEV_WORKSPACE)


def test_no_token_or_secret_reaches_logs_or_notifications(owner, graph, business_row, connection, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    page_id = "fbpg_biz0001"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        fb_jobs.enqueue(s, owner.app.state.settings, s.get(FacebookPage, page_id), trigger="manual", member_id=None)
        s.commit()
    graph.debug[PAGE_TOKEN] = {"is_valid": False, "app_id": APP_ID, "error": {"message": f"bad token {PAGE_TOKEN}"}}
    graph.debug[BUSINESS_TOKEN] = httpx.Response(500, json={"error": {"message": f"boom {BUSINESS_TOKEN}"}})
    check(owner.app, graph, "facebook_page", page_id)
    check(owner.app, graph, "facebook_business", DEV_WORKSPACE)
    job_id = next(j for j, s, *_ in jobs_of(connection, page_id) if s in ("queued", "stale", "cancelled"))
    run_job(owner.app, graph, job_id)
    texts = caplog.text + str(connection.execute(text("SELECT title, body, meta::text, event_key FROM notifications")).all()) \
        + str(connection.execute(text("SELECT row_to_json(c)::text FROM credential_health c")).all()) \
        + str(connection.execute(text("SELECT row_to_json(j)::text FROM facebook_sync_jobs j")).all())
    for secret in (PAGE_TOKEN, BUSINESS_TOKEN, APP_SECRET, f"{APP_ID}|"):
        assert secret not in texts


def test_business_credential_with_a_changed_grant_needs_a_reconnect(owner, graph, business_row, connection):
    graph.debug[BUSINESS_TOKEN] = {"is_valid": True, "app_id": APP_ID, "scopes": business_row + ["instagram_basic"]}
    assert check(owner.app, graph, "facebook_business", DEV_WORKSPACE) == "insufficient_permissions"
    assert row(connection, "facebook_business", DEV_WORKSPACE).error_code == "grant_changed"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert s.get(FacebookBusinessConnection, DEV_WORKSPACE).status == "expired"


def test_valid_business_credential_records_meta_reported_expiry_only(owner, graph, business_row, connection):
    far = int((utcnow() + timedelta(days=60)).timestamp())
    graph.debug[BUSINESS_TOKEN] = {"is_valid": True, "app_id": APP_ID, "scopes": business_row, "expires_at": 0, "data_access_expires_at": far}
    assert check(owner.app, graph, "facebook_business", DEV_WORKSPACE) == "valid"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        b = s.get(FacebookBusinessConnection, DEV_WORKSPACE)
        assert b.status == "connected" and b.expires_at is None and int(b.data_access_expires_at.timestamp()) == far


# --------------------------------------------------------------------------------- Instagram
@pytest.fixture
def ig_login(owner, connection):
    settings = owner.app.state.settings
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(InstagramConnection(id="igc_cred0001", workspace_id=DEV_WORKSPACE, ig_user_id="17841400000000001", username="real_brand",
                                  status="connected", granted_scopes=["instagram_business_basic"], connected_at=utcnow(),
                                  auth_mode="instagram_login", credential_generation=4))
        s.flush()
        ct, kv = TokenCipher.from_settings(settings).encrypt(IG_TOKEN)
        s.add(InstagramToken(connection_id="igc_cred0001", workspace_id=DEV_WORKSPACE, ciphertext=ct, key_version=kv, issued_at=utcnow(),
                             expires_at=utcnow() + timedelta(days=50)))
        s.commit()
    return "igc_cred0001"


def test_instagram_login_probe_valid_rejected_and_unavailable(owner, graph, ig_login, connection):
    assert check(owner.app, graph, "instagram", ig_login) == "valid"
    h = row(connection, "instagram", ig_login)
    assert h.method == "probe" and h.expires_at is not None  # the expiry Instagram returned when the token was issued
    graph.ig_me = httpx.Response(500, json={})
    assert check(owner.app, graph, "instagram", ig_login, now=utcnow() + timedelta(days=1)) == "unavailable"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert s.get(InstagramConnection, ig_login).status == "connected"
    graph.ig_me = httpx.Response(400, json={"error": {"message": "Invalid OAuth access token", "type": "OAuthException", "code": 190}})
    assert check(owner.app, graph, "instagram", ig_login, now=utcnow() + timedelta(days=2)) == "invalid"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert s.get(InstagramConnection, ig_login).status == "needs_reauth"
    sent = notices(connection, "connection.reauth_required", ig_login)
    assert {n.recipient_member_id for n in sent} == ACCOUNT_MANAGERS and all(":g4:" in n.event_key for n in sent)
    assert all(r.url.host == "graph.instagram.com" for r in graph.calls if "/me" in r.url.path)


# ------------------------------------------------------------------- X-5 for checks, overlap, switch
def test_a_check_of_a_credential_replaced_meanwhile_changes_nothing(owner, graph, pages, connection):
    """The Page is re-authorized while Meta answers about the old token: the old answer never touches the new one."""
    page_id, _ = pages
    graph.debug[PAGE_TOKEN] = {"is_valid": False, "app_id": APP_ID}

    def reconnect():
        connection.execute(text("UPDATE facebook_pages SET credential_generation = credential_generation + 1 WHERE id = :id"), {"id": page_id})

    graph.on_debug = reconnect
    assert check(owner.app, graph, "facebook_page", page_id) == "superseded"
    p = page(connection, page_id)
    assert p.status == "connected" and p.token_ciphertext is not None
    assert row(connection, "facebook_page", page_id).status == "unknown"
    assert notices(connection, "connection.reauth_required", page_id) == []


def test_a_claimed_credential_is_not_checked_twice_and_ticks_never_overlap(owner, graph, pages, connection, engine):
    page_id, _ = pages
    target = health.Target("facebook_page", page_id, DEV_WORKSPACE)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert health.claim(s, target, utcnow()) is True
        assert health.claim(s, target, utcnow()) is False  # another worker holds it
    assert check(owner.app, graph, "facebook_page", page_id) == "claimed_elsewhere" and graph.debug_calls() == 0
    with engine.connect() as other:  # a second scheduler holds the tick lock (separate database session)
        assert other.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": health.TICK_LOCK}).scalar()
        try:
            assert health.run_due_checks(owner.app.state.session_factory, owner.app.state.settings,
                                         factories=factories(owner.app, graph)) == {"skipped": "overlap"}
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": health.TICK_LOCK})
    assert graph.debug_calls() == 0


def test_the_tick_checks_due_credentials_and_respects_the_switch_and_batch(owner, graph, pages, connection):
    settings = owner.app.state.settings
    off = settings.model_copy(update={"credential_check_enabled": False})
    assert health.run_due_checks(owner.app.state.session_factory, off, factories=factories(owner.app, graph)) == {"skipped": "disabled"}
    one = settings.model_copy(update={"credential_check_batch_size": 1})
    assert health.run_due_checks(owner.app.state.session_factory, one, factories=factories(owner.app, graph)) == {"valid": 1}
    assert health.run_due_checks(owner.app.state.session_factory, settings, factories=factories(owner.app, graph)) == {"valid": 1}
    assert health.run_due_checks(owner.app.state.session_factory, settings, factories=factories(owner.app, graph)) == {}  # none due
    assert graph.debug_calls() == 2


def test_a_reconnected_credential_shows_unknown_and_is_checked_on_the_next_tick(owner, graph, pages, connection):
    page_id, _ = pages
    graph.debug[PAGE_TOKEN] = {"is_valid": True, "app_id": APP_ID, "scopes": ALL_PAGE_SCOPES[:-1]}
    check(owner.app, graph, "facebook_page", page_id)
    shown = next(p for p in owner.get(api("/facebook/status")).json()["pages"] if p["id"] == page_id)["credentialHealth"]
    assert shown["status"] == "insufficient_permissions"
    connection.execute(text("UPDATE facebook_pages SET credential_generation = credential_generation + 1, status = 'connected' "
                            "WHERE id = :id"), {"id": page_id})
    shown = next(p for p in owner.get(api("/facebook/status")).json()["pages"] if p["id"] == page_id)["credentialHealth"]
    assert shown["status"] == "unknown" and shown["missingScopes"] == []  # the old verdict is not shown for the new credential
    due = health.due_targets(Session(bind=connection), owner.app.state.settings, now=utcnow())
    assert any(t.connection_id == page_id for t in due)


def test_health_api_never_exposes_tokens_and_reads_unknown_before_the_first_check(owner, graph, pages, connection):
    body = owner.get(api("/facebook/status")).text
    for secret in (PAGE_TOKEN, "token_ciphertext", "ciphertext"):
        assert secret not in body
    statuses = [p["credentialHealth"] for p in owner.get(api("/facebook/status")).json()["pages"]]
    assert {h["status"] for h in statuses} == {"unknown"} and all(h["expiresAt"] is None for h in statuses)
    listed = owner.get(api("/connections")).json()["connections"]
    assert {c["credentialStatus"] for c in listed if c["platform"] == "facebook"} == {"unknown"}


# ================================================================================ SYNC-1: durable jobs
def run_job(app, graph, job_id: str, dispatched: list | None = None) -> str:
    settings = app.state.settings
    sink = dispatched if dispatched is not None else []
    return fb_jobs.execute_job(app.state.session_factory, settings,
                               client_factory=lambda: FacebookClient(settings, transport=graph.transport, sleep=lambda _s: None),
                               cipher_factory=lambda: TokenCipher.from_settings(settings),
                               dispatcher=lambda j, c=0.0: sink.append((j, c)), job_id=job_id)


def test_sync_route_returns_a_durable_job_and_never_queues_a_duplicate(owner, pages, connection):
    page_id, _ = pages
    connection.execute(text("UPDATE facebook_sync_jobs SET status = 'succeeded', finished_at = now()"))
    owner.app.state.dispatched.clear()
    first = owner.post(api(f"/facebook/pages/{page_id}/sync"))
    assert first.status_code == 202, first.text
    body = first.json()
    assert body["queued"] is True and body["jobId"].startswith("fbj_") and body["status"] == "queued" and body["deduplicated"] is False
    again = owner.post(api(f"/facebook/pages/{page_id}/sync")).json()
    assert again["jobId"] == body["jobId"] and again["deduplicated"] is True
    assert [j for j, _ in owner.app.state.dispatched] == [body["jobId"]]  # handed to the worker once
    shown = next(p for p in owner.get(api("/facebook/status")).json()["pages"] if p["id"] == page_id)["sync"]
    assert shown["active"]["id"] == body["jobId"] and shown["active"]["status"] == "queued"  # never "completed"


def test_the_database_refuses_a_second_active_job_for_a_page(pages, connection):
    page_id, _ = pages
    with pytest.raises(IntegrityError):
        with connection.begin_nested():
            connection.execute(text("INSERT INTO facebook_sync_jobs (id, workspace_id, page_id, credential_generation, trigger, status) "
                                    "VALUES ('fbj_dup', :w, :p, 0, 'manual', 'retrying')"), {"w": DEV_WORKSPACE, "p": page_id})


def test_a_job_runs_once_even_when_delivered_twice(owner, graph, pages, connection):
    page_id, _ = pages
    job_id = next(j for j, s, *_ in jobs_of(connection, page_id) if s == "queued")
    assert run_job(owner.app, graph, job_id) == "succeeded"
    calls = len(graph.calls)
    assert run_job(owner.app, graph, job_id) == "skipped" and len(graph.calls) == calls
    assert page(connection, page_id).last_synced_at is not None
    assert count_posts(connection, page_id) == 3  # two published + one scheduled, upserted once


def count_posts(connection, page_id: str) -> int:
    return connection.execute(text("SELECT count(*) FROM facebook_posts WHERE page_id = :p"), {"p": page_id}).scalar_one()


def test_transient_failures_retry_with_backoff_then_fail_visibly_and_notify(owner, graph, pages, connection):
    page_id, _ = pages
    owner.app.state.settings = owner.app.state.settings.model_copy(update={"facebook_job_max_retries": 1})
    job_id = next(j for j, s, *_ in jobs_of(connection, page_id) if s == "queued")
    connection.execute(text("UPDATE facebook_sync_jobs SET max_retries = 1 WHERE id = :id"), {"id": job_id})
    graph.fail[f"/{PAGE_ID}"] = [httpx.Response(503, json={})] * 10
    sent: list = []
    assert run_job(owner.app, graph, job_id, sent) == "retrying"
    job = connection.execute(text("SELECT status, retry_count, next_retry_at, error_category FROM facebook_sync_jobs WHERE id = :id"),
                             {"id": job_id}).one()
    assert job.status == "retrying" and job.retry_count == 1 and job.error_category == "unavailable" and job.next_retry_at > utcnow()
    assert len(sent) == 1 and sent[0][0] == job_id and sent[0][1] >= 1  # re-sent with a delay
    assert run_job(owner.app, graph, job_id) == "skipped"  # not due yet: an early redelivery does nothing
    connection.execute(text("UPDATE facebook_sync_jobs SET next_retry_at = now() - interval '1 second' WHERE id = :id"), {"id": job_id})
    assert run_job(owner.app, graph, job_id) == "failed"
    assert page(connection, page_id).status == "connected"  # an outage never disconnects the Page
    assert {n.recipient_member_id for n in notices(connection, "sync.failed", page_id)} == ACCOUNT_MANAGERS


def test_a_lost_worker_is_recovered_and_its_late_results_are_discarded(owner, graph, pages, connection):
    page_id, _ = pages
    settings = owner.app.state.settings
    job_id = next(j for j, s, *_ in jobs_of(connection, page_id) if s == "queued")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        _job, lost_token = fb_jobs.claim(s, settings, job_id)  # worker A claims, then disappears
        s.execute(text("UPDATE facebook_sync_jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id"), {"id": job_id})
        assert fb_jobs.reap_stale_jobs(s) == 1
        assert s.execute(text("SELECT status, error_category FROM facebook_sync_jobs WHERE id = :id"), {"id": job_id}).one() == \
            ("retrying", "worker_lost")
        _job, new_token = fb_jobs.claim(s, settings, job_id)  # worker B takes over
        assert new_token == lost_token + 1
        assert fb_jobs.still_claimed(s, job_id, new_token) and not fb_jobs.still_claimed(s, job_id, lost_token)
        s.commit()
    # Worker A wakes up and finishes its sync: fenced, nothing is written.
    outcome = run_sync(owner.app, page_id, generation=page(connection, page_id).credential_generation,
                       fence=lambda db: fb_jobs.still_claimed(db, job_id, lost_token))
    assert outcome == "fenced" and count_posts(connection, page_id) == 0 and page(connection, page_id).last_synced_at is None


def test_maintenance_resends_undelivered_and_due_jobs(owner, pages, connection):
    page_id, second = pages
    connection.execute(text("UPDATE facebook_sync_jobs SET queued_at = now() - interval '5 minutes', last_dispatched_at = NULL"))
    sent: list[str] = []
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert fb_jobs.dispatch_due_jobs(s, lambda j, c=0.0: sent.append(j)) == 2
        assert fb_jobs.dispatch_due_jobs(s, lambda j, c=0.0: sent.append(j)) == 0  # just re-sent
    assert sorted(sent) == sorted(j for p in (page_id, second) for j, *_ in jobs_of(connection, p))


# ----------------------------------------------------------------------- X-5 / SYNC-1 race windows
def test_disconnect_before_the_job_runs_cancels_it_without_calling_meta(owner, graph, pages, connection):
    page_id, _ = pages
    job_id = next(j for j, s, *_ in jobs_of(connection, page_id) if s == "queued")
    assert owner.delete(api(f"/facebook/pages/{page_id}")).status_code == 200
    assert [r for r in jobs_of(connection, page_id) if r[0] == job_id][0][1:3] == ("cancelled", "connection_disconnected")
    calls = len(graph.calls)
    assert run_job(owner.app, graph, job_id) == "skipped" and len(graph.calls) == calls


def test_reconnect_before_the_job_runs_makes_it_stale(owner, graph, pages, connection):
    page_id, _ = pages
    job_id = next(j for j, s, *_ in jobs_of(connection, page_id) if s == "queued")
    connect(owner)  # a new authorization stores a new token: a new credential generation
    statuses = {j: (s, c) for j, s, c, _ in jobs_of(connection, page_id)}
    assert statuses[job_id] == ("stale", "credential_changed")
    calls = len(graph.calls)
    assert run_job(owner.app, graph, job_id) == "skipped" and len(graph.calls) == calls
    assert sum(1 for s, _ in statuses.values() if s == "queued") == 1  # the new authorization queued its own first sync


def test_revocation_between_claim_and_the_first_call_sends_nothing(owner, graph, pages, connection):
    page_id, _ = pages
    settings = owner.app.state.settings
    job_id = next(j for j, s, *_ in jobs_of(connection, page_id) if s == "queued")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        job, token = fb_jobs.claim(s, settings, job_id)
        generation = job.credential_generation
        s.commit()
    connection.execute(text("UPDATE facebook_pages SET credential_generation = credential_generation + 1 WHERE id = :id"), {"id": page_id})
    calls = len(graph.calls)
    assert run_sync(owner.app, page_id, generation=generation, fence=lambda db: fb_jobs.still_claimed(db, job_id, token)) == "stale"
    assert len(graph.calls) == calls  # never called Meta with the revoked credential


def test_a_credential_change_during_the_sync_discards_its_results(owner, graph, pages, connection):
    """Disconnect / re-authorization while the worker is talking to Meta: nothing fetched with the old token is kept."""
    page_id, _ = pages
    generation = page(connection, page_id).credential_generation
    original = graph.handle

    def handle(request):
        if request.url.path.endswith(f"/{PAGE_ID}/posts"):
            connection.execute(text("UPDATE facebook_pages SET credential_generation = credential_generation + 1 WHERE id = :id"),
                               {"id": page_id})
        return original(request)

    graph.transport = httpx.MockTransport(handle)
    owner.app.state.facebook_transport = graph.transport
    assert run_sync(owner.app, page_id, generation=generation) == "stale"
    assert count_posts(connection, page_id) == 0 and page(connection, page_id).last_synced_at is None


RACE_WORKSPACE = "ws-u4-race"


@contextmanager
def committed_live_workspace(engine):
    """A committed live workspace for tests that need several real database sessions (deleted afterwards; its Pages,
    jobs and posts cascade). The rolled-back test transaction cannot be seen by other sessions."""
    from datetime import date

    from app.models import Workspace

    with Session(bind=engine) as s:
        s.add(Workspace(id=RACE_WORKSPACE, name="Unit 4 race", plan="Standard", timezone="Asia/Kolkata", currency="INR", is_demo=False,
                        reporting_start=date(2026, 12, 1), reporting_end=date(2026, 12, 31), reporting_label="Dec 2026",
                        baseline_start=date(2026, 11, 1), baseline_end=date(2026, 11, 30), baseline_label="Nov 2026",
                        last_synced_label="never"))
        s.commit()
    try:
        yield RACE_WORKSPACE
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM workspaces WHERE id = :w"), {"w": RACE_WORKSPACE})


def test_a_disconnect_during_a_running_sync_waits_and_nothing_survives_it(owner, engine):
    """Real concurrency (two database sessions, committed data): the worker holds the Page row while it talks to Meta,
    so a disconnect issued mid-sync waits for it, then removes what it stored; the job never writes after the
    disconnect (AC-X-5)."""
    settings = owner.app.state.settings
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    stack = ExitStack()
    page_id = "fbpg_race0002"
    workspace = stack.enter_context(committed_live_workspace(engine))
    with factory() as s:
        ct, kv = TokenCipher.from_settings(settings).encrypt(PAGE_TOKEN)
        s.add(FacebookPage(id=page_id, workspace_id=workspace, page_id=PAGE_ID, name="Race Page", status="connected",
                           connected_at=utcnow(), granted_scopes=ALL_PAGE_SCOPES, token_ciphertext=ct, token_key_version=kv))
        s.commit()
    graph = MetaGraph()
    in_call, release = threading.Event(), threading.Event()

    def handle(request):
        if request.url.path.endswith(f"/{PAGE_ID}/posts"):
            in_call.set()
            assert release.wait(10)
        return graph.handle(request)

    transport = httpx.MockTransport(handle)
    outcome: dict[str, object] = {}

    def worker():
        try:
            outcome["sync"] = fb_sync.run_page_sync(
                factory, settings, client_factory=lambda: FacebookClient(settings, transport=transport, sleep=lambda _s: None),
                cipher_factory=lambda: TokenCipher.from_settings(settings), page_id=page_id, generation=0)
        except Exception as exc:  # noqa: BLE001 — surfaced by the assertion below
            outcome["sync"] = exc

    def disconnect():
        with engine.begin() as c:  # what conn.disconnect does, in its order: lock the Page row first, then delete
            # (READ COMMITTED: the DELETE after the lock sees everything the worker committed before releasing it)
            c.execute(text("SELECT id FROM facebook_pages WHERE id = :id FOR UPDATE"), {"id": page_id})
            c.execute(text("DELETE FROM facebook_posts WHERE page_id = :id"), {"id": page_id})
            c.execute(text("UPDATE facebook_pages SET token_ciphertext = NULL, token_key_version = NULL, status = 'disconnected', "
                           "credential_generation = credential_generation + 1 WHERE id = :id"), {"id": page_id})
        outcome["disconnected_at"] = utcnow()

    sync_thread = threading.Thread(target=worker)
    try:
        sync_thread.start()
        assert in_call.wait(10)  # the worker is talking to Meta now
        with engine.connect() as c:
            c.execute(text("SET lock_timeout = '300ms'"))
            with pytest.raises(Exception, match="lock"):  # a disconnect cannot interleave with the running sync
                c.execute(text("UPDATE facebook_pages SET status = 'disconnected' WHERE id = :id"), {"id": page_id})
            c.rollback()
        disconnect_thread = threading.Thread(target=disconnect)
        disconnect_thread.start()
        disconnect_thread.join(timeout=0.5)
        assert disconnect_thread.is_alive()  # waiting for the worker
        release.set()
        sync_thread.join(timeout=20)
        disconnect_thread.join(timeout=20)
        assert outcome["sync"] == "ok" and "disconnected_at" in outcome
        with factory() as s:
            p = s.get(FacebookPage, page_id, options=[undefer(FacebookPage.token_ciphertext)])
            assert (p.status, p.token_ciphertext, p.credential_generation) == ("disconnected", None, 1)
            assert s.scalar(select(func.count()).select_from(FacebookPost).where(FacebookPost.page_id == page_id)) == 0
            assert p.last_synced_at is not None and p.last_synced_at < outcome["disconnected_at"]  # wrote only before it
        # A late redelivery of the same work does nothing now (the credential is gone).
        assert fb_sync.run_page_sync(factory, settings, client_factory=lambda: FacebookClient(settings, transport=transport),
                                     cipher_factory=lambda: TokenCipher.from_settings(settings), page_id=page_id, generation=0) == "stale"
    finally:
        release.set()
        sync_thread.join(timeout=20)
        with factory() as s:
            s.execute(text("DELETE FROM facebook_pages WHERE id = :id"), {"id": page_id})  # posts, comments, daily rows cascade
            s.commit()
        stack.close()


def test_a_disconnect_waits_only_briefly_for_a_running_sync_then_says_nothing_changed(owner, engine, monkeypatch):
    """Real concurrency: while a sync holds the Page row, a member's disconnect waits a bounded time (not until the
    sync ends), answers 409 ``connection_busy`` and changes nothing; once the row is free the disconnect works. Locks are
    taken business row first, then the Page, like every other credential path."""
    import time

    from app.api.routes import facebook as routes
    from app.services.facebook import connections as conn

    monkeypatch.setattr(routes, "DISCONNECT_LOCK_WAIT", "400ms")
    settings = owner.app.state.settings
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    page_id = "fbpg_race0003"
    stack = ExitStack()
    workspace = stack.enter_context(committed_live_workspace(engine))
    try:
        with factory() as s:
            ct, kv = TokenCipher.from_settings(settings).encrypt(PAGE_TOKEN)
            s.add(FacebookPage(id=page_id, workspace_id=workspace, page_id="707070", name="Busy Page", status="connected",
                               connected_at=utcnow(), granted_scopes=ALL_PAGE_SCOPES, token_ciphertext=ct, token_key_version=kv))
            s.commit()
        with factory() as sync_session, factory() as member:
            sync_session.get(FacebookPage, page_id, with_for_update=True)  # what run_page_sync holds while it talks to Meta
            bind_workspace(member, workspace)
            started = time.monotonic()
            with pytest.raises(routes.ConnectionBusyError) as busy:
                with routes.bounded_lock_wait(member):
                    business.connection(member, workspace, lock=True)
                    conn.get_page(member, page_id, lock=True)
            assert busy.value.code == "connection_busy" and busy.value.status_code == 409
            assert time.monotonic() - started < 5  # bounded: did not wait for the sync to finish
            with factory() as s:  # the refused attempt changed nothing
                p = s.get(FacebookPage, page_id, options=[undefer(FacebookPage.token_ciphertext)])
                assert (p.status, p.token_ciphertext is not None, p.credential_generation) == ("connected", True, 0)
            sync_session.rollback()  # the sync finishes
            with routes.bounded_lock_wait(member):  # now the disconnect gets the rows at once
                business.connection(member, workspace, lock=True)
                assert conn.get_page(member, page_id, lock=True).id == page_id
            member.rollback()
    finally:
        stack.close()


def test_concurrent_enqueues_from_two_sessions_create_one_job(owner, engine):
    """Real concurrency (two database sessions, committed data): the partial unique index + ON CONFLICT hold."""
    settings = owner.app.state.settings
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    page_id = "fbpg_race0001"
    stack = ExitStack()
    workspace = stack.enter_context(committed_live_workspace(engine))
    with factory() as s:
        s.add(FacebookPage(id=page_id, workspace_id=workspace, page_id="909090", name="Race Page", status="connected",
                           connected_at=utcnow(), granted_scopes=[], token_ciphertext="synthetic-ciphertext-not-a-token", token_key_version=1))
        s.commit()
    results: dict[str, fb_jobs.EnqueueResult] = {}
    try:
        first = factory()
        bind_workspace(first, workspace)
        results["a"] = fb_jobs.enqueue(first, settings, first.get(FacebookPage, page_id), trigger="manual", member_id=None)

        def second():
            with factory() as s:
                bind_workspace(s, workspace)
                results["b"] = fb_jobs.enqueue(s, settings, s.get(FacebookPage, page_id), trigger="sync_all", member_id=None)
                s.commit()

        worker = threading.Thread(target=second)
        worker.start()
        worker.join(timeout=1.0)
        assert worker.is_alive()  # waits on the uncommitted active job of the first session
        first.commit()
        first.close()
        worker.join(timeout=10)
        assert not worker.is_alive()
        assert results["a"].created and not results["b"].created and results["b"].job.id == results["a"].job.id
        with factory() as s:
            assert s.scalar(select(func.count()).select_from(FacebookSyncJob).where(FacebookSyncJob.page_id == page_id)) == 1
    finally:
        with factory() as s:
            s.execute(text("DELETE FROM facebook_pages WHERE id = :id"), {"id": page_id})  # jobs cascade
            s.commit()
        stack.close()


# ====================================================================== X-5: Meta Ads credential
def test_an_ads_run_queued_before_the_business_credential_changed_fetches_nothing(owner, business_row, connection):
    from app.services.ads import sync as ads_sync

    settings = owner.app.state.settings
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        run = ads_sync.enqueue(s, settings, DEV_WORKSPACE, kind="meta", trigger="manual", member_id=None).run
        assert run.credential_generation == 0
        s.get(FacebookBusinessConnection, DEV_WORKSPACE).credential_generation = 1  # reconnected meanwhile
        s.commit()
        run_id = run.id
    called: list = []
    ads_sync.execute_run(owner.app.state.session_factory, settings, run_id,
                         client_factory=lambda *a, **k: called.append(a) or (_ for _ in ()).throw(AssertionError("Meta called")))
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        done = s.get(AdsSyncRun, run_id)
        assert (done.status, done.error_code) == ("failed", "credential_changed") and called == []
    assert notices(connection, "ads.sync_failed", run_id) == []  # a superseded run is not an incident


def test_an_ads_run_that_steps_aside_is_rolled_back_and_is_not_an_incident(owner, business_row, connection, monkeypatch):
    """A reconnect waiting for the connection row makes the running sync stop (YieldWatch); nothing of the run is kept."""
    from app.services.ads import sync as ads_sync

    settings = owner.app.state.settings
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        run_id = ads_sync.enqueue(s, settings, DEV_WORKSPACE, kind="meta", trigger="manual", member_id=None).run.id
        s.commit()

    def give_way(self):
        raise ads_sync.SyncYielded()

    monkeypatch.setattr(ads_sync.YieldWatch, "check", give_way)

    class Client:  # every Meta call first asks the watch, like MetaAdsClient.get
        before_request = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def __getattr__(self, name):
            def call(*args, **kwargs):
                self.before_request()
                raise AssertionError("Meta was called after the run gave way")
            return call

    assert ads_sync.execute_run(owner.app.state.session_factory, settings, run_id, client_factory=Client) == "failed"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        done = s.get(AdsSyncRun, run_id)
        assert (done.status, done.error_code) == ("failed", "yielded")
    assert notices(connection, "ads.sync_failed", run_id) == []  # stepping aside is not an incident


def test_the_ads_sync_steps_aside_only_for_a_session_waiting_for_the_connection_row(engine):
    from app.services.ads import sync as ads_sync

    factory = sessionmaker(bind=engine)
    holder = factory()
    threads: list[threading.Thread] = []

    def wait_for_holder(label: str) -> None:
        with engine.connect() as c:
            c.execute(text("SET lock_timeout = '4s'"))
            try:
                c.execute(text(f"SELECT pg_advisory_xact_lock(424242) /* {label} */"))
            except Exception:  # noqa: BLE001 — times out once the test is done with it
                pass
            c.rollback()

    def start_waiter(label: str) -> None:
        t = threading.Thread(target=wait_for_holder, args=(label,))
        t.start()
        threads.append(t)
        with engine.connect() as c:
            for _ in range(100):
                if c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND pid <> pg_backend_pid() "
                                 "AND query LIKE :q"), {"q": f"%{label}%"}):
                    return
                c.rollback()
                threading.Event().wait(0.05)
        raise AssertionError("the waiter never started waiting")

    try:
        holder.execute(text("SELECT pg_advisory_xact_lock(424242)"))  # stands in for the run's row lock
        watch = ads_sync.YieldWatch(holder)
        watch.INTERVAL = 0
        watch.check()  # nobody waits
        start_waiter("ads_entities")
        watch.check()  # another writer (a lead webhook, an ad edit) never stops a sync
        start_waiter("facebook_business_connections")
        with pytest.raises(ads_sync.SyncYielded):
            watch.check()
        with pytest.raises(ads_sync.SyncYielded):
            watch.check()  # stays stopped: every later Meta call of the run stops too
    finally:
        holder.rollback()
        holder.close()
        for t in threads:
            t.join(timeout=10)


def test_a_facebook_reconnect_that_still_finds_the_connection_busy_says_so(owner, connection, monkeypatch):
    """After CALLBACK_LOCK_WAIT the callback gives up cleanly: nothing stored, a reason the page explains (not a 503)."""
    from urllib.parse import parse_qs, urlparse

    from sqlalchemy.exc import OperationalError

    from .test_facebook import callback

    class LockNotAvailable(Exception):
        sqlstate = "55P03"

    def busy(*args, **kwargs):
        raise OperationalError("SELECT ... FOR UPDATE", {}, LockNotAvailable())

    def meta(request):
        if request.url.path.endswith("oauth/access_token"):
            return httpx.Response(200, json={"access_token": "MOCK-BUSINESS-BUSY"})
        raise AssertionError(request.url.path)

    monkeypatch.setattr(business, "onboard", busy)
    owner.app.state.settings = owner.app.state.settings.model_copy(update={
        "facebook_auth_token_type": "system_user", "facebook_config_id": "9999"})
    owner.app.state.facebook_transport = httpx.MockTransport(meta)
    state = parse_qs(urlparse(owner.get(api("/facebook/connect-url")).json()["url"]).query)["state"][0]
    assert callback(owner, code="good-code", state=state) == {"facebook": "error", "reason": "connection_busy"}
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert s.get(FacebookBusinessConnection, DEV_WORKSPACE) is None


def test_a_rejected_ads_token_expires_the_business_credential_only_while_it_is_current(owner, business_row, connection):
    settings = owner.app.state.settings
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        business.expire_if_current(s, settings, DEV_WORKSPACE, BUSINESS_TOKEN, generation=7)  # an older run's error
        assert s.get(FacebookBusinessConnection, DEV_WORKSPACE).status == "connected"
        business.expire_if_current(s, settings, DEV_WORKSPACE, BUSINESS_TOKEN, generation=0)  # the current credential
        assert s.get(FacebookBusinessConnection, DEV_WORKSPACE).status == "expired"


# ================================================================================ OAuth attempt order
def test_an_older_page_authorization_finishing_later_never_overwrites_a_newer_one(owner, pages, connection):
    from app.services.facebook import connections as conn

    page_id, _ = pages
    settings = owner.app.state.settings
    cipher = TokenCipher.from_settings(settings)
    newer = utcnow()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        data = {"id": PAGE_ID, "name": "Eko Test Page", "access_token": "NEWER-PAGE-TOKEN"}
        stored_page, stored = conn.save_page(s, settings, cipher, workspace_id=DEV_WORKSPACE, member_id="usr-mansi", now=newer, data=data,
                                             scopes=ALL_PAGE_SCOPES, attempt_at=newer)
        assert stored
        generation = stored_page.credential_generation
        old = {"id": PAGE_ID, "name": "Eko Test Page", "access_token": "OLDER-PAGE-TOKEN"}
        _, stored = conn.save_page(s, settings, cipher, workspace_id=DEV_WORKSPACE, member_id="usr-mansi", now=newer + timedelta(seconds=5),
                                   data=old, scopes=ALL_PAGE_SCOPES, attempt_at=newer - timedelta(minutes=2))
        assert stored is False
        p = s.get(FacebookPage, page_id)
        assert cipher.decrypt(p.token_ciphertext, p.token_key_version) == "NEWER-PAGE-TOKEN" and p.credential_generation == generation
        s.commit()


def test_an_older_instagram_authorization_finishing_later_is_ignored(owner, ig_login, connection):
    from app.services.instagram import connections as ig_conn

    settings = owner.app.state.settings
    cipher = TokenCipher.from_settings(settings)
    now = utcnow()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.get(InstagramConnection, ig_login).credential_attempt_at = now
        s.flush()
        kept = ig_conn._save_connection(s, cipher, workspace_id=DEV_WORKSPACE, member_id="usr-mansi", now=now, ig_user_id="17841400000000001",
                                        profile={"username": "real_brand"}, scoped_id=None, scopes=["instagram_business_basic"],
                                        token="OLDER-IG-TOKEN", expires=None, via="Instagram Login",
                                        provenance=ig_conn.Provenance("instagram_login"), attempt_at=now - timedelta(minutes=1))
        assert kept is None
        token = s.get(InstagramToken, ig_login)
        assert cipher.decrypt(token.ciphertext, token.key_version) == IG_TOKEN
        assert s.get(InstagramConnection, ig_login).credential_generation == 4


# ===================================================================== ambiguous Ad Studio outcomes
def test_an_unconfirmed_meta_write_is_recorded_as_unresolved_and_never_resent(connection, db_url, live_dev_workspace):
    from .test_ads_studio_api import LIVE, declare, make_draft
    from .test_ads_studio_rules import PNG, FakeMeta

    class TimeoutOnAds(FakeMeta):
        def handle(self, request):
            if request.url.path.endswith("act_42/ads"):
                self.requests.append((request.method, "act_42/ads", None, request))
                raise httpx.ReadTimeout("no answer")
            return super().handle(request)

    from fastapi.testclient import TestClient

    from app.main import create_app

    from .conftest import make_settings, sign_in

    meta = TimeoutOnAds()
    app = create_app(make_settings(db_url, **LIVE))
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    app.state.ads_studio_meta_transport = meta.transport
    with TestClient(app) as raw:
        admin = sign_in(app, raw, connection, user_id="usr_test_usr-rahul")
        d = make_draft(admin, targeting={"districts": [], "villageCodes": []})
        admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
        declare(admin, d["id"])
        out = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish")).json()
        assert out["status"] == "unresolved" and out["mode"] == "live" and out["canActivate"] is False
        assert "may or may not have been applied" in out["error"] and "will not resend" in out["error"]
        sent = len(meta.requests)
        assert sum(1 for r in meta.requests if r[1] == "act_42/ads") == 1  # the ambiguous write was sent once
        assert admin.post(api(f"/ads/studio/drafts/{d['id']}/publish")).status_code == 409  # never resent
        assert admin.post(api(f"/ads/studio/drafts/{d['id']}/activate"), json={"confirmDailyBudget": 400}).status_code == 409
        assert len(meta.requests) == sent


def test_a_connection_error_before_sending_is_a_definite_failure_not_unresolved(provider_write_scope):
    from app.services.ads.studio.meta import MetaConfig, MetaPublishError, MetaStudioClient

    def refuse(request):
        raise httpx.ConnectError("refused")

    def drop(request):
        raise httpx.RemoteProtocolError("dropped")

    cfg = MetaConfig(token="synthetic", api_version="v26.0", account_id="act_42", page_id="page_1")
    with MetaStudioClient(cfg, transport=httpx.MockTransport(refuse)) as client, pytest.raises(MetaPublishError) as refused:
        client.set_status("1", "PAUSED")
    assert refused.value.ambiguous is False
    with MetaStudioClient(cfg, transport=httpx.MockTransport(drop)) as client, pytest.raises(MetaPublishError) as dropped:
        client.set_status("1", "PAUSED")
    assert dropped.value.ambiguous is True
    with MetaStudioClient(cfg, transport=httpx.MockTransport(drop)) as client, pytest.raises(MetaPublishError) as read:
        client.campaign_insights("1")
    assert read.value.ambiguous is False  # a read changes nothing on Meta


# ======================================================================== migration roundtrip
def test_migration_keeps_credentials_and_refuses_to_downgrade_over_unresolved_ad_operations(engine, db_url, monkeypatch):
    """Upgrade keeps existing tokens with no reconnect (generation 0, attempt NULL). The downgrade is refused while an
    Ad Studio operation is unresolved, changing nothing; once a person recorded the verified outcome it runs, keeping the
    evidence; the re-upgrade leaves no schema drift. No provider call is possible meanwhile (HTTP is disabled)."""
    from alembic import command
    from alembic.util.exc import CommandError
    from sqlalchemy import inspect

    from .conftest import alembic_config

    def no_network(*_a, **_k):
        raise AssertionError("a migration must never call a provider")

    monkeypatch.setattr(httpx.Client, "send", no_network)
    monkeypatch.setattr(httpx.AsyncClient, "send", no_network)
    cfg = alembic_config(db_url)
    draft, page = "asd_mig0001", "fbpg_mig0001"
    command.downgrade(cfg, "f3b8d1a6c2e4")
    try:
        with engine.begin() as c:
            assert {"facebook_sync_jobs", "credential_health"}.isdisjoint(inspect(c).get_table_names())
            c.execute(text("INSERT INTO facebook_pages (id, workspace_id, page_id, name, status, connected_at, granted_scopes, token_ciphertext, "
                           "token_key_version) VALUES (:p, :w, '808080', 'Kept Page', 'connected', now(), '[]', 'kept-ciphertext', 1)"),
                      {"p": page, "w": DEV_WORKSPACE})
        command.upgrade(cfg, "a7c3e9d1f5b2")  # this test covers the Unit 4 guard; Unit 5's is in tests/test_ads_safety.py
        with engine.begin() as c:
            kept = c.execute(text("SELECT status, token_ciphertext, credential_generation, credential_attempt_at FROM facebook_pages "
                                  "WHERE id = :p"), {"p": page}).one()
            assert tuple(kept) == ("connected", "kept-ciphertext", 0, None)  # existing credential kept, no reconnect needed
            c.execute(text("INSERT INTO facebook_sync_jobs (id, workspace_id, page_id, credential_generation, trigger, status) "
                           "VALUES ('fbj_mig0001', :w, :p, 0, 'webhook', 'queued')"), {"w": DEV_WORKSPACE, "p": page})
            evidence = '{"unresolved": {"operation": "activate", "detail": "Meta did not respond in time."}}'
            c.execute(text("INSERT INTO ads_studio_drafts (id, workspace_id, mode, status, error, result, meta_ids) VALUES "
                           "(:d, :w, 'live', 'unresolved', 'Meta did not confirm', CAST(:r AS jsonb), '{\"campaign_id\": \"c1\"}')"),
                      {"d": draft, "w": DEV_WORKSPACE, "r": evidence})

        # 1. Refused, before any change.
        with pytest.raises((CommandError, RuntimeError), match="Refusing to downgrade below a7c3e9d1f5b2.*asd_mig0001"):
            command.downgrade(cfg, "f3b8d1a6c2e4")
        # 2. Database and evidence intact.
        with engine.connect() as c:
            # a7c3e9d1f5b2 is on V1's migration branch. Main's branch (head d5f1b7c3e9a2) stays applied below the merge
            # revision cab2b6bc41aa, so alembic_version holds one row per branch.
            assert set(c.execute(text("SELECT version_num FROM alembic_version")).scalars()) == {"a7c3e9d1f5b2", "d5f1b7c3e9a2"}
            assert {"facebook_sync_jobs", "credential_health"} <= set(inspect(c).get_table_names())
            row = c.execute(text("SELECT status, error, result, meta_ids FROM ads_studio_drafts WHERE id = :d"), {"d": draft}).one()
            assert (row.status, row.error, row.result["unresolved"]["operation"], row.meta_ids) == \
                ("unresolved", "Meta did not confirm", "activate", {"campaign_id": "c1"})
            assert c.execute(text("SELECT token_ciphertext FROM facebook_pages WHERE id = :p"), {"p": page}).scalar() == "kept-ciphertext"
            assert c.execute(text("SELECT status FROM facebook_sync_jobs WHERE id = 'fbj_mig0001'")).scalar() == "queued"

        # A person verified the outcome in Ads Manager and recorded it (docs/OPERATIONS.md): evidence kept.
        with engine.begin() as c:
            c.execute(text("UPDATE ads_studio_drafts SET status = 'active', result = result || jsonb_build_object('manual_resolution', "
                           "jsonb_build_object('outcome', 'active', 'verified_in', 'Meta Ads Manager', 'verified_by', 'test operator')) "
                           "WHERE id = :d AND status = 'unresolved'"), {"d": draft})
        # 3. Now the downgrade runs.
        command.downgrade(cfg, "f3b8d1a6c2e4")
        with engine.connect() as c:
            assert set(c.execute(text("SELECT version_num FROM alembic_version")).scalars()) == {"f3b8d1a6c2e4", "d5f1b7c3e9a2"}
            assert {"facebook_sync_jobs", "credential_health"}.isdisjoint(inspect(c).get_table_names())
            row = c.execute(text("SELECT status, result FROM ads_studio_drafts WHERE id = :d"), {"d": draft}).one()
            assert row.status == "active" and "unresolved" in row.result and row.result["manual_resolution"]["verified_by"] == "test operator"
            assert c.execute(text("SELECT token_ciphertext FROM facebook_pages WHERE id = :p"), {"p": page}).scalar() == "kept-ciphertext"
    finally:
        # 4. Re-upgrade, and the models match the schema (no drift).
        command.upgrade(cfg, "head")
        with engine.begin() as c:
            # The Unit 5 upgrade carried the recorded resolution into the operation journal (manually_resolved): evidence kept.
            carried = c.execute(text("SELECT state, resolution->>'kind' FROM ads_operations WHERE draft_id = :d"), {"d": draft}).all()
            assert [tuple(r) for r in carried] in ([], [("manually_resolved", "human")])
            c.execute(text("DELETE FROM ads_operations WHERE draft_id = :d"), {"d": draft})
            c.execute(text("DELETE FROM facebook_pages WHERE id = :p"), {"p": page})
            c.execute(text("DELETE FROM ads_studio_drafts WHERE id = :d"), {"d": draft})
    command.check(cfg)
    with engine.connect() as c:
        assert set(c.execute(text("SELECT version_num FROM alembic_version")).scalars()) == {"d4f6b8c0e2a5"}
