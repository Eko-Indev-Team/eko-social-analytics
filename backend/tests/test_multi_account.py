"""P1-24 — several ad accounts per workspace (D-3: one workspace per asset).

An Admin selects additional ad accounts of the workspace's business connection and labels each production or sandbox.
Reads cover every selected account the credential may read; every write uses exactly one selected account and keeps the
B7/B8 checks (task, scope) for that account; a draft may name its account. Synthetic ids; Meta is a MockTransport."""
from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models.facebook_business import FacebookBusinessAsset, FacebookBusinessConnection
from app.services.ads import write_policy
from app.services.facebook import business
from app.services.instagram.crypto import TokenCipher
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api
from .test_ads_oauth_status import FERNET_KEY, OTHER_WS, add_business, oauth_client, settings_for  # noqa: F401
from .test_ads_studio_api import PNG, declare, draft_body, make_draft, reference, set_limit, studio  # noqa: F401

pytestmark = pytest.mark.usefixtures("live_dev_workspace")

DEFAULT, SECOND, THIRD = "5550000000000042", "5550000000000043", "5550000000000044"


class Ctx:
    def __init__(self, workspace_id: str = DEV_WORKSPACE, member_id: str = "usr-mansi"):
        self.workspace_id, self.member_id = workspace_id, member_id


class Accounts:
    """GET /me/businesses... reduced to what add_ad_account reads: the ad accounts Meta still lists."""

    def __init__(self, ids):
        self.ids = ids

    def business_ad_accounts(self, _token):
        return [{"id": f"act_{i}", "account_id": i, "name": f"Account {i}", "tasks": ["ADVERTISE"]} for i in self.ids]


class Pages:
    def pages(self, _token):
        return [{"id": "5550000000000032", "name": "Second Page", "access_token": "MOCK-PAGE-2",
                 "tasks": ["CREATE_CONTENT"], "category": "Community"}]


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


def two_accounts(db: Session, *, second_tasks=("ADVERTISE",), environment="sandbox") -> FacebookBusinessConnection:
    row = add_business(db, ad_account=DEFAULT, scopes=("ads_read", "ads_management", "business_management"), tasks=["ADVERTISE"])
    row.ad_accounts = [{"id": DEFAULT, "name": "Production account", "tasks": ["ADVERTISE"]},
                       {"id": SECOND, "name": "Sandbox account", "tasks": list(second_tasks)},
                       {"id": THIRD, "name": "Third account", "tasks": ["ADVERTISE"]}]
    db.add_all([FacebookBusinessAsset(workspace_id=DEV_WORKSPACE, asset_type="ad_account", asset_id=DEFAULT, environment="production"),
                FacebookBusinessAsset(workspace_id=DEV_WORKSPACE, asset_type="ad_account", asset_id=SECOND, environment=environment)])
    db.flush()
    return row


# ------------------------------------------------------------------------------------------- credentials
def test_reads_cover_every_selected_account_and_writes_use_exactly_one(ws, db_url):
    two_accounts(ws)
    settings = settings_for(db_url)
    read = business.ads_settings(ws, settings, DEV_WORKSPACE)
    assert read.meta_ads_account_ids == [f"act_{DEFAULT}", f"act_{SECOND}"] and read.meta_ads_publish_account_id == f"act_{DEFAULT}"
    write = business.ads_settings(ws, settings, DEV_WORKSPACE, publish=True, ad_account_id=f"act_{SECOND}")
    assert write.meta_ads_account_ids == [f"act_{SECOND}"] and write.meta_ads_publish_account_id == f"act_{SECOND}"
    assert write.meta_ads_pixel_id is None  # a Pixel belongs to the default account only
    # Granted by the business connection but never selected for the workspace → refused, not guessed.
    with pytest.raises(business.BusinessAccessError, match="not selected for the workspace"):
        business.ads_settings(ws, settings, DEV_WORKSPACE, publish=True, ad_account_id=THIRD)


def test_an_additional_account_keeps_its_own_task_check(ws, db_url):
    """B8 per account: an ANALYZE-only second account is read by the sync but never written to."""
    two_accounts(ws, second_tasks=("ANALYZE",))
    settings = settings_for(db_url)
    assert business.ads_settings(ws, settings, DEV_WORKSPACE).meta_ads_account_ids == [f"act_{DEFAULT}", f"act_{SECOND}"]
    with pytest.raises(business.BusinessAccessError, match="does not grant the required task"):
        business.ads_settings(ws, settings, DEV_WORKSPACE, publish=True, ad_account_id=SECOND)
    with pytest.raises(write_policy.AdWriteRefused) as refused:
        write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="facebook_business", ad_account_id=f"act_{SECOND}")
    assert refused.value.details["reason"] == "task_missing"


def test_an_account_meta_no_longer_grants_is_dropped(ws, db_url):
    row = two_accounts(ws)
    row.ad_accounts = [a for a in row.ad_accounts if a["id"] != SECOND]
    ws.flush()
    assert business.ad_account_ids(ws, row) == [DEFAULT]
    with pytest.raises(write_policy.AdWriteRefused) as refused:
        write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="facebook_business", ad_account_id=SECOND)
    assert refused.value.details["reason"] == "ad_account_mismatch"


def test_write_policy_accepts_selected_accounts_only(ws):
    two_accounts(ws)
    write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="facebook_business", ad_account_id=f"act_{SECOND}")
    write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="instagram", ad_account_id=SECOND)
    for account in (THIRD, "act_999"):
        with pytest.raises(write_policy.AdWriteRefused) as refused:
            write_policy.check_credential(ws, DEV_WORKSPACE, credential_kind="facebook_business", ad_account_id=account)
        assert refused.value.details["reason"] == "ad_account_mismatch"


# ------------------------------------------------------------------------------------------- selection
def test_selecting_labelling_and_removing_accounts(ws, db_url):
    row = two_accounts(ws)
    settings = settings_for(db_url, instagram_token_encryption_key=FERNET_KEY)
    business.add_ad_account(ws, settings, Accounts([DEFAULT, SECOND, THIRD]), Ctx(), THIRD, "production")
    assert [(a.asset_id, a.environment) for a in business.selected_ad_accounts(ws, row)] == \
        [(DEFAULT, "production"), (SECOND, "sandbox"), (THIRD, "production")]
    business.add_ad_account(ws, settings, Accounts([]), Ctx(), SECOND, "production")  # relabel: no Meta read needed
    assert ws.get(FacebookBusinessAsset, (DEV_WORKSPACE, "ad_account", SECOND)).environment == "production"
    with pytest.raises(business.BusinessAccessError, match="production or sandbox"):
        business.add_ad_account(ws, settings, Accounts([SECOND]), Ctx(), SECOND, "unlabelled")
    with pytest.raises(business.BusinessAccessError, match="default ad account"):
        business.remove_ad_account(ws, Ctx(), DEFAULT)
    business.remove_ad_account(ws, Ctx(), THIRD)
    assert business.ad_account_ids(ws, row) == [DEFAULT, SECOND]


def test_selecting_multiple_pages_preserves_both_page_tokens(ws, db_url):
    row = two_accounts(ws)
    ws.add(FacebookBusinessAsset(workspace_id=DEV_WORKSPACE, asset_type="page", asset_id=row.page_id))
    row.scopes = sorted(set(row.scopes) | {"pages_show_list", "pages_read_engagement"})
    row.pages = [{"id": "5550000000000032", "name": "Second Page", "tasks": ["CREATE_CONTENT"]}]
    settings = settings_for(db_url, instagram_token_encryption_key=FERNET_KEY)
    business.add_page(ws, settings, Pages(), TokenCipher(FERNET_KEY, 1), Ctx(), "5550000000000032")
    selected = business.selected_pages(ws, row)
    assert {asset.asset_id for asset in selected} == {row.page_id, "5550000000000032"}
    from app.models.facebook import FacebookPage

    saved = ws.scalar(select(FacebookPage).where(FacebookPage.page_id == "5550000000000032"))
    assert saved is not None and saved.name == "Second Page"
    assert TokenCipher(FERNET_KEY, 1).decrypt(saved.token_ciphertext, saved.token_key_version) == "MOCK-PAGE-2"
    assert row.page_id == "5550000000000031" and row.ad_account_id == DEFAULT


def test_webhook_page_routing_accepts_selected_pages_and_ignores_unselected_pages(ws, db_url):
    from types import SimpleNamespace

    from app.models.facebook import FacebookPage
    from app.services.webhooks.facebook_events import _active_pages

    row = two_accounts(ws)
    row.scopes = sorted(set(row.scopes) | {"pages_show_list", "pages_read_engagement"})
    row.pages = [{"id": "5550000000000032", "name": "Second Page", "tasks": ["CREATE_CONTENT"]}]
    settings = settings_for(db_url, instagram_token_encryption_key=FERNET_KEY)
    business.add_page(ws, settings, Pages(), TokenCipher(FERNET_KEY, 1), Ctx(), "5550000000000032")
    unselected_id = "5550000000000099"
    encrypted, version = TokenCipher(FERNET_KEY, 1).encrypt("MOCK-UNSELECTED")
    ws.add(FacebookPage(id="fbpg_unselected", workspace_id=DEV_WORKSPACE, page_id=unselected_id, name="Unselected",
                        status="connected", connected_at=utcnow(), token_ciphertext=encrypted, token_key_version=version))
    ws.flush()
    ctx = SimpleNamespace(db=ws)
    assert [page.page_id for page in _active_pages(ctx, "5550000000000032")] == ["5550000000000032"]
    assert _active_pages(ctx, unselected_id) == []


def test_an_additional_page_selected_by_another_workspace_is_refused(ws, db_url):
    row = two_accounts(ws)
    row.scopes = sorted(set(row.scopes) | {"pages_show_list", "pages_read_engagement"})
    row.pages = [{"id": "5550000000000032", "name": "Second Page", "tasks": ["CREATE_CONTENT"]}]
    settings = settings_for(db_url, instagram_token_encryption_key=FERNET_KEY)
    from app.models import Workspace

    ws.add(Workspace(id=OTHER_WS, name="Other", plan="Starter", timezone="UTC", currency="INR", is_demo=False,
                     reporting_start=date(2026, 11, 1), reporting_end=date(2026, 11, 30), reporting_label="Nov",
                     baseline_start=date(2026, 10, 1), baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
    ws.flush()
    bind_workspace(ws, OTHER_WS)
    other = FacebookBusinessConnection(workspace_id=OTHER_WS, business_id="88002", token_type="system_user", status="connected",
                                       scopes=["pages_show_list", "pages_read_engagement"], granular_scopes={}, pages=[], ad_accounts=[], forms=[])
    ws.add(other)
    ws.flush()
    ws.add(FacebookBusinessAsset(workspace_id=OTHER_WS, asset_type="page", asset_id="5550000000000032"))
    ws.flush()
    bind_workspace(ws, DEV_WORKSPACE)
    with pytest.raises(business.BusinessAccessError, match="already connected"):
        business.add_page(ws, settings, Pages(), TokenCipher(FERNET_KEY, 1), Ctx(), "5550000000000032")


def test_an_account_must_be_granted_and_still_listed_by_meta(ws, db_url):
    two_accounts(ws)
    settings = settings_for(db_url, instagram_token_encryption_key=FERNET_KEY)
    with pytest.raises(business.BusinessAccessError, match="authorized by this Facebook business"):
        business.add_ad_account(ws, settings, Accounts(["777"]), Ctx(), "777", "sandbox")
    with pytest.raises(business.BusinessAccessError, match="no longer grants"):
        business.add_ad_account(ws, settings, Accounts([DEFAULT]), Ctx(), THIRD, "sandbox")


def test_an_account_selected_by_another_workspace_is_refused(ws, db_url):
    """D-3 (AC-P1-24c): an asset belongs to one workspace; the answer names no other workspace."""
    row = two_accounts(ws)
    settings = settings_for(db_url, instagram_token_encryption_key=FERNET_KEY)
    from datetime import date

    from app.models import Workspace

    ws.add(Workspace(id=OTHER_WS, name="Other", plan="Starter", timezone="UTC", currency="INR", is_demo=False,
                     reporting_start=date(2026, 11, 1), reporting_end=date(2026, 11, 30), reporting_label="Nov",
                     baseline_start=date(2026, 10, 1), baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
    ws.flush()
    token, version = TokenCipher(FERNET_KEY, 1).encrypt("MOCK-OTHER")
    bind_workspace(ws, OTHER_WS)
    ws.add(FacebookBusinessConnection(workspace_id=OTHER_WS, business_id="88002", token_ciphertext=token, token_key_version=version,
                                      token_type="system_user", status="connected", scopes=["ads_read"], granular_scopes={}, pages=[],
                                      ad_accounts=[{"id": THIRD, "tasks": ["ANALYZE"]}], page_id="5550000000000039",
                                      ad_account_id=THIRD, forms=[], forms_sync={}))
    ws.flush()
    ws.add(FacebookBusinessAsset(workspace_id=OTHER_WS, asset_type="ad_account", asset_id=THIRD, environment="production"))
    ws.flush()
    # Tenant isolation: the other workspace sees only its own selected account, none of this workspace's.
    assert ws.scalars(select(FacebookBusinessAsset.asset_id)).all() == [THIRD]
    bind_workspace(ws, DEV_WORKSPACE)
    with pytest.raises(business.BusinessAccessError, match="already connected") as refused, ws.begin_nested():
        business.add_ad_account(ws, settings, Accounts([THIRD]), Ctx(), THIRD, "sandbox")
    ws.expire_all()
    assert OTHER_WS not in str(refused.value)
    assert business.ad_account_ids(ws, row) == [DEFAULT, SECOND]


# ------------------------------------------------------------------------------------------- API
def test_api_selects_lists_and_removes_accounts(oauth_client, connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        two_accounts(s)
        s.commit()
    out = oauth_client.delete(api(f"/facebook/business/ad-accounts/{SECOND}"))
    assert out.status_code == 200, out.text
    assert [(a["id"], a["environment"], a["isDefault"]) for a in out.json()["selectedAdAccounts"]] == [(DEFAULT, "production", True)]
    refused = oauth_client.delete(api(f"/facebook/business/ad-accounts/{DEFAULT}"))
    assert refused.status_code == 409
    bad = oauth_client.put(api(f"/facebook/business/ad-accounts/{SECOND}"), json={"environment": "staging"})
    assert bad.status_code == 422


def test_editors_cannot_change_the_selection(connection, db_url):
    """``accounts:manage`` (Owner / Admin) only: an Editor is refused before anything is read or changed."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.main import create_app

    from .conftest import sign_in

    app = create_app(settings_for(db_url))
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    with TestClient(app) as test_client:
        editor = sign_in(app, test_client, connection, user_id="usr_test_usr-ananya")
        assert editor.delete(api(f"/facebook/business/ad-accounts/{SECOND}")).status_code == 403
        assert editor.put(api(f"/facebook/business/ad-accounts/{SECOND}"), json={"environment": "sandbox"}).status_code == 403


def test_a_draft_names_a_selected_account_only(oauth_client, connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        two_accounts(s)
        s.commit()
    options = oauth_client.get(api("/ads/studio/options"))
    assert options.status_code == 200, options.text
    assert [(a["id"], a["environment"], a["isDefault"]) for a in options.json()["adAccounts"]] == \
        [(DEFAULT, "production", True), (SECOND, "sandbox", False)]
    body = draft_body(brief={"objective": "traffic"})
    refused = oauth_client.post(api("/ads/studio/drafts"), json={**body, "adAccountId": THIRD})
    assert refused.status_code == 409 and "not selected" in refused.json()["error"]["message"]
    assert oauth_client.post(api("/ads/studio/drafts"), json={**body, "adAccountId": "x1"}).status_code == 422


# ------------------------------------------------------------------------------------------- publish (AC-P1-24b)
def test_two_accounts_publish_independently(studio, reference, connection):  # noqa: F811
    """Two drafts of one workspace, one per selected ad account: each is created on its own account only."""
    key = Fernet.generate_key().decode()
    token = "MOCK-BUSINESS-ADS-TOKEN"
    encrypted, version = TokenCipher(key, 1).encrypt(token)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(FacebookBusinessConnection(
            workspace_id=DEV_WORKSPACE, business_id="80012", token_ciphertext=encrypted, token_key_version=version,
            token_type="system_user", status="connected", scopes=["ads_management", "ads_read"], granular_scopes={}, pages=[],
            ad_accounts=[{"id": "42", "tasks": ["ADVERTISE"]}, {"id": "43", "tasks": ["ADVERTISE"]}], forms=[], page_id="1010",
            ad_account_id="42"))
        s.flush()
        s.add_all([FacebookBusinessAsset(workspace_id=DEV_WORKSPACE, asset_type="ad_account", asset_id="42", environment="production"),
                   FacebookBusinessAsset(workspace_id=DEV_WORKSPACE, asset_type="ad_account", asset_id="43", environment="sandbox")])
        s.commit()
    owner = studio(instagram_token_encryption_key=key, instagram_app_id="1234567890",
                   instagram_app_secret="synthetic-instagram-app-secret", instagram_graph_api_version="v26.0",
                   instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback")
    calls: list[tuple[str, str, bytes]] = []

    def graph(request):
        assert request.headers["authorization"] == f"Bearer {token}"
        node = request.url.path.split("/v26.0/")[-1]
        calls.append((request.method, node, request.content))
        if request.method == "GET" and node in ("act_42", "act_43"):
            return httpx.Response(200, json={"currency": "INR", "account_status": 1, "spend_cap": "0", "amount_spent": "0"})
        if node.endswith("/adimages"):
            return httpx.Response(200, json={"images": {"upload": {"hash": "hash123"}}})
        if node.startswith("act_"):
            return httpx.Response(200, json={"id": f"{node.split('/')[0]}_{node.split('/')[-1]}"})
        return httpx.Response(200, json={"success": True})

    owner.app.state.ads_studio_meta_transport = httpx.MockTransport(graph)
    set_limit(owner, 400)
    drafts = {}
    for account in ("42", "43"):
        # Traffic: the Pixel belongs to the default account only, so a website-leads ad would not be possible on 43.
        d = make_draft(owner, platform="facebook", brief={"objective": "traffic"}, **({"adAccountId": account} if account == "43" else {}))
        assert d["adAccountId"] == (account if account == "43" else None)
        path = api(f"/ads/studio/drafts/{d['id']}")
        assert owner.put(f"{path}/image", content=PNG, headers={"content-type": "image/png"}).status_code == 200
        declare(owner, d["id"])
        start = len(calls)
        published = owner.post(f"{path}/publish")
        assert published.status_code == 200 and published.json()["status"] == "built", published.text
        written = {node.split("/")[0] for method, node, _ in calls[start:] if method == "POST" and node.startswith("act_")}
        assert written == {f"act_{account}"}, written
        drafts[account] = d["id"]
    # Each live draft keeps its own account for later changes.
    start = len(calls)
    assert owner.patch(api(f"/ads/studio/drafts/{drafts['43']}/business-campaign"), json={"name": "Sandbox name"}).status_code == 200
    assert all(not n.startswith("act_42") for _, n, _ in calls[start:])
    with Session(bind=connection) as s:
        bind_workspace(s, DEV_WORKSPACE)
        ops = s.execute(text("SELECT draft_id, ad_account_id FROM ads_operations WHERE operation = 'publish'")).all()
    assert {(d, a) for d, a in ops} >= {(drafts["42"], "42"), (drafts["43"], "43")}
    # Removing the second account stops changes to its live draft (nothing sent).
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.delete(s.get(FacebookBusinessAsset, (DEV_WORKSPACE, "ad_account", "43")))
        s.commit()
    start = len(calls)
    assert owner.patch(api(f"/ads/studio/drafts/{drafts['43']}/business-campaign"), json={"pause": True}).status_code == 409
    assert len(calls) == start
    assert json  # (kept for request-body checks)


# ------------------------------------------------------------------------------------------- migration (AC-P1-24a)
def test_migration_keeps_existing_connections(engine, db_url):
    """Downgrade below P1-24 with a connection present, upgrade again: the connection is unchanged and its ad account
    becomes a selected, ``unlabelled`` account; the downgrade keeps the connection's own selection."""
    from alembic import command

    from .conftest import alembic_config

    cfg = alembic_config(db_url)
    command.downgrade(cfg, "e8a1c4f7b2d9")
    try:
        token, version = TokenCipher(FERNET_KEY, 1).encrypt("MOCK-MIGRATION")
        with engine.begin() as c:
            c.execute(text("""INSERT INTO facebook_business_connections (workspace_id, business_id, token_ciphertext, token_key_version,
                              token_type, status, scopes, granular_scopes, pages, ad_accounts, forms, page_id, ad_account_id)
                              VALUES (:w, '88009', :t, :v, 'system_user', 'connected', '[]', '{}', '[]',
                                      '[{"id": "5550000000000049", "tasks": ["ADVERTISE"]}]', '[]', '5550000000000038', '5550000000000049')"""),
                      {"w": DEV_WORKSPACE, "t": token, "v": version})
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            assert set(c.execute(text("SELECT workspace_id, asset_type, asset_id, environment FROM facebook_business_assets")).all()) == {
                (DEV_WORKSPACE, "ad_account", "5550000000000049", "unlabelled"),
                (DEV_WORKSPACE, "page", "5550000000000038", "unlabelled"),
            }
            row = c.execute(text("SELECT business_id, page_id, ad_account_id, token_ciphertext FROM facebook_business_connections")).one()
            assert row == ("88009", "5550000000000038", "5550000000000049", token)
            assert c.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_name = 'ads_studio_drafts' "
                                  "AND column_name = 'ad_account_id'")).scalar() == 1
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM facebook_business_connections WHERE business_id = '88009'"))
        command.upgrade(cfg, "head")
