"""M-9 (Ads screens) — GET /ads/data/totals: Ads totals over one explicit date range from ADS-DATA-1's stored daily
rows, per currency, with coverage; reach never summed. Synthetic data only (FakeMeta of test_ads_hierarchy)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import AdsDataSyncState, AdsInsightDaily
from app.models import Workspace
from app.services.dashboard_live import _zone

from .conftest import DEV_WORKSPACE, api
from .test_ads_hierarchy import _seeded, ws  # noqa: F401 — fixture


def _campaign_sum(client, since: date, until: date) -> dict:
    items = client.get(api(f"/ads/data?since={since}&until={until}")).json()["items"]
    return {k: sum(i["metrics"][k] for i in items) for k in ("impressions", "clicks", "linkClicks", "leads", "spend")}


def test_range_totals_match_the_campaigns_and_never_sum_reach(ws, client):  # noqa: F811
    _seeded(ws)
    until = date.today()
    since = until - timedelta(days=6)
    body = client.get(api(f"/ads/data/totals?since={since}&until={until}")).json()
    assert body["since"] == since.isoformat() and body["until"] == until.isoformat() and body["defaultRange"] is False
    assert body["dayBasis"] == "ad_account_timezone"
    [group] = body["groups"]
    assert group["currency"] == "INR" and group["coverage"] == "full"
    m = group["metrics"]
    expected = _campaign_sum(client, since, until)
    assert {k: m[k] for k in ("impressions", "clicks", "linkClicks", "leads")} == {k: expected[k] for k in ("impressions", "clicks", "linkClicks", "leads")}
    assert m["spend"] == pytest.approx(expected["spend"])
    assert m["daysWithData"] == 7
    assert m["ctr"] == pytest.approx(round(m["clicks"] * 100 / m["impressions"], 2))
    assert m["reach"] is None and m["reachStatus"] == "not_additive"  # unique people are never added across days
    assert body["complete"] is True and body["accounts"][0]["coverage"] == "full"


def test_one_day_one_account_reports_reach(ws, client):  # noqa: F811
    _seeded(ws)
    day = date.today()
    m = client.get(api(f"/ads/data/totals?since={day}&until={day}")).json()["groups"][0]["metrics"]
    stored = ws.scalar(select(AdsInsightDaily.reach).where(AdsInsightDaily.level == "account", AdsInsightDaily.day == day))
    assert m["reach"] == stored and m["reachStatus"] == ("reported" if stored is not None else "unavailable")


def test_range_outside_stored_days_is_not_zero(ws, client):  # noqa: F811
    _seeded(ws)
    old = date.today() - timedelta(days=200)
    body = client.get(api(f"/ads/data/totals?since={old}&until={old + timedelta(days=5)}")).json()
    assert body["groups"][0]["coverage"] == "none" and body["groups"][0]["metrics"] is None
    assert body["complete"] is False


def test_range_reaching_past_stored_days_is_partial(ws, client):  # noqa: F811
    _seeded(ws)
    state = ws.scalar(select(AdsDataSyncState))
    since = state.insights_from - timedelta(days=3)
    body = client.get(api(f"/ads/data/totals?since={since}&until={state.insights_through}")).json()
    assert body["groups"][0]["coverage"] == "partial" and body["complete"] is False


def test_currencies_are_never_added(ws, client):  # noqa: F811
    _seeded(ws)
    day = date.today()
    inr_before = client.get(api(f"/ads/data/totals?since={day}&until={day}")).json()["groups"][0]["metrics"]
    now = datetime.now(timezone.utc)
    ws.add(AdsDataSyncState(account_id="777", currency="USD", state="complete", insights_from=day - timedelta(days=30),
                            insights_through=day, completed_at=now, attempted_at=now))
    ws.add(AdsInsightDaily(level="account", meta_id="777", account_id="777", day=day, impressions=10, clicks=1, link_clicks=1,
                           leads=1, spend=5, reach=9, synced_at=now))
    ws.flush()
    body = client.get(api(f"/ads/data/totals?since={day}&until={day}")).json()
    by_currency = {g["currency"]: g for g in body["groups"]}
    assert set(by_currency) == {"INR", "USD"}
    assert by_currency["USD"]["metrics"]["spend"] == 5 and by_currency["USD"]["accountIds"] == ["777"]
    assert by_currency["USD"]["metrics"]["reach"] == 9  # one account, one day: Meta's own unique people
    assert by_currency["INR"]["metrics"]["spend"] == inr_before["spend"]  # the USD account adds nothing to INR
    assert by_currency["INR"]["metrics"]["impressions"] == inr_before["impressions"]


def test_default_range_is_last_30_complete_days_in_the_workspace_timezone(ws, client):  # noqa: F811
    _seeded(ws)
    body = client.get(api("/ads/data/totals")).json()
    tz = _zone(ws.get(Workspace, DEV_WORKSPACE).timezone)
    yesterday = datetime.now(timezone.utc).astimezone(tz).date() - timedelta(days=1)
    assert body["defaultRange"] is True and body["timezone"] == tz.key
    assert body["until"] == yesterday.isoformat() and body["since"] == (yesterday - timedelta(days=29)).isoformat()


def test_no_ad_accounts_gives_no_groups(ws, client):  # noqa: F811
    body = client.get(api("/ads/data/totals")).json()
    assert body["groups"] == [] and body["accounts"] == [] and body["complete"] is False


def test_bad_ranges_are_rejected(ws, client):  # noqa: F811
    today = date.today()
    assert client.get(api(f"/ads/data/totals?since={today}&until={today - timedelta(days=1)}")).status_code == 422
    assert client.get(api(f"/ads/data/totals?since={today - timedelta(days=500)}&until={today}")).status_code == 422
