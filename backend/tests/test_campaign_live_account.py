"""Campaigns on a live workspace's connected Instagram account (``instagram_connections``).

``instagram_accounts`` holds the demo workspace's sample accounts only, so a live workspace plans Instagram and
Facebook + Instagram campaigns on its connection; the API shows either as ``accountId``.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import tools_ads
from app.agents.base import AgentContext
from app.core.tenancy import bind_workspace
from app.models import Campaign, InstagramConnection
from app.services.common import utcnow
from tests.test_instagram import other_tenant_connection  # noqa: F401 — fixture: a connection of another workspace

from .conftest import DEV_WORKSPACE, api, make_settings

IG_SCOPES = ["instagram_business_basic"]
DRAFT = {"name": "Live IG campaign", "objective": "Lead Generation", "status": "draft"}


def _add_connections(connection) -> None:
    now = utcnow()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(InstagramConnection(id="igc_live1", workspace_id=DEV_WORKSPACE, ig_user_id="ig-live1", username="ekobharat", status="connected",
                                  granted_scopes=IG_SCOPES, connected_at=now - timedelta(days=3)))
        s.add(InstagramConnection(id="igc_reauth", workspace_id=DEV_WORKSPACE, ig_user_id="ig-reauth", username="expired_brand",
                                  status="needs_reauth", granted_scopes=IG_SCOPES, connected_at=now - timedelta(days=9)))
        s.add(InstagramConnection(id="igc_gone", workspace_id=DEV_WORKSPACE, ig_user_id="ig-gone", username="old_account",
                                  status="disconnected", granted_scopes=IG_SCOPES, connected_at=now - timedelta(days=30)))
        s.commit()


@pytest.fixture
def live(connection, live_dev_workspace, client):
    _add_connections(connection)
    return client


def _row(connection, campaign_id: str) -> Campaign:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        row = s.scalar(select(Campaign).where(Campaign.id == campaign_id))
        s.expunge_all()
        return row


def test_live_workspace_lists_its_connection_and_no_sample_accounts(live):
    assert live.get(api("/accounts")).json() == []
    listed = {a["id"]: a["status"] for a in live.get(api("/integrations/instagram/accounts")).json()}
    assert listed == {"igc_live1": "connected", "igc_reauth": "needs_reauth"}  # the dropdown shows needs_reauth disabled


@pytest.mark.parametrize("platform", ["instagram", "both"])
def test_live_workspace_creates_a_campaign_on_its_connection(live, connection, platform):
    created = live.post(api("/campaigns"), json={**DRAFT, "platform": platform, "accountId": "igc_live1"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["accountId"] == "igc_live1" and body["platform"] == platform
    row = _row(connection, body["id"])
    assert row.account_id is None and row.instagram_connection_id == "igc_live1"
    assert [c["id"] for c in live.get(api("/campaigns"), params={"accountId": "igc_live1"}).json()] == [body["id"]]
    assert live.get(api(f"/campaigns/{body['id']}")).json()["accountId"] == "igc_live1"

    # Facebook-only drops the account; back to Both needs it again and takes the connection.
    fb = live.patch(api(f"/campaigns/{body['id']}"), json={"platform": "facebook"})
    assert fb.status_code == 200, fb.text
    assert fb.json()["accountId"] is None and _row(connection, body["id"]).instagram_connection_id is None
    assert live.patch(api(f"/campaigns/{body['id']}"), json={"platform": "both"}).status_code == 422
    both = live.patch(api(f"/campaigns/{body['id']}"), json={"platform": "both", "accountId": "igc_live1"})
    assert both.status_code == 200, both.text
    assert both.json()["accountId"] == "igc_live1"

    copy = live.post(api(f"/campaigns/{body['id']}/duplicate"))
    assert copy.status_code == 201, copy.text
    assert copy.json()["accountId"] == "igc_live1"


def test_live_workspace_rejects_a_connection_that_is_not_connected(live):
    for conn_id in ("igc_reauth", "igc_gone"):
        response = live.post(api("/campaigns"), json={**DRAFT, "platform": "instagram", "accountId": conn_id})
        assert response.status_code == 422, (conn_id, response.text)


def test_live_workspace_rejects_another_workspaces_connection(live, other_tenant_connection):  # noqa: F811
    response = live.post(api("/campaigns"), json={**DRAFT, "platform": "both", "accountId": other_tenant_connection})
    assert response.status_code == 404, response.text


def test_live_workspace_cannot_use_a_demo_sample_account(live):
    assert live.post(api("/campaigns"), json={**DRAFT, "platform": "instagram", "accountId": "acc-ekoindia"}).status_code == 404


def test_demo_workspace_still_plans_on_sample_accounts(client, connection):
    assert any(a["id"] == "acc-ekoindia" for a in client.get(api("/accounts")).json())
    created = client.post(api("/campaigns"), json={**DRAFT, "platform": "both", "accountId": "acc-ekoindia"})
    assert created.status_code == 201, created.text
    assert created.json()["accountId"] == "acc-ekoindia"
    row = _row(connection, created.json()["id"])
    assert row.account_id == "acc-ekoindia" and row.instagram_connection_id is None
    assert client.post(api("/campaigns"), json={**DRAFT, "platform": "both", "accountId": "acc-ekoregional"}).status_code == 422


def test_planner_agent_uses_the_connection_when_there_is_no_sample_account(db_session, db_url, connection, live_dev_workspace):
    _add_connections(connection)
    bind_workspace(db_session, DEV_WORKSPACE)
    ctx = AgentContext(db=db_session, settings=make_settings(db_url), workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi",
                       limits={})
    assert tools_ads._instagram_account(ctx, "facebook", None) == (None, None)
    assert tools_ads._instagram_account(ctx, "both", None) == (None, "igc_live1")
    assert tools_ads._instagram_account(ctx, "instagram", "igc_reauth") == (None, "igc_live1")  # not connected: falls back
