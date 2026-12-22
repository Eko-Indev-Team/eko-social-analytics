"""P2-3 accuracy of saved live report runs: inclusive dates, ads currencies kept apart with partial coverage stated,
Instagram's 28-day totals never reused for another period, and scheduled periods cut at the workspace's midnight.
Synthetic rows stored the way the syncs store them; Meta is never called."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import AdsDataSyncState, AdsInsightDaily, ReportRun, Workspace
from app.services import live_report_delivery, saved_live_reports

from .conftest import DEV_WORKSPACE
from .test_ads_hierarchy import ws  # noqa: F401 — fixture (db_session bound to the dev workspace)
from .test_dashboard_accuracy import _ig, _ig_total
from .test_live_data_isolation import make_live
from .test_live_report_delivery import add_live, factory, runs
from .test_live_reports_migration import live_report as live_report_row

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
D_FROM, D_TO = date(2026, 12, 1), date(2026, 12, 7)


def _account(ws, account_id: str, currency: str, insights_from: date) -> None:
    ws.add(AdsDataSyncState(account_id=account_id, currency=currency, state="complete", insights_from=insights_from,
                            insights_through=D_TO + timedelta(days=1), completed_at=NOW, attempted_at=NOW))


def _day(ws, account_id: str, day: date, spend, impressions: int = 100, leads: int = 1) -> None:
    ws.add(AdsInsightDaily(level="account", meta_id=account_id, account_id=account_id, day=day, impressions=impressions, clicks=1,
                           link_clicks=1, leads=leads, spend=Decimal(str(spend)), reach=5, synced_at=NOW))


def _run(ws, date_from: date = D_FROM, date_to: date = D_TO) -> ReportRun:
    ws.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(is_demo=False))
    ws.add(live_report_row("rep_acc"))
    ws.flush()
    report = ws.get(type(live_report_row("x")), "rep_acc")
    run = saved_live_reports.new_run(ws, report, trigger="manual", date_from=date_from, date_to=date_to, requested_by="Test")
    saved_live_reports.process_run(ws, run, now=NOW)
    return run


def test_ads_currencies_stay_apart_dates_are_inclusive_and_partial_coverage_is_stated(ws):  # noqa: F811
    _account(ws, "701", "INR", date(2026, 11, 1))
    for i in range(7):
        _day(ws, "701", D_FROM + timedelta(days=i), "100.10")
    _day(ws, "701", D_FROM - timedelta(days=1), 9999)  # the day before the period
    _day(ws, "701", D_TO + timedelta(days=1), 9999)  # the day after
    _account(ws, "702", "USD", date(2026, 12, 4))  # read only from 4 Dec: the period is partly covered
    for i in range(3, 7):
        _day(ws, "702", D_FROM + timedelta(days=i), "2.50", impressions=1000, leads=0)
    ws.flush()
    run = _run(ws)
    assert run.status == "ready"
    groups = {g["currency"]: g for g in run.figures["ads"]["groups"]}
    assert set(groups) == {"INR", "USD"}  # never one total across currencies
    assert groups["INR"]["metrics"]["spend"] == pytest.approx(700.70) and groups["INR"]["metrics"]["impressions"] == 700
    assert groups["INR"]["coverage"] == "full" and groups["INR"]["metrics"]["days_with_data"] == 7
    assert groups["USD"]["metrics"]["spend"] == 10 and groups["USD"]["coverage"] == "partial"
    assert groups["INR"]["metrics"]["reach"] is None  # unique people are never added across days
    text, meta = live_report_delivery.headline(run.figures)
    assert "Ads (INR): spend 700.70" in text and "Ads (USD): spend 10.00" in text
    assert "Ads (USD): spend 10.00, impressions 4,000, leads 0 (partial: some days were not read)" in text
    assert ("Ads spend (INR)", "700.70") in meta and ("Ads spend (USD)", "10.00") in meta


def test_instagram_28_day_totals_are_not_reused_for_a_week(ws):  # noqa: F811
    _ig(ws, "igc_acc", "eko_acc")
    _ig_total(ws, "igc_acc", "reach", 5000)
    run = _run(ws)
    ig = next(o for o in run.figures["organic"] if o["platform"] == "instagram")
    assert ig["reach"]["value"] is None and ig["reach"]["status"] != "reported"  # a 28-day total is not a 7-day figure
    text, _ = live_report_delivery.headline(run.figures)
    assert "reach not available" in text and "5,000" not in text


def test_headline_reads_every_stored_field(ws):  # noqa: F811
    """The e-mail text uses the stored field names: a figure present in the run is never shown as "not available"."""
    from .test_dashboard_accuracy import _fb_day, _page
    _page(ws, "fbp_acc", "Synthetic Page")
    for i in range(7):
        _fb_day(ws, "fbp_acc", D_FROM + timedelta(days=i), new_followers=2, engagements=3, impressions=10, reach=4)
    run = _run(ws)
    text, _ = live_report_delivery.headline(run.figures)
    assert "Facebook Page Synthetic Page: reach" in text and "views 70" in text and "interactions 21" in text
    assert "new followers 14" in text


def test_scheduled_week_is_cut_at_the_workspace_midnight(connection):
    """Asia/Kolkata (UTC+5:30): 20 Dec 18:00 UTC is Sunday 23:30 local, the week of 14–20 Dec has not ended yet."""
    make_live(connection)
    add_live(connection, "rep_tz", created_at=datetime(2026, 11, 1, tzinfo=timezone.utc))
    with Session(bind=connection) as s:
        assert s.scalar(select(Workspace.timezone).where(Workspace.id == DEV_WORKSPACE)).startswith("Asia/Kolkata")
    live_report_delivery.run(factory(connection), now=datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc))
    assert [r.period_key for r in runs(connection, "rep_tz")] == ["2026-W50"]
    live_report_delivery.run(factory(connection), now=datetime(2026, 12, 20, 18, 31, tzinfo=timezone.utc))  # Monday 00:01 local
    got = [(r.period_key, r.period_from, r.period_to) for r in runs(connection, "rep_tz")]
    assert got == [("2026-W50", date(2026, 12, 7), date(2026, 12, 13)), ("2026-W51", date(2026, 12, 14), date(2026, 12, 20))]
