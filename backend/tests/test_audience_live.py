"""Batch 14 (P1-2): ``GET /audience/live`` shows only synced Instagram follower data, per account, never sample figures.

Synthetic rows stored the way the Instagram sync stores them; Meta is never called. "Today" is fixed at 2026-12-17 (UTC).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.models import InstagramAccountInsight, InstagramConnection
from app.models.enums import IgConnectionStatus
from app.services.instagram import queries as ig_queries

from .conftest import DEV_WORKSPACE, api, make_workspace_live
from .test_isolation import OTHER, other_workspace  # noqa: F401  (shared second-tenant fixture)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
SYNC = datetime(2026, 12, 16, 5, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(ig_queries, "utcnow", lambda: NOW)


@pytest.fixture
def live(connection):
    make_workspace_live(connection)
    return connection


def _seed(connection, fn) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        fn(s)
        s.commit()


def _ig(s: Session, cid: str, username: str, *, followers: int | None, ws: str = DEV_WORKSPACE, synced=SYNC,
        status=IgConnectionStatus.connected) -> None:
    s.add(InstagramConnection(id=cid, workspace_id=ws, ig_user_id=f"1784{cid}", username=username, status=status, granted_scopes=[],
                              connected_at=SYNC - timedelta(days=60), last_synced_at=synced, followers_count=followers,
                              follows_count=12, profile_fetched_at=synced))
    s.flush()


def _followers(s: Session, cid: str, day: date, value: int | None, *, ws: str = DEV_WORKSPACE, hour: int = 5) -> None:
    at = datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)
    s.add(InstagramAccountInsight(workspace_id=ws, connection_id=cid, metric="followers_count", metric_type="snapshot", period="lifetime",
                                  range_start=at, range_end=at, value=value, status="ok" if value is not None else "unavailable",
                                  captured_at=at, api_version="v26.0"))
    s.flush()


def _get(client, days: int | None = None):
    r = client.get(api("/audience/live" + (f"?days={days}" if days else "")))
    assert r.status_code == 200, r.text
    return r.json()


def test_follower_counts_and_series_come_from_synced_snapshots(client, live):
    def seed(s):
        _ig(s, "igc_aud1", "eko_one", followers=1250)
        _followers(s, "igc_aud1", date(2026, 12, 1), 1200)
        _followers(s, "igc_aud1", date(2026, 12, 10), 1230)
        _followers(s, "igc_aud1", date(2026, 12, 10), 1235, hour=9)  # later read the same day wins
        _followers(s, "igc_aud1", date(2026, 12, 16), 1250)
    _seed(live, seed)
    body = _get(client)
    assert body["source"] == "instagram_api" and body["days"] == 28
    assert body["syncedAt"].startswith("2026-12-16T05:00")
    [acc] = body["accounts"]
    assert acc["username"] == "eko_one" and acc["followersCount"] == 1250 and acc["followsCount"] == 12
    assert acc["observedDays"] == 3 and len(acc["followerSeries"]) == 28
    by_day = {p["date"][:10]: p["value"] for p in acc["followerSeries"]}
    assert by_day["2026-12-10"] == 1235 and by_day["2026-12-16"] == 1250
    assert by_day["2026-12-11"] is None  # a day without a sync is a gap, never filled
    assert acc["followerChange"] == {"status": "ok", "value": 50, "fromDate": "2026-12-01T00:00:00Z", "toDate": "2026-12-16T00:00:00Z",
                                     "reason": None}
    assert acc["demographics"]["status"] == "not_synced"


def test_one_observed_day_gives_no_change_and_no_zero(client, live):
    _seed(live, lambda s: (_ig(s, "igc_aud1", "eko_one", followers=900), _followers(s, "igc_aud1", date(2026, 12, 16), 900)))
    acc = _get(client)["accounts"][0]
    assert acc["followerChange"]["status"] == "unavailable" and acc["followerChange"]["value"] is None
    assert [p["value"] for p in acc["followerSeries"] if p["value"] is not None] == [900]


def test_period_limits_the_series_and_unsupported_periods_are_refused(client, live):
    def seed(s):
        _ig(s, "igc_aud1", "eko_one", followers=1250)
        _followers(s, "igc_aud1", date(2026, 12, 1), 1200)
        _followers(s, "igc_aud1", date(2026, 12, 16), 1250)
    _seed(live, seed)
    acc = _get(client, days=7)["accounts"][0]
    assert len(acc["followerSeries"]) == 7 and acc["observedDays"] == 1
    assert acc["followerChange"]["status"] == "unavailable"
    assert client.get(api("/audience/live?days=14")).status_code == 422


def test_accounts_are_listed_separately_and_never_added(client, live):
    def seed(s):
        _ig(s, "igc_aud1", "eko_one", followers=1000)
        _ig(s, "igc_aud2", "eko_two", followers=500)
        _ig(s, "igc_aud3", "eko_gone", followers=700, status=IgConnectionStatus.disconnected)
    _seed(live, seed)
    body = _get(client)
    assert [(a["username"], a["followersCount"]) for a in body["accounts"]] == [("eko_one", 1000), ("eko_two", 500)]
    assert "totalFollowers" not in body


def test_no_connection_means_no_accounts_and_no_numbers(client, live):
    body = _get(client)
    assert body["accounts"] == [] and body["syncedAt"] is None


def test_never_synced_account_shows_unknown_followers_not_zero(client, live):
    _seed(live, lambda s: _ig(s, "igc_aud1", "eko_new", followers=None, synced=None))
    body = _get(client)
    acc = body["accounts"][0]
    assert acc["followersCount"] is None and acc["observedDays"] == 0 and body["syncedAt"] is None
    assert all(p["value"] is None for p in acc["followerSeries"])


def test_another_workspace_accounts_are_never_shown(client, live, other_workspace):
    def seed(s):
        _ig(s, "igc_aud1", "eko_one", followers=1000)
        _ig(s, "igc_other", "other_brand", followers=99999, ws=OTHER)
        _followers(s, "igc_other", date(2026, 12, 16), 99999, ws=OTHER)
    _seed(live, seed)
    assert [a["id"] for a in _get(client)["accounts"]] == ["igc_aud1"]


def test_demo_workspace_has_no_live_audience(client):
    assert _get(client)["accounts"] == []
