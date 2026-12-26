"""ADS-OAUTH-1 — the Ads connection status comes from the workspace's own Facebook business connection (or the legacy
server token only for the workspace that owns it), never from an env variable alone: Ads Reports flags, /ads/status,
the agents' ``meta_ads`` source and the ops watchdog agree. Stored data never makes a broken connection look healthy.
Synthetic data only; no network call."""
from __future__ import annotations

from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import runner
from app.agents.sources import check_source
from app.core.tenancy import bind_workspace
from app.models import AgentAction
from app.models.facebook_business import FacebookBusinessConnection
from app.services.ads import sync
from app.services.common import utcnow
from app.services.facebook import business
from app.services.instagram.crypto import TokenCipher

from .conftest import DEV_WORKSPACE, api, make_settings

pytestmark = pytest.mark.usefixtures("live_dev_workspace")

FERNET_KEY = Fernet.generate_key().decode()
OTHER_WS = "ws-oauth-status-other"


def settings_for(db_url: str, **overrides):
    base = dict(instagram_app_id="2220003", instagram_app_secret="test-instagram-app-secret-st-0001",
                instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback", instagram_graph_api_version="v26.0",
                instagram_token_encryption_key=FERNET_KEY, meta_ads_access_token=None, meta_ads_workspace_id=None,
                meta_ads_account_ids=[])
    base.update(overrides)
    return make_settings(db_url, **base)


@pytest.fixture
def oauth_client(connection, db_url):
    """Owner client of an app created with ``settings_for`` (empty legacy Meta env), so CSRF/session keys stay stable."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.main import create_app

    from .conftest import sign_in

    app = create_app(settings_for(db_url))
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    with TestClient(app) as test_client:
        yield sign_in(app, test_client, connection, user_id="usr_test_usr-mansi")


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


def add_business(db: Session, *, status: str = "connected", ad_account: str | None = "5550000000000042",
                 scopes: tuple[str, ...] = ("ads_read", "business_management"), expires_in: timedelta | None = None,
                 tasks: list[str] | None = None) -> FacebookBusinessConnection:
    token, version = TokenCipher(FERNET_KEY, 1).encrypt("MOCK-SYSTEM-CREDENTIAL")
    row = FacebookBusinessConnection(
        workspace_id=DEV_WORKSPACE, business_id="88001", token_ciphertext=token, token_key_version=version, token_type="system_user",
        status=status, scopes=list(scopes), granular_scopes={}, pages=[],
        ad_accounts=[{"id": ad_account, "tasks": tasks or ["ANALYZE"]}] if ad_account else [], page_id="5550000000000031",
        ad_account_id=ad_account, forms=[], forms_sync={},
        expires_at=(utcnow() + expires_in) if expires_in is not None else None)
    db.add(row)
    db.flush()
    return row


# ------------------------------------------------------------------------------------------- source_state
def test_business_connection_with_empty_env_is_connected(ws, db_url):
    add_business(ws)
    state = sync.source_state(ws, settings_for(db_url), DEV_WORKSPACE)
    assert state == {"configured": True, "via": "workspace", "status": "connected", "accountId": "act_5550000000000042", "reason": None}


@pytest.mark.parametrize(("kwargs", "reason"), [
    ({"expires_in": timedelta(hours=-1)}, "Reauthorize"),
    ({"status": "expired"}, "Reauthorize"),
    ({"ad_account": None}, "Page-only"),
    ({"scopes": ("business_management",)}, "missing required permissions"),
    ({"tasks": ["CREATE_CONTENT"]}, "required task"),
])
def test_broken_business_connection_needs_attention(ws, db_url, kwargs, reason):
    add_business(ws, **kwargs)
    state = sync.source_state(ws, settings_for(db_url), DEV_WORKSPACE)
    assert state["configured"] is False and state["via"] == "workspace" and state["status"] == "needs_attention"
    assert reason in state["reason"]


def test_disconnected_business_is_not_connected_even_with_an_owned_env_token(ws, db_url):
    add_business(ws, status="disconnected")
    settings = settings_for(db_url, meta_ads_access_token=SecretStr("MOCK-ENV-TOKEN"), meta_ads_workspace_id=DEV_WORKSPACE,
                            meta_ads_account_ids=["act_1"])
    state = sync.source_state(ws, settings, DEV_WORKSPACE)
    assert state["status"] == "not_connected" and state["via"] == "workspace" and state["configured"] is False


def test_env_token_only_counts_for_the_workspace_that_owns_it(ws, db_url):
    owned = settings_for(db_url, meta_ads_access_token=SecretStr("MOCK-ENV-TOKEN"), meta_ads_workspace_id=DEV_WORKSPACE,
                         meta_ads_account_ids=["act_1"])
    assert sync.source_state(ws, owned, DEV_WORKSPACE) == {"configured": True, "via": "server", "status": "connected",
                                                            "accountId": "act_1", "reason": None}
    other = owned.model_copy(update={"meta_ads_workspace_id": OTHER_WS})
    assert sync.source_state(ws, other, DEV_WORKSPACE)["status"] == "not_connected"


def test_nothing_configured_is_not_connected(ws, db_url):
    assert sync.source_state(ws, settings_for(db_url), DEV_WORKSPACE) == {
        "configured": False, "via": None, "status": "not_connected", "accountId": None, "reason": None}


# ------------------------------------------------------------------------------------------- agents + watchdog
def test_agent_meta_ads_source_uses_the_workspace_connection(ws, db_url):
    settings = settings_for(db_url)
    assert check_source(ws, settings, "meta_ads")["ok"] is False
    row = add_business(ws)
    source = check_source(ws, settings, "meta_ads")
    assert source["ok"] is True and "Facebook Login for Business" in source["detail"]
    row.status = "expired"
    ws.flush()
    source = check_source(ws, settings, "meta_ads")
    assert source["ok"] is False and "needs attention" in source["detail"]
    assert "META_ADS_ACCESS_TOKEN" not in source["detail"]


def test_watchdog_alerts_on_a_connection_that_needs_attention(ws, db_url):
    settings = settings_for(db_url)
    add_business(ws, expires_in=timedelta(hours=-2))
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "ops_watchdog")
    assert run.status == "succeeded", run.error
    assert run.context_snapshot["metaAds"]["connection"]["status"] == "needs_attention"
    assert run.context_snapshot["metaAds"]["configured"] is False
    fingerprints = set(ws.scalars(select(AgentAction.fingerprint).where(AgentAction.run_id == run.id)))
    assert "ads_connection_attention:act_5550000000000042" in fingerprints


def test_watchdog_is_quiet_for_a_healthy_connection(ws, db_url):
    add_business(ws)
    run = runner.run_agent(ws, settings_for(db_url), DEV_WORKSPACE, "ops_watchdog")
    assert run.context_snapshot["metaAds"]["configured"] is True
    assert not [f for f in ws.scalars(select(AgentAction.fingerprint).where(AgentAction.run_id == run.id)) if f.startswith("ads_connection")]


# ------------------------------------------------------------------------------------------- API
def test_reports_and_status_follow_the_workspace_connection(client, connection, db_url):
    client.app.state.settings = settings_for(db_url)
    assert client.get(api("/ads/overview")).json()["configured"] is False
    status = client.get(api("/ads/status")).json()
    assert status["connection"]["status"] == "not_connected" and status["connection"]["configured"] is False
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        add_business(db)
        db.commit()
    assert client.get(api("/ads/overview")).json()["configured"] is True
    assert client.get(api("/ads/performance")).json()["configured"] is True
    conn = client.get(api("/ads/status")).json()["connection"]
    assert conn["status"] == "connected" and conn["via"] == "workspace" and conn["accountId"] == "act_5550000000000042"


def test_reports_ignore_an_env_token_owned_by_another_workspace(client, db_url):
    client.app.state.settings = settings_for(db_url, meta_ads_access_token=SecretStr("MOCK-ENV-TOKEN"), meta_ads_workspace_id=OTHER_WS,
                                             meta_ads_account_ids=["act_1"])
    assert client.get(api("/ads/overview")).json()["configured"] is False
    assert client.get(api("/ads/status")).json()["connection"]["status"] == "not_connected"


# ------------------------------------------------------------------------------------------- ADS-OAUTH-4: ad identity
PAGE = "5550000000000031"
ACTOR = "17840000000000031"


def add_identity(db: Session, *, tasks: list[str], scopes: tuple[str, ...] = ("ads_read", "ads_management", "business_management"),
                 actor: str | None = ACTOR) -> FacebookBusinessConnection:
    row = add_business(db, tasks=tasks, scopes=scopes)
    row.pages = [{"id": PAGE, "name": "Synthetic Sakhi Page", "tasks": []}]
    row.instagram_actors = [{"id": ACTOR, "username": "synthetic_ig"}]
    row.instagram_actor_id = actor
    db.flush()
    return row


def test_ad_identity_comes_from_the_business_connection_only(ws, db_url):
    from app.services.facebook import business

    assert business.ad_identity(ws, DEV_WORKSPACE) is None
    row = add_identity(ws, tasks=["ADVERTISE"])
    assert business.ad_identity(ws, DEV_WORKSPACE) == {
        "page_id": PAGE, "page_name": "Synthetic Sakhi Page", "ad_account_id": "act_5550000000000042",
        "instagram_actor_id": ACTOR, "instagram_username": "synthetic_ig"}
    row.instagram_actor_id = "17849999999999999"  # no longer among the Page-linked accounts → not offered
    ws.flush()
    assert business.ad_identity(ws, DEV_WORKSPACE)["instagram_actor_id"] is None
    row.status = "disconnected"
    ws.flush()
    assert business.ad_identity(ws, DEV_WORKSPACE) is None


def _draft_body(platform: str) -> dict:
    from app.services.ads.studio import rules

    copy = rules.caption_to_copy(3)
    return {"brief": {"objective": "leads", "angle": "women_first"}, "platform": platform,
            "copy": {"headlineLine1": copy["headline_line1"], "headlineLine2": "", "subheading": copy["subheading"],
                     "primaryText": copy["primary_text"], "description": copy["description"], "bullets": copy["bullets"],
                     "ctaText": copy["cta_text"], "source": "locked_caption", "captionIndex": 3},
            "targeting": {"districts": ["Testpur"], "villageCodes": [], "dailyBudget": 400, "gender": "female"},
            "destination": {"url": "kiosk.eko.in/signup", "number": None}, "targetCpa": 150}


@pytest.mark.parametrize("tasks", [["ADVERTISE"], ["ANALYZE"]])
def test_studio_preview_names_the_workspace_page_and_instagram_identity(oauth_client, connection, tasks):
    client = oauth_client
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        add_identity(db, tasks=tasks)
        db.commit()
    caps = client.get(api("/ads/studio/options")).json()["capabilities"]
    assert caps["facebookPage"] == {"id": PAGE, "name": "Synthetic Sakhi Page"}
    assert caps["instagramIdentity"] == {"id": ACTOR, "username": "synthetic_ig"}
    # Publishing needs ADVERTISE or MANAGE; an ANALYZE-only account names no publish account (nothing is invented).
    assert caps.get("adAccountId") == ("act_5550000000000042" if tasks == ["ADVERTISE"] else None)
    both = client.post(api("/ads/studio/drafts"), json=_draft_body("both"))
    assert both.status_code == 201, both.text
    spec = both.json()["payload"]["ad_creative"]["object_story_spec"]
    assert spec["page_id"] == PAGE and spec["instagram_user_id"] == ACTOR
    assert "META_ADS_PAGE_ID" not in str(both.json()["payload"])
    fb_only = client.post(api("/ads/studio/drafts"), json=_draft_body("facebook")).json()["payload"]["ad_creative"]["object_story_spec"]
    assert fb_only["page_id"] == PAGE and "instagram_user_id" not in fb_only
    ig_only = client.post(api("/ads/studio/drafts"), json=_draft_body("instagram")).json()["payload"]
    assert ig_only["ad_creative"]["object_story_spec"]["instagram_user_id"] == ACTOR
    assert ig_only["ad_set"]["targeting"]["publisher_platforms"] == ["instagram"]


def test_preview_matches_what_publish_sends(ws, db_url):
    """The preview body equals the body publish builds for the same identity (publish adds the live-verified actor)."""
    from app.services.ads.studio import publish as publish_mod, service

    add_identity(ws, tasks=["ADVERTISE"])
    settings = sync.credentials(ws, settings_for(db_url), DEV_WORKSPACE, publish=True)
    draft = service.create_draft(ws, settings, member_id="usr-mansi", brief={"objective": "leads", "angle": "women_first"},
                                 copy=_service_copy(), targeting_in=_service_targeting(), destination={"url": "kiosk.eko.in/signup"},
                                 target_cpa=150, platform="both")
    preview = draft.payload
    service._rebuild_payload(draft, settings)            # the publish path: no identity injected …
    body = draft.payload
    body["ad_creative"]["object_story_spec"]["instagram_user_id"] = ACTOR   # … then publish adds the verified actor
    assert publish_mod.platform_of(body) == "both"
    assert body == preview


def _service_copy() -> dict:
    from app.services.ads.studio import rules

    copy = rules.caption_to_copy(3)
    return {**copy, "headline_line2": "", "source": "locked_caption", "caption_index": 3}


def _service_targeting() -> dict:
    return {"districts": ["Testpur"], "village_codes": [], "daily_budget": 400, "gender": "female", "age_min": 21, "age_max": 45,
            "placements": "advantage", "schedule_days": 7}


# ------------------------------------------------------------------------------------------- ADS-OAUTH-2: Pixel
PIXEL = "5550000000000077"


def add_pixel(db: Session, *, listed: bool = True) -> FacebookBusinessConnection:
    row = add_identity(db, tasks=["ADVERTISE"])
    row.pixels = [{"id": PIXEL, "name": "Synthetic site"}] if listed else []
    row.pixel_id = PIXEL
    db.flush()
    return row


def _pixel_draft(db: Session, settings):
    from app.services.ads.studio import service

    return service.create_draft(db, settings, member_id="usr-mansi", brief={"objective": "leads", "angle": "women_first"},
                                copy=_service_copy(), targeting_in=_service_targeting(), destination={"url": "kiosk.eko.in/signup"},
                                target_cpa=150, platform="facebook")


def test_selected_pixel_drives_website_conversion_ads(ws, db_url):
    add_pixel(ws)
    settings = sync.credentials(ws, settings_for(db_url), DEV_WORKSPACE, publish=True)
    assert settings.meta_ads_pixel_id == PIXEL
    draft = _pixel_draft(ws, settings)
    assert draft.payload["ad_set"]["promoted_object"] == {"pixel_id": PIXEL, "custom_event_type": "LEAD"}


def test_unlisted_pixel_is_never_used_and_env_pixel_is_ignored(ws, db_url):
    add_pixel(ws, listed=False)
    settings = sync.credentials(ws, settings_for(db_url, meta_ads_pixel_id="9990000000000001"), DEV_WORKSPACE, publish=True)
    assert settings.meta_ads_pixel_id is None


@pytest.mark.parametrize(("listed", "ok"), [([{"id": PIXEL, "name": "Synthetic site"}], True), ([], False)])
def test_publish_rechecks_the_pixel_with_meta(ws, db_url, listed, ok):
    import httpx

    from app.services.ads.studio import service

    add_pixel(ws)
    settings = sync.credentials(ws, settings_for(db_url), DEV_WORKSPACE, publish=True)
    draft = _pixel_draft(ws, settings)
    seen: list[tuple[str, str]] = []

    def meta(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        assert request.url.path.endswith("/act_5550000000000042/adspixels")
        return httpx.Response(200, json={"data": listed})

    fb = settings_for(db_url, facebook_app_id="3330003", facebook_app_secret="test-facebook-app-secret-st-0001",
                      facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback", facebook_retry_backoff_seconds=0)
    run = lambda: service._business_pixel_check(ws, fb, draft, httpx.MockTransport(meta))  # noqa: E731
    if ok:
        run()
    else:
        with pytest.raises(business.BusinessAccessError, match="no longer available"):
            run()
        assert ws.get(FacebookBusinessConnection, DEV_WORKSPACE).pixel_id is None
    assert seen and all(method == "GET" for method, _ in seen)


def test_lead_form_ads_need_no_pixel_read(ws, db_url):
    from app.services.ads.studio import service

    add_identity(ws, tasks=["ADVERTISE"])
    draft = _pixel_draft(ws, sync.credentials(ws, settings_for(db_url), DEV_WORKSPACE, publish=True))
    draft.payload = {**draft.payload, "ad_set": {**draft.payload.get("ad_set", {}), "promoted_object": {"page_id": PAGE}}}
    service._business_pixel_check(ws, settings_for(db_url), draft, None)  # returns before any Meta call


# ------------------------------------------------------------------------------------------- X-7
def test_startup_warns_when_the_legacy_token_overlaps_business_login(db_url, caplog):
    import logging

    from app.main import create_app

    legacy = settings_for(db_url, meta_ads_access_token=SecretStr("MOCK-LEGACY-SERVER-TOKEN"), facebook_app_id="3330003",
                          facebook_app_secret="test-facebook-app-secret-st-0001",
                          facebook_redirect_uri="http://localhost:8100/api/v1/integrations/facebook/callback")
    with caplog.at_level(logging.WARNING, logger="nadia.api"):
        create_app(legacy)
    messages = [r.getMessage() for r in caplog.records if r.name == "nadia.api"]
    assert any("Legacy META_ADS_ACCESS_TOKEN" in m for m in messages)
    assert not any("MOCK-LEGACY-SERVER-TOKEN" in m for m in messages)


def test_a_disconnected_business_connection_never_falls_back_to_the_env_token(ws, db_url):
    add_business(ws, status="disconnected")
    owned = settings_for(db_url, meta_ads_access_token=SecretStr("MOCK-LEGACY-SERVER-TOKEN"), meta_ads_workspace_id=DEV_WORKSPACE,
                         meta_ads_account_ids=["9990000000000002"])
    with pytest.raises(business.BusinessAccessError):
        sync.credentials(ws, owned, DEV_WORKSPACE)


# ------------------------------------------------------------------------------------------- Wave 0 B7 / B8
def test_an_empty_task_list_refuses_ad_writes_but_not_reads(ws, db_url):
    """B8: Meta sent no task list for the selected ad account → ADVERTISE cannot be confirmed → no ad write."""
    from app.services.ads import write_policy
    from app.services.facebook import business

    row = add_business(ws, scopes=("ads_read", "ads_management", "business_management"))
    row.ad_accounts = [{"id": "5550000000000042", "tasks": []}]
    ws.flush()
    with pytest.raises(business.BusinessAccessError, match="cannot confirm the ADVERTISE task"):
        business.ads_settings(ws, settings_for(db_url), DEV_WORKSPACE, publish=True)
    assert business.ads_settings(ws, settings_for(db_url), DEV_WORKSPACE, publish=False) is not None  # reads still work
    with pytest.raises(write_policy.AdWriteRefused) as refused:
        write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="facebook_business", ad_account_id="act_5550000000000042")
    assert refused.value.details["reason"] == "tasks_unknown"


@pytest.mark.parametrize(("tasks", "scopes", "account", "reason"), [
    (["ANALYZE"], ("ads_management",), "act_5550000000000042", "task_missing"),
    (["ADVERTISE"], ("ads_read",), "act_5550000000000042", "scope_missing"),
    (["ADVERTISE"], ("ads_management",), "act_999", "ad_account_mismatch"),
    (None, ("ads_management",), "act_5550000000000042", None),
])
def test_business_credential_writes_need_the_selected_account_task_and_scope(ws, tasks, scopes, account, reason):
    from app.services.ads import write_policy

    add_business(ws, scopes=scopes, tasks=tasks or ["MANAGE"])
    call = lambda: write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="facebook_business", ad_account_id=account)  # noqa: E731
    if reason is None:
        call()
        return
    with pytest.raises(write_policy.AdWriteRefused) as refused:
        call()
    assert refused.value.details["reason"] == reason


def test_an_instagram_token_write_must_use_the_workspace_ad_account(ws):
    """B7: with a business identity, an Instagram-token write to any other ad account is refused (no env fallback)."""
    from app.services.ads import write_policy

    add_business(ws, scopes=("ads_read",), tasks=["ANALYZE"])
    write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="instagram", ad_account_id="act_5550000000000042")
    with pytest.raises(write_policy.AdWriteRefused) as refused:
        write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="instagram", ad_account_id="act_777")
    assert refused.value.details["reason"] == "ad_account_mismatch"
