"""M-18 — failed or missing ad insights are never shown as 0 on the Ads screens (summary, ad list / detail,
Performance report). Synthetic data only; Meta is the in-process FakeMeta transport."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.services.ads import queries
from app.services.ads.reports import performance

from .conftest import DEV_WORKSPACE, api
from .test_ads_core_api import ads_as  # noqa: F401 — fixture
from .test_ads_core_sync import FakeMeta, run_sync

pytestmark = [pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.usefixtures("live_dev_workspace_with_data")]


@pytest.fixture
def seeded_one_failed(connection, db_url):
    """A mocked Meta sync where the Website campaign's insights read fails (ad 51003)."""
    meta = FakeMeta()
    meta.fail["1003/insights"] = 100
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        bind_workspace(db, DEV_WORKSPACE)
        run_sync(db, db_url, meta)
        db.commit()


def test_failed_insights_are_null_and_left_out_of_totals(seeded_one_failed, ads_as):  # noqa: F811
    owner = ads_as("usr-mansi")
    rows = {r["id"]: r for r in owner.get(api("/ads")).json()}
    failed = rows["51003"]["metrics"]
    assert failed["insightsStatus"] == "failed"
    assert all(failed[k] is None for k in ("impressions", "reach", "clicks", "ctr", "cpc", "cpm", "spend", "leads"))
    ok = rows["51001"]["metrics"]
    assert ok["insightsStatus"] == "ok" and ok["spend"] == 100 and ok["ctr"] == 5

    detail = owner.get(api("/ads/51003")).json()
    assert detail["metrics"]["spend"] is None and detail["metrics"]["insightsStatus"] == "failed"

    summary = owner.get(api("/ads/summary")).json()
    assert summary["adCount"] == 3  # the ad still exists …
    assert summary["spend"] == 200 and summary["impressions"] == 2000  # … but its placeholder zeros are not counted
    assert summary["insightsComplete"] is False
    assert summary["insightsMissing"] == [{"adId": "51003", "adName": "Ad Website", "status": "failed"}]
    assert summary["reach"] is None and summary["reachStatus"] == "not_additive"

    perf = owner.get(api("/ads/performance")).json()
    assert [m["adId"] for m in perf["insightsMissing"]] == ["51003"]
    assert "51003" not in {r["adId"] for r in perf["rows"]}


def test_complete_sync_reports_complete(connection, db_url, ads_as):  # noqa: F811
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        bind_workspace(db, DEV_WORKSPACE)
        run_sync(db, db_url, FakeMeta())
        db.commit()
    summary = ads_as("usr-mansi").get(api("/ads/summary")).json()
    assert summary["insightsComplete"] is True and summary["insightsMissing"] == []


# ------------------------------------------------------------------------------------ pure functions
def test_metrics_out_rules():
    assert queries.insights_status({}) == "not_recorded"  # rows synced before Unit 11
    assert queries.insights_status({"insights_status": "weird"}) == "not_recorded"
    out = queries._metrics_out({"insights_status": "no_data", "impressions": 0, "clicks": 0, "ctr": 0, "cpc": 0, "cpm": 0})
    assert out["impressions"] == 0 and out["ctr"] is None and out["cpm"] is None and out["cpc"] is None  # no base → no ratio
    assert out["insights_status"] == "no_data"
    legacy = queries._metrics_out({"impressions": 10, "clicks": 1, "ctr": 10, "cpc": 2, "cpm": 5, "spend": 2})
    assert legacy["ctr"] == 10 and legacy["insights_status"] == "not_recorded"


def _ad(ad_id: str, status: str, spend: float, impressions: int) -> dict:
    return {"ad_id": ad_id, "campaign_id": f"c{ad_id}", "ad_name": f"Ad {ad_id}", "objective": "OUTCOME_LEADS", "created_time": "2026-09-01",
            "metrics": {"spend": spend, "impressions": impressions, "reach": impressions, "clicks": 1, "ctr": 0, "leads": 1,
                        "insights_status": status},
            "targeting_summary": {}, "leads_data": [], "breakdowns": {}}


def test_performance_names_failed_ads_and_null_ctr_without_impressions():
    report = performance.build([_ad("1", "failed", 0, 0), _ad("2", "ok", 50, 0), _ad("3", "ok", 50, 100)], [])
    assert report["insights_missing"] == [{"ad_id": "1", "ad_name": "Ad 1", "status": "failed"}]
    by_id = {r["ad_id"]: r for r in report["rows"]}
    assert by_id["2"]["ctr"] is None  # spent but no impressions recorded: no click rate, not 0
    assert by_id["3"]["ctr"] == 0
