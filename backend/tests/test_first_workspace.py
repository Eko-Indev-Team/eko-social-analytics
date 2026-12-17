"""First-time setup on a fresh production database: migrations only, no seed, no demo data.

``scripts.create_owner --create-workspace "<Name>"`` must create a real, empty workspace that the whole app can use:
sign-in, ``/auth/me``, the dashboard, lists and Settings return empty results — never 500s.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models import Base, TeamMember, Workspace, WorkspaceSettings
from app.schemas.inputs import WorkspaceSettingsIn
from app.services.auth import create_workspace, default_workspace_settings, provision_owner

from .conftest import TEST_PASSWORD, api, make_app


NEW_WS = "ws-eko-prod"
OWNER_EMAIL = "first.owner@eko.example"


@pytest.fixture
def unseeded(connection):
    """The migrated schema with every table emptied (inside the rolled-back test transaction) — what a production
    database looks like after ``alembic upgrade head`` and before anyone signs in."""
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    return connection


def _session(connection) -> Session:
    return Session(bind=connection, join_transaction_mode="create_savepoint")


def _provision(connection, **kwargs):
    with _session(connection) as s:
        user, member = provision_owner(s, workspace_id=NEW_WS, email=OWNER_EMAIL, name="First Owner", password=TEST_PASSWORD,
                                       min_length=12, **kwargs)
        s.commit()
        return user.id, member.id, member.workspace_id


def test_missing_workspace_explains_how_to_create_it(unseeded):
    with _session(unseeded) as s, pytest.raises(NotFoundError) as exc:
        provision_owner(s, workspace_id="ws-eko-india", email=OWNER_EMAIL, name="First Owner", password=TEST_PASSWORD, min_length=12)
    assert "Workspace 'ws-eko-india' does not exist on this database" in exc.value.message
    assert '--create-workspace "Eko India"' in exc.value.message


def test_create_workspace_is_real_empty_and_dated_from_today(unseeded):
    with _session(unseeded) as s:
        ws = create_workspace(s, workspace_id=NEW_WS, name="Eko India", today=date(2026, 3, 15))
        assert ws.is_demo is False and ws.plan == "Standard" and ws.timezone == "Asia/Kolkata" and ws.currency == "INR"
        assert (ws.reporting_start, ws.reporting_end) == (date(2026, 3, 1), date(2026, 3, 31))
        assert (ws.baseline_start, ws.baseline_end) == (date(2026, 2, 1), date(2026, 2, 28))
        assert ws.reporting_label == "This month: Mar 1 - Mar 31, 2026" and ws.baseline_label == "Feb 1 - Feb 28, 2026"
        assert ws.last_synced_label == "Never synced"
        row = s.get(WorkspaceSettings, NEW_WS)
        assert row is not None and row.is_demo is False and row.general["displayName"] == "Eko India"


def test_january_baseline_is_previous_december(unseeded):
    with _session(unseeded) as s:
        ws = create_workspace(s, workspace_id=NEW_WS, name="Eko India", today=date(2027, 1, 1))
        assert (ws.baseline_start, ws.baseline_end) == (date(2026, 12, 1), date(2026, 12, 31))


def test_default_settings_are_valid_except_the_unconnected_account():
    doc = default_workspace_settings("Eko India")
    WorkspaceSettingsIn.model_validate({k: doc[k] for k in ("general", "sync", "ai", "notifications")})


def test_provisioned_workspace_works_end_to_end(unseeded, db_url):
    user_id, member_id, workspace_id = _provision(unseeded, create_workspace_name="Eko India")
    assert workspace_id == NEW_WS
    with _session(unseeded) as s:
        assert s.scalar(select(func.count()).select_from(Workspace)) == 1
        member = s.get(TeamMember, member_id)
        assert member.access.value == "Owner" and member.user_id == user_id and member.status.value == "active"

    app = make_app(unseeded, db_url)
    with TestClient(app) as client:
        login = client.post(api("/auth/login"), json={"email": OWNER_EMAIL, "password": TEST_PASSWORD})
        assert login.status_code == 200, login.text
        client.headers["X-CSRF-Token"] = login.json()["csrfToken"]

        me = client.get(api("/auth/me"))
        assert me.status_code == 200, me.text
        assert me.json()["workspace"]["id"] == NEW_WS

        workspace = client.get(api("/workspace")).json()
        assert workspace["name"] == "Eko India" and workspace["lastSyncedLabel"] == "Never synced"

        # Unit 11: the live dashboard reads /dashboard/metrics; the legacy sample summary is refused in a live workspace.
        assert client.get(api("/dashboard/summary")).status_code == 409
        metrics = client.get(api("/dashboard/metrics"))
        assert metrics.status_code == 200, metrics.text
        body = metrics.json()
        assert body["sources"] == [] and body["organic"] == [] and body["ads"] == []
        assert body["leads"]["total"] == {"value": 0.0, "status": "reported", "stale": False, "capturedAt": body["leads"]["total"]["capturedAt"],
                                          "reason": None, "missing": []}

        for path in ["/campaigns", "/leads", "/accounts", "/content", "/notifications"]:
            response = client.get(api(path))
            assert response.status_code == 200, (path, response.text)
            assert response.json() == [], path
        activity = client.get(api("/activity"))  # only the sign-in just audited
        assert activity.status_code == 200 and {e["category"] for e in activity.json()} <= {"security"}

        for path in ["/settings", "/settings/environment", "/settings/notification-triggers", "/me/session",
                     "/notifications/preferences", "/workspace/members", "/me"]:
            response = client.get(api(path))
            assert response.status_code == 200, (path, response.text)

        settings = client.get(api("/settings")).json()
        assert settings["general"]["displayName"] == "Eko India" and settings["general"]["defaultAccountId"] == ""
        assert [m["email"] for m in client.get(api("/workspace/members")).json()] == [OWNER_EMAIL]

        # Settings can be saved before any Instagram account is connected.
        settings["general"]["denseGrid"] = True
        saved = client.put(api("/settings"), json=settings)
        assert saved.status_code == 200, saved.text
        assert saved.json()["general"]["denseGrid"] is True


def test_rerunning_with_create_workspace_reuses_the_existing_workspace(unseeded):
    _provision(unseeded, create_workspace_name="Eko India")
    _, _, workspace_id = _provision(unseeded, create_workspace_name="Eko India")
    assert workspace_id == NEW_WS
    with _session(unseeded) as s:
        assert s.scalar(select(func.count()).select_from(Workspace)) == 1
        assert s.scalar(select(func.count()).select_from(TeamMember)) == 1
