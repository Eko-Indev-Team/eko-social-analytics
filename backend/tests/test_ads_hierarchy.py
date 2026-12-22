"""ADS-DATA-1: full hierarchy + daily insights (mocked Meta; synthetic ids only)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import AdsDataSyncState, AdsEntity, AdsInsightDaily
from app.services.ads import hierarchy
from app.services.ads.meta.client import MetaApiError

from .conftest import DEV_WORKSPACE

pytestmark = pytest.mark.usefixtures("live_dev_workspace")

ACCOUNT = "5550000000000042"
TODAY = date(2026, 12, 18)


class FakeMeta:
    """Serves Graph lists in pages of ``page`` rows; records every call (GET only)."""

    def __init__(self, *, campaigns=1, adsets_per=1, ads_per=1, page=200, fail: dict[str, MetaApiError] | None = None,
                 spend: dict[str, str] | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.page = page
        self.fail = fail or {}
        self.campaigns = [{"id": f"77{c:05d}", "name": f"Campaign {c}", "status": "ACTIVE", "effective_status": "ACTIVE",
                           "objective": "OUTCOME_LEADS", "daily_budget": "50000"} for c in range(campaigns)]
        self.adsets = [{"id": f"{cmp['id']}{s:02d}", "name": f"Set {s}", "campaign_id": cmp["id"], "status": "ACTIVE",
                        "optimization_goal": "LEAD_GENERATION"} for cmp in self.campaigns for s in range(adsets_per)]
        self.ads = [{"id": f"{st['id']}{a:02d}", "name": f"Ad {a}", "campaign_id": st["campaign_id"], "adset_id": st["id"],
                     "status": "ACTIVE"} for st in self.adsets for a in range(ads_per)]
        self.spend = spend or {}

    def _page(self, rows, params):
        start = int(params.get("after") or 0)
        chunk = rows[start:start + self.page]
        out = {"data": chunk}
        if start + self.page < len(rows):
            out["paging"] = {"cursors": {"after": str(start + self.page)}, "next": "https://graph.invalid/next"}
        return out

    def _insights(self, params):
        level = params["level"]
        window = json.loads(params["time_range"])
        since, until = date.fromisoformat(window["since"]), date.fromisoformat(window["until"])
        rows = []
        day = since
        while day <= until:
            # each ad: 100 impressions, 7 clicks, 1 lead, spend 10.25 (or the override) per day
            for ad in self.ads:
                spend = Decimal(self.spend.get(day.isoformat(), "10.25"))
                rows.append({"day": day, "ad": ad, "spend": spend})
            day += timedelta(days=1)
        grouped: dict[tuple, dict] = {}
        for r in rows:
            ad = r["ad"]
            key = (r["day"], {"account": ACCOUNT, "campaign": ad["campaign_id"], "adset": ad["adset_id"], "ad": ad["id"]}[level])
            g = grouped.setdefault(key, {"date_start": r["day"].isoformat(), "impressions": 0, "clicks": 0, "inline_link_clicks": 0,
                                         "spend": Decimal("0"), "reach": 0, "leads": 0, "account_id": ACCOUNT})
            if level in ("campaign", "adset", "ad"):
                g["campaign_id"] = ad["campaign_id"]
            if level in ("adset", "ad"):
                g["adset_id"] = ad["adset_id"]
            if level == "ad":
                g["ad_id"] = ad["id"]
            g["impressions"] += 100
            g["clicks"] += 7
            g["inline_link_clicks"] += 5
            g["spend"] += r["spend"]
            g["reach"] += 80
            g["leads"] += 1
        out = []
        for g in grouped.values():
            leads = g.pop("leads")
            out.append({**{k: str(v) for k, v in g.items()},
                        "actions": [{"action_type": "lead", "value": str(leads)},
                                    {"action_type": "onsite_conversion.lead_grouped", "value": str(leads)}]})
        return out

    def get(self, path: str, params: dict | None = None):
        params = dict(params or {})
        self.calls.append((path, params))
        for key, exc in self.fail.items():
            if key in path or key == params.get("level"):
                raise exc
        if path == f"act_{ACCOUNT}":
            return {"id": f"act_{ACCOUNT}", "currency": "INR"}
        edge = path.split("/")[-1]
        if edge == "campaigns":
            return self._page(self.campaigns, params)
        if edge == "adsets":
            return self._page(self.adsets, params)
        if edge == "ads":
            return self._page(self.ads, params)
        if edge == "insights":
            return self._page(self._insights(params), params)
        raise AssertionError(f"unexpected Meta call {path}")


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


def _settings():
    return type("S", (), {"meta_ads_account_ids": [f"act_{ACCOUNT}"]})()


def _sync(db, meta, today=TODAY):
    return hierarchy.run(db, _settings(), meta, DEV_WORKSPACE, today=today)


def _count(db, model, **where):
    stmt = select(func.count()).select_from(model)
    for k, v in where.items():
        stmt = stmt.where(getattr(model, k) == v)
    return db.scalar(stmt)


def test_more_than_200_campaigns_and_every_ad_set_and_ad_are_stored(ws):
    """AC-P1-15a: 230 campaigns (two pages), 2 ad sets each, 3 ads per ad set — nothing dropped."""
    meta = FakeMeta(campaigns=230, adsets_per=2, ads_per=3)
    hierarchy.MAX_CHUNKS_PER_RUN, saved = 1, hierarchy.MAX_CHUNKS_PER_RUN
    try:
        _sync(ws, meta)
    finally:
        hierarchy.MAX_CHUNKS_PER_RUN = saved
    assert _count(ws, AdsEntity, level="campaign") == 230
    assert _count(ws, AdsEntity, level="adset") == 460
    assert _count(ws, AdsEntity, level="ad") == 1380
    pages = [p for p, q in meta.calls if p.endswith("/campaigns")]
    assert len(pages) == 2  # followed the cursor
    ad = ws.scalar(select(AdsEntity).where(AdsEntity.level == "ad").limit(1))
    assert ad.campaign_id and ad.adset_id and ad.account_id == ACCOUNT


def test_only_get_calls_and_real_insights_parameters(ws):
    meta = FakeMeta()
    _sync(ws, meta)
    insights = [q for p, q in meta.calls if p == f"act_{ACCOUNT}/insights"]
    assert {q["level"] for q in insights} == {"account", "campaign", "adset", "ad"}
    assert all(q["time_increment"] == 1 and "time_range" in q for q in insights)


def test_backfill_then_range_sums_daily_rows(ws):
    """AC-P1-14a: 90-day backfill in one run, any range sums the stored days; leads are not double-counted."""
    _sync(ws, FakeMeta(campaigns=2, ads_per=2))
    state = ws.scalar(select(AdsDataSyncState))
    assert state.state == "complete" and state.insights_through == TODAY
    assert state.insights_from == TODAY - timedelta(days=hierarchy.DEFAULT_BACKFILL_DAYS)
    since, until = TODAY - timedelta(days=9), TODAY
    total = ws.scalar(select(func.sum(AdsInsightDaily.spend)).where(
        AdsInsightDaily.level == "account", AdsInsightDaily.day.between(since, until)))
    assert total == Decimal("10.25") * 4 * 10
    leads = ws.scalar(select(func.sum(AdsInsightDaily.leads)).where(
        AdsInsightDaily.level == "campaign", AdsInsightDaily.day.between(since, until)))
    assert leads == 4 * 10  # "lead" and "lead_grouped" are the same lead, counted once


def test_resync_replaces_a_day(ws):
    """AC-P1-14b: re-reading a day replaces it — no duplicates, new numbers win."""
    _sync(ws, FakeMeta())
    rows_before = _count(ws, AdsInsightDaily)
    _sync(ws, FakeMeta(spend={TODAY.isoformat(): "99.99"}))
    assert _count(ws, AdsInsightDaily) == rows_before
    today = ws.scalar(select(AdsInsightDaily).where(AdsInsightDaily.level == "ad", AdsInsightDaily.day == TODAY))
    assert today.spend == Decimal("99.99")
    assert ws.scalar(select(func.count()).select_from(AdsInsightDaily).where(AdsInsightDaily.day == TODAY,
                                                                              AdsInsightDaily.level == "ad")) == 1


def test_account_spend_equals_sum_of_campaigns(ws):
    """AC-P1-14c: within Meta's rounding (one cent per row)."""
    _sync(ws, FakeMeta(campaigns=5, adsets_per=2, ads_per=2, spend={(TODAY - timedelta(days=1)).isoformat(): "3.33"}))
    acct = ws.scalar(select(func.sum(AdsInsightDaily.spend)).where(AdsInsightDaily.level == "account"))
    camps = ws.scalar(select(func.sum(AdsInsightDaily.spend)).where(AdsInsightDaily.level == "campaign"))
    rows = _count(ws, AdsInsightDaily, level="campaign")
    assert abs(acct - camps) <= Decimal("0.01") * rows


def test_long_backfill_resumes_and_never_skips_a_gap(ws, monkeypatch):
    monkeypatch.setattr(hierarchy, "MAX_CHUNKS_PER_RUN", 1)
    meta = FakeMeta()
    _sync(ws, meta)
    state = ws.scalar(select(AdsDataSyncState))
    first_through = state.insights_through
    assert state.state == "partial" or state.state == "complete"
    assert first_through == TODAY - timedelta(days=hierarchy.DEFAULT_BACKFILL_DAYS) + timedelta(days=hierarchy.CHUNK_DAYS - 1)
    # the recent days were refreshed too, but progress did not jump over the gap
    assert _count(ws, AdsInsightDaily, level="account", day=TODAY) == 1
    assert state.state != "complete"
    for _ in range(5):
        _sync(ws, FakeMeta())
    state = ws.scalar(select(AdsDataSyncState))
    assert state.insights_through == TODAY and state.state == "complete"
    days = _count(ws, AdsInsightDaily, level="account")
    assert days == hierarchy.DEFAULT_BACKFILL_DAYS + 1


def test_failed_level_is_partial_and_keeps_stored_days(ws):
    _sync(ws, FakeMeta())
    before = _count(ws, AdsInsightDaily, level="adset")
    _sync(ws, FakeMeta(fail={"adset": MetaApiError("boom", code=1)}))
    state = ws.scalar(select(AdsDataSyncState))
    assert state.state == "partial"
    assert any(p["level"] == "adset" for p in state.problems)
    assert _count(ws, AdsInsightDaily, level="adset") == before  # a failed read never wipes stored days


def test_nothing_readable_is_failed_not_zero(ws):
    err = MetaApiError("rate", code=17)
    _sync(ws, FakeMeta(fail={"campaigns": err, "adsets": err, "/ads": err, "insights": err}))
    state = ws.scalar(select(AdsDataSyncState))
    assert state.state == "failed" and state.completed_at is None
    assert {p["error"] for p in state.problems} == {"rate_limited"}
    assert _count(ws, AdsInsightDaily) == 0


def test_page_cap_marks_partial(ws, monkeypatch):
    monkeypatch.setattr(hierarchy, "MAX_PAGES", 1)
    _sync(ws, FakeMeta(campaigns=3, page=2))
    state = ws.scalar(select(AdsDataSyncState))
    assert state.state == "partial"
    assert {"level": "campaign", "stage": "entities", "error": "too_many_pages"} in state.problems
    assert _count(ws, AdsEntity, level="campaign") == 2


def test_campaign_without_ads_is_kept(ws):
    meta = FakeMeta(campaigns=2)
    meta.ads = [a for a in meta.ads if a["campaign_id"] != meta.campaigns[1]["id"]]
    _sync(ws, meta)
    assert _count(ws, AdsEntity, level="campaign") == 2


def test_reach_is_stored_per_day_only(ws):
    _sync(ws, FakeMeta(ads_per=2))
    row = ws.scalar(select(AdsInsightDaily).where(AdsInsightDaily.level == "account", AdsInsightDaily.day == TODAY))
    assert row.reach == 160


def test_sync_refuses_an_unbound_session(db_session):
    bind_workspace(db_session, DEV_WORKSPACE)
    with pytest.raises(RuntimeError):
        hierarchy.run(db_session, _settings(), FakeMeta(), "ws-someone-else", today=TODAY)


# ------------------------------------------------------------------------------------------- read API
def _seeded(ws):
    _sync(ws, FakeMeta(campaigns=3, adsets_per=2, ads_per=2), today=date.today())
    ws.flush()
    return ws.scalar(select(AdsEntity).where(AdsEntity.level == "campaign").order_by(AdsEntity.meta_id).limit(1))


def test_api_lists_campaigns_with_range_metrics_and_state(ws, client):
    from .conftest import api

    _seeded(ws)
    until = date.today()
    since = until - timedelta(days=6)
    body = client.get(api(f"/ads/data?since={since}&until={until}")).json()
    assert body["total"] == 3 and len(body["items"]) == 3
    first = body["items"][0]
    assert first["children"] == 2
    m = first["metrics"]
    assert m["impressions"] == 7 * 4 * 100 and m["leads"] == 7 * 4 and m["daysWithData"] == 7
    assert m["spend"] == pytest.approx(7 * 4 * 10.25)
    assert m["ctr"] == 7.0 and m["cpl"] == pytest.approx(10.25)
    assert m["reach"] is None and m["reachStatus"] == "not_additive"
    acct = body["accounts"][0]
    assert acct["state"] == "complete" and acct["coverage"] == "full" and acct["currency"] == "INR"


def test_api_one_day_reports_reach_and_drills_down(ws, client):
    from .conftest import api

    campaign = _seeded(ws)
    day = date.today()
    sets = client.get(api(f"/ads/data?level=adset&parentId={campaign.meta_id}&since={day}&until={day}")).json()
    assert sets["total"] == 2
    assert sets["items"][0]["metrics"]["reach"] == 160 and sets["items"][0]["metrics"]["reachStatus"] == "reported"
    adset = sets["items"][0]["id"]
    ads = client.get(api(f"/ads/data?level=ad&parentId={adset}")).json()
    assert ads["total"] == 2 and all(a["adsetId"] == adset for a in ads["items"])
    detail = client.get(api(f"/ads/data/campaign/{campaign.meta_id}?since={day - timedelta(days=2)}&until={day}")).json()
    assert [d["day"] for d in detail["days"]] == [(day - timedelta(days=i)).isoformat() for i in (2, 1, 0)]
    assert detail["entity"]["metrics"]["impressions"] == 3 * 4 * 100


def test_api_range_outside_stored_days_is_not_zero(ws, client):
    from .conftest import api

    _seeded(ws)
    old = date.today() - timedelta(days=200)
    body = client.get(api(f"/ads/data?since={old}&until={old + timedelta(days=5)}")).json()
    assert body["accounts"][0]["coverage"] == "none"
    assert all(i["metrics"] is None for i in body["items"])


def test_api_rejects_bad_ranges_and_missing_parent(ws, client):
    from .conftest import api

    assert client.get(api("/ads/data?since=2026-12-10&until=2026-12-01")).status_code == 422
    assert client.get(api("/ads/data?since=2024-01-01&until=2026-12-01")).status_code == 422
    assert client.get(api("/ads/data?level=ad")).status_code == 422
    assert client.get(api("/ads/data/campaign/123")).status_code == 404


def test_api_stale_state(ws, client):
    from .conftest import api

    _seeded(ws)
    state = ws.scalar(select(AdsDataSyncState))
    state.completed_at = state.completed_at - timedelta(hours=27)
    ws.flush()
    assert client.get(api("/ads/data")).json()["accounts"][0]["state"] == "stale"


def test_api_needs_sign_in(anon_client):
    from .conftest import api

    assert anon_client.get(api("/ads/data")).status_code == 401
