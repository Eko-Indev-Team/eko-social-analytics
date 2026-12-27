"""Batch 14 (P1-2; P2-3 AC-a): ``GET /reports/live`` and ``/reports/live.csv``. Every figure equals a direct query of the
synced source tables; a missing figure is unavailable (never 0); sample rows and other workspaces are never read.
Synthetic rows stored the way the syncs store them; Meta is never called."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from app.models import AdsInsightDaily, FacebookPageDaily
from app.services import dashboard_live

from .conftest import api
from .test_ads_hierarchy import _seeded, ws  # noqa: F401 — fixture
from .test_dashboard_accuracy import D_FROM, D_TO, NOW, _fb_day, _ig, _ig_total, _page, _seed, live  # noqa: F401 — fixture
from .test_isolation import OTHER, other_workspace  # noqa: F401  (shared second-tenant fixture)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(dashboard_live, "_now", lambda: NOW.astimezone(dashboard_live.timezone.utc))


def _report(client, days: int = 28) -> dict:
    r = client.get(api(f"/reports/live?days={days}"))
    assert r.status_code == 200, r.text
    return r.json()


def _csv(client, days: int = 28) -> list[dict]:
    r = client.get(api(f"/reports/live.csv?days={days}"))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    return list(csv.DictReader(io.StringIO(r.text)))


def test_organic_figures_equal_a_direct_query_of_the_synced_rows(client, live, fixed_now):
    def seed(s):
        _page(s, "fbp_rep", "Synthetic Page")
        for i in range(28):
            _fb_day(s, "fbp_rep", D_FROM + timedelta(days=i), new_followers=i % 3, engagements=10 + i, impressions=100 + i, reach=50)
        _fb_day(s, "fbp_rep", D_FROM - timedelta(days=1), new_followers=999, engagements=999, impressions=999)  # outside the period
        _ig(s, "igc_rep", "eko_one")
        _ig_total(s, "igc_rep", "reach", 5000)
    _seed(live, seed)
    body = _report(client)
    assert body["status"] == "ready" and body["kind"] == "performance_summary"
    assert body["period"]["dateFrom"] == D_FROM.isoformat() and body["period"]["dateTo"] == D_TO.isoformat()
    fb = next(o for o in body["organic"] if o["platform"] == "facebook")
    with live.begin_nested():
        direct = live.execute(select(func.sum(FacebookPageDaily.new_followers), func.sum(FacebookPageDaily.engagements),
                                     func.sum(FacebookPageDaily.impressions))
                              .where(FacebookPageDaily.page_id == "fbp_rep", FacebookPageDaily.date.between(D_FROM, D_TO))).one()
    assert (fb["newFollowers"]["value"], fb["interactions"]["value"], fb["views"]["value"]) == tuple(direct)
    ig = next(o for o in body["organic"] if o["platform"] == "instagram")
    assert ig["reach"]["value"] == 5000  # Instagram's own 28-day total, never a sum of days
    # The report is the dashboard's figures for the same period, not a second calculation.
    dash = client.get(api("/dashboard/metrics?days=28")).json()
    assert body["organic"] == dash["organic"] and body["leads"] == dash["leads"]


def test_csv_has_the_same_figures_and_blank_cells_for_missing_ones(client, live, fixed_now):
    def seed(s):
        _page(s, "fbp_rep", "=HYPERLINK(\"x\")")  # a formula-like name is neutralised
        for i in range(28):
            _fb_day(s, "fbp_rep", D_FROM + timedelta(days=i), engagements=5)
    _seed(live, seed)
    body = _report(client)
    rows = _csv(client)
    fb = [r for r in rows if r["section"] == "organic_facebook"]
    assert {r["source"] for r in fb} == {"'=HYPERLINK(\"x\")"}
    by_metric = {r["metric"]: r for r in fb}
    assert by_metric["interactions"]["value"] == "140" and by_metric["interactions"]["status"] == body["organic"][0]["interactions"]["status"]
    assert by_metric["views"]["value"] == "" and by_metric["views"]["status"] != "ok"  # not synced: blank, never 0
    assert all(r["period_from"] == D_FROM.isoformat() and r["period_to"] == D_TO.isoformat() for r in rows)
    assert {r["section"] for r in rows} >= {"organic_facebook", "leads"}


def test_ads_figures_equal_the_stored_daily_rows_per_currency(ws, client):  # noqa: F811
    _seeded(ws)
    body = _report(client, days=7)
    d0, d1 = date.fromisoformat(body["period"]["dateFrom"]), date.fromisoformat(body["period"]["dateTo"])
    [group] = body["ads"]["groups"]
    direct = ws.execute(select(func.sum(AdsInsightDaily.impressions), func.sum(AdsInsightDaily.clicks), func.sum(AdsInsightDaily.leads),
                               func.sum(AdsInsightDaily.spend))
                        .where(AdsInsightDaily.level == "account", AdsInsightDaily.day.between(d0, d1))).one()
    m = group["metrics"]
    assert (m["impressions"], m["clicks"], m["leads"]) == tuple(int(x) for x in direct[:3])
    assert m["spend"] == pytest.approx(float(direct[3]))
    assert group["currency"] == "INR" and m["reach"] is None  # unique people are never added across days
    ads_rows = [r for r in _csv(client, days=7) if r["section"] == "ads"]
    assert {r["currency"] for r in ads_rows} == {"INR"}
    assert next(r for r in ads_rows if r["metric"] == "impressions")["value"] == str(m["impressions"])


def test_nothing_synced_is_no_data_without_figures(client, live, fixed_now):
    body = _report(client)
    assert body["status"] == "no_data" and body["organic"] == [] and body["ads"]["groups"] == []
    # Only the lead counts remain: a count of stored lead records, where 0 is a true count (no organic or ad rows at all).
    assert all(r["section"] == "leads" and r["value"] in ("", "0") for r in _csv(client))


def test_another_workspace_is_never_read(client, live, fixed_now, other_workspace):
    def seed(s):
        _page(s, "fbp_rep", "Ours")
        from app.models import FacebookPage
        s.add(FacebookPage(id="fbp_theirs", workspace_id=OTHER, page_id="10theirs", name="Theirs", status="connected",
                           connected_at=NOW, last_synced_at=NOW))
        s.flush()
    _seed(live, seed)
    names = {o["name"] for o in _report(client)["organic"]}
    assert names == {"Ours"}


def test_unsupported_period_is_refused(client, live):
    assert client.get(api("/reports/live?days=14")).status_code == 422
    assert client.get(api("/reports/live.csv?days=0")).status_code == 422


def test_saved_report_routes_still_resolve(client):
    assert client.get(api("/reports")).status_code == 200
