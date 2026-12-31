"""Unit 11 (METRICS-1 Wave 1): the live dashboard's numbers. One regression test per corrected metric.

Synthetic rows only, stored the way the existing syncs store them; Meta is never called. ``now`` is fixed at
2026-12-17 12:00 IST, so the default 28-day period is 2026-11-19 … 2026-12-16 (complete days, workspace timezone).

Corrected definitions (docs/METRICS.md §3.1, findings M-1 … M-5, M-8 … M-10, M-13, M-14, M-23):
reach is never added across days, sources or platforms; views are never added to impressions; missing data is
unavailable / partial (never 0); ads are grouped per account currency; CTR / CPC use all clicks within one currency;
cost per ad lead uses only lead-ad spend; one person submitting several forms is one person.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import (AdsLead, AdsMetaAd, FacebookPage, FacebookPageDaily, FacebookPost, InstagramAccountInsight, InstagramConnection,
                        InstagramMedia, InstagramMediaInsight, Lead)
from app.models.enums import IgConnectionStatus
from app.services import dashboard_live

from .conftest import DEV_WORKSPACE, api, make_workspace_live
from .test_isolation import OTHER, other_workspace  # noqa: F401  (shared second-tenant fixture)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=IST)
D_TO = date(2026, 12, 16)
D_FROM = date(2026, 11, 19)
SYNC = datetime(2026, 12, 17, 5, 0, tzinfo=timezone.utc)
OLD_SYNC = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(dashboard_live, "_now", lambda: NOW.astimezone(timezone.utc))


def _ig(s: Session, cid: str, username: str, *, followers: int | None = 1000, synced=SYNC, status=IgConnectionStatus.connected) -> None:
    s.add(InstagramConnection(id=cid, workspace_id=DEV_WORKSPACE, ig_user_id=f"1784{cid}", username=username, status=status, granted_scopes=[],
                              connected_at=SYNC - timedelta(days=60), last_synced_at=synced, followers_count=followers))
    s.flush()


def _ig_total(s: Session, cid: str, metric: str, value: int | None, *, at=SYNC) -> None:
    s.add(InstagramAccountInsight(workspace_id=DEV_WORKSPACE, connection_id=cid, metric=metric, metric_type="total_value", period="day",
                                  range_start=at - timedelta(days=28), range_end=at, value=value,
                                  status="ok" if value is not None else "unavailable", captured_at=at, api_version="v26.0"))
    s.flush()


def _ig_day(s: Session, cid: str, day: date, value: int | None, *, at=SYNC) -> None:
    start = datetime(day.year, day.month, day.day, tzinfo=IST)
    s.add(InstagramAccountInsight(workspace_id=DEV_WORKSPACE, connection_id=cid, metric="reach", metric_type="time_series", period="day",
                                  range_start=start, range_end=start + timedelta(days=1), value=value,
                                  status="ok" if value is not None else "unavailable", captured_at=at, api_version="v26.0"))
    s.flush()


def _page(s: Session, pid: str, name: str, *, synced=SYNC, followers: int | None = None) -> None:
    s.add(FacebookPage(id=pid, workspace_id=DEV_WORKSPACE, page_id=f"10{pid}", name=name, status="connected",
                       connected_at=SYNC - timedelta(days=60), last_synced_at=synced, followers_count=followers))
    s.flush()


def _fb_day(s: Session, pid: str, day: date, *, followers=None, new_followers=None, reach=None, impressions=None, engagements=None, at=SYNC,
            unfollows=None, page_views=None):
    s.add(FacebookPageDaily(workspace_id=DEV_WORKSPACE, page_id=pid, date=day, followers=followers, new_followers=new_followers, reach=reach,
                            impressions=impressions, engagements=engagements, captured_at=at, unfollows=unfollows, page_views=page_views))
    s.flush()


def _ad(s: Session, ad_id: str, *, account="act_1", currency: str | None = "INR", spend=0.0, impressions=0, clicks=0, reach=0,
        lead_form: str | None = None, status="ok", platform_rows: list[dict] | None = None, seen=SYNC, leads=0) -> None:
    metrics = {"impressions": impressions, "reach": reach, "clicks": clicks, "ctr": 0.0, "cpc": 0.0, "cpm": 0.0, "spend": spend,
               "link_clicks": 0, "landing_page_views": 0, "leads": leads, "insights_status": status}
    if currency is not None:
        metrics["account_currency"] = currency
    s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id=ad_id, account_id=account, account_name=f"Account {account}", campaign_id=f"c{ad_id}",
                    campaign_name=f"Campaign {ad_id}", ad_name=f"Ad {ad_id}", status="ACTIVE", metrics=metrics,
                    breakdowns={"platform": platform_rows} if platform_rows is not None else {}, lead_form_id=lead_form, last_seen_at=seen))
    s.flush()


def _ad_lead(s: Session, meta_id: str, ad_id: str | None, created: str, *, platform: str | None = "facebook", phone: str | None = None,
             quality: str = "needs_info") -> None:
    s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id=meta_id, ad_id=ad_id, created_time=created, platform=platform, phone=phone,
                  qualification_status=quality, answers={}))
    s.flush()


def _ig_lead(s: Session, lid: str, handle: str, created: datetime, *, quality: str | None = None) -> None:
    campaign = s.scalar(text("SELECT id FROM campaigns WHERE workspace_id = :w ORDER BY id LIMIT 1"), {"w": DEV_WORKSPACE})
    s.add(Lead(id=lid, workspace_id=DEV_WORKSPACE, campaign_id=campaign, name=f"Person {lid}", handle=handle, location="Testpur", score=40,
               status="new", source="comment", last_contact_label="x", first_message="hi", qualification_status=quality,
               created_at=created))
    s.flush()


@pytest.fixture
def live(connection):
    make_workspace_live(connection)
    return connection


def _seed(connection, fn) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        fn(s)
        s.commit()


def _metrics(client, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    r = client.get(api(f"/dashboard/metrics{'?' + q if q else ''}"))
    assert r.status_code == 200, r.text
    return r.json()


def _source(body, platform):
    return [o for o in body["organic"] if o["platform"] == platform]


# =================================================================================================== period
def test_period_is_complete_days_in_the_workspace_timezone(client, live):
    body = _metrics(client)
    assert body["period"] == {"days": 28, "dateFrom": D_FROM.isoformat(), "dateTo": D_TO.isoformat(), "timezone": "Asia/Kolkata"}
    assert _metrics(client, days=7)["period"]["dateFrom"] == "2026-12-10"


def test_unsupported_period_is_refused(client, live):
    assert client.get(api("/dashboard/metrics?days=14")).status_code == 422
    assert client.get(api("/dashboard/growth?days=0")).status_code == 422


def test_workspace_timezone_label_resolves_to_its_iana_zone():
    assert dashboard_live._zone("Asia/Kolkata (IST, UTC+05:30)").key == "Asia/Kolkata"
    assert dashboard_live._zone("Not/AZone").key == "UTC"
    assert dashboard_live._zone(None).key == "UTC"


# =================================================================================================== M-1 / M-2: reach
def test_reach_is_never_added_across_sources_or_days(client, live):
    def seed(s):
        _ig(s, "igc_u11a", "eko_one")
        _ig(s, "igc_u11b", "eko_two")
        _ig_total(s, "igc_u11a", "reach", 5000)
        _ig_total(s, "igc_u11b", "reach", 3000)
        _page(s, "fbp_u11", "Synthetic Page One")
        for i in range(28):
            _fb_day(s, "fbp_u11", D_FROM + timedelta(days=i), reach=100)
    _seed(live, seed)
    body = _metrics(client)
    ig = {o["name"]: o["reach"] for o in _source(body, "instagram")}
    assert ig["@eko_one"]["value"] == 5000 and ig["@eko_one"]["status"] == "reported"
    assert ig["@eko_two"]["value"] == 3000
    fb = _source(body, "facebook")[0]["reach"]
    assert fb == {"value": None, "status": "unavailable", "stale": False, "capturedAt": None, "reason": "not_additive", "missing": []}
    # No total reach anywhere in the document (no 8000, no 8000 + 2800).
    assert "reach" not in body["leads"] and all("reach" not in a for a in body["ads"])


def test_instagram_28_day_totals_are_shown_only_for_a_28_day_period(client, live):
    _seed(live, lambda s: (_ig(s, "igc_u11a", "eko_one"), _ig_total(s, "igc_u11a", "reach", 5000), _ig_total(s, "igc_u11a", "views", 9000)))
    for days in (7, 30, 90):
        src = _source(_metrics(client, days=days), "instagram")[0]
        assert src["reach"]["status"] == "unavailable" and src["reach"]["reason"] == "period_not_supported"
        assert src["views"]["value"] is None
    assert _source(_metrics(client, days=28), "instagram")[0]["views"]["value"] == 9000


# =================================================================================================== M-4: views vs impressions
def test_views_are_per_source_and_never_combined_with_ad_impressions(client, live):
    def seed(s):
        _ig(s, "igc_u11a", "eko_one")
        _ig_total(s, "igc_u11a", "views", 9000)
        _page(s, "fbp_u11", "Synthetic Page One")
        for i in range(28):
            _fb_day(s, "fbp_u11", D_FROM + timedelta(days=i), impressions=50)
        _ad(s, "ad1", spend=100, impressions=40000, clicks=400)
    _seed(live, seed)
    body = _metrics(client)
    assert _source(body, "instagram")[0]["views"]["value"] == 9000
    assert _source(body, "facebook")[0]["views"]["value"] == 1400
    assert body["ads"][0]["impressions"]["value"] == 40000
    assert 9000 + 1400 + 40000 not in [m["value"] for a in body["ads"] for m in a.values() if isinstance(m, dict)]


# =================================================================================================== M-5 / M-8: missing data
def test_facebook_sum_with_missing_days_is_partial_not_complete(client, live):
    def seed(s):
        _page(s, "fbp_u11", "Synthetic Page One")
        for i in range(20):  # 8 of 28 days not synced
            _fb_day(s, "fbp_u11", D_FROM + timedelta(days=i), new_followers=2, engagements=10, impressions=None)
    _seed(live, seed)
    src = _source(_metrics(client), "facebook")[0]
    assert src["newFollowers"]["value"] == 40 and src["newFollowers"]["status"] == "partial"
    assert src["newFollowers"]["missing"] == [{"platform": "facebook", "accountId": "fbp_u11", "name": "Synthetic Page One", "reason": "not_synced"}]
    assert src["interactions"]["value"] == 200 and src["interactions"]["status"] == "partial"
    assert src["views"] == {"value": None, "status": "unavailable", "stale": False, "capturedAt": None, "reason": "not_synced", "missing": []}


def test_a_reported_zero_is_zero_and_a_missing_value_is_unavailable(client, live):
    def seed(s):
        _ig(s, "igc_u11a", "eko_one")
        _ig_total(s, "igc_u11a", "reach", 0)
        _ig_total(s, "igc_u11a", "views", None)
    _seed(live, seed)
    src = _source(_metrics(client), "instagram")[0]
    assert src["reach"]["value"] == 0 and src["reach"]["status"] == "reported"
    assert src["views"]["value"] is None and src["views"]["reason"] == "not_collected"
    assert src["interactions"]["reason"] == "not_synced"
    assert src["newFollowers"]["reason"] == "not_collected"


def test_values_older_than_the_refresh_policy_are_stale(client, live):
    _seed(live, lambda s: (_ig(s, "igc_u11a", "eko_old", synced=OLD_SYNC), _ig_total(s, "igc_u11a", "reach", 10, at=OLD_SYNC)))
    body = _metrics(client)
    src = _source(body, "instagram")[0]
    assert src["followers"]["stale"] is True and src["reach"]["stale"] is True
    assert [x["stale"] for x in body["sources"] if x["platform"] == "instagram"] == [True]


# =================================================================================================== M-3: engagement rate
def test_engagement_rate_uses_one_source_and_one_window(client, live):
    def seed(s):
        _ig(s, "igc_u11a", "eko_one")
        _ig_total(s, "igc_u11a", "reach", 4000)
        _ig_total(s, "igc_u11a", "total_interactions", 200)
        _page(s, "fbp_u11", "Synthetic Page One")
        _fb_day(s, "fbp_u11", D_TO, engagements=50, reach=100)
    _seed(live, seed)
    body = _metrics(client)
    assert _source(body, "instagram")[0]["engagementRate"]["value"] == 5.0
    assert _source(body, "facebook")[0]["engagementRate"]["reason"] == "not_additive"


# =================================================================================================== ads: M-9 / M-10 / M-13 / M-23
def test_ads_are_grouped_by_account_currency_and_never_added_across_currencies(client, live):
    def seed(s):
        _ad(s, "ad1", account="act_1", currency="INR", spend=1000, impressions=10000, clicks=100)
        _ad(s, "ad2", account="act_2", currency="USD", spend=50, impressions=5000, clicks=25)
        _ad(s, "ad3", account="act_3", currency=None, spend=7, impressions=70, clicks=7)
    _seed(live, seed)
    ads = {a["currency"]: a for a in _metrics(client)["ads"]}
    assert set(ads) == {"INR", "USD", None}
    assert ads["INR"]["spend"]["value"] == 1000 and ads["USD"]["spend"]["value"] == 50 and ads[None]["spend"]["value"] == 7
    assert ads["INR"]["ctrAllClicks"]["value"] == 1.0 and ads["INR"]["cpcAllClicks"]["value"] == 10.0
    assert ads["USD"]["cpcAllClicks"]["value"] == 2.0
    assert 1057 not in [a["spend"]["value"] for a in ads.values()]


def test_failed_insights_reads_are_excluded_and_named_never_zero(client, live):
    def seed(s):
        _ad(s, "ad1", spend=1000, impressions=10000, clicks=100)
        _ad(s, "ad_failed", status="failed")
    _seed(live, seed)
    inr = _metrics(client)["ads"][0]
    assert inr["ads"] == 1 and inr["spend"]["value"] == 1000 and inr["spend"]["status"] == "partial"
    assert inr["spend"]["missing"] == [{"platform": "meta_ads", "accountId": "ad_failed", "name": "Ad ad_failed", "reason": "insights_failed"}]
    assert inr["ctrAllClicks"]["status"] == "partial"


def test_only_failed_ads_make_the_ads_block_unavailable(client, live):
    _seed(live, lambda s: _ad(s, "ad_failed", status="failed"))
    inr = _metrics(client)["ads"][0]
    assert inr["ads"] == 0 and inr["spend"]["value"] is None and inr["spend"]["reason"] == "insights_failed"


def test_ctr_and_cpc_are_unavailable_without_impressions_or_clicks(client, live):
    _seed(live, lambda s: _ad(s, "ad1", spend=10, impressions=0, clicks=0))
    inr = _metrics(client)["ads"][0]
    assert inr["ctrAllClicks"]["reason"] == "no_impressions" and inr["cpcAllClicks"]["reason"] == "no_clicks"
    assert inr["spend"]["value"] == 10


def test_cost_per_ad_lead_uses_only_lead_ad_spend(client, live):
    def seed(s):
        _ad(s, "ad_lead", spend=600, impressions=6000, clicks=60, lead_form="F1")
        _ad(s, "ad_traffic", spend=400, impressions=4000, clicks=40)
        for i in range(3):
            _ad_lead(s, f"9100{i}", "ad_lead", "2026-12-01T10:00:00+0000", phone=f"+91980000010{i}")
    _seed(live, seed)
    inr = _metrics(client)["ads"][0]
    assert inr["spend"]["value"] == 1000
    assert inr["leadAdSpend"]["value"] == 600 and inr["adLeads"]["value"] == 3
    assert inr["costPerAdLead"]["value"] == 200.0  # not 1000 / 3


def test_cost_per_ad_lead_without_lead_ads_or_leads(client, live):
    _seed(live, lambda s: _ad(s, "ad_traffic", spend=400, impressions=4000, clicks=40))
    assert _metrics(client)["ads"][0]["costPerAdLead"]["reason"] == "no_lead_ads"
    _seed(live, lambda s: _ad(s, "ad_lead", spend=100, impressions=10, clicks=1, lead_form="F9"))
    assert _metrics(client)["ads"][0]["costPerAdLead"]["reason"] == "no_leads"


def test_cost_per_ad_lead_uses_meta_reported_leads_when_none_were_downloaded(client, live):
    """Meta's lead download returned nothing in production (app mode / Leads Access) while insights counted 757 leads:
    the dashboard then uses Meta's count instead of showing "No leads yet"."""
    rows = [{"publisher_platform": "facebook", "spend": "300", "impressions": "3000", "clicks": "30",
             "actions": [{"action_type": "lead", "value": "6"}, {"action_type": "onsite_conversion.lead_grouped", "value": "6"}]},
            {"publisher_platform": "instagram", "spend": "100", "impressions": "1000", "clicks": "10",
             "actions": [{"action_type": "lead", "value": "2"}]}]
    _seed(live, lambda s: _ad(s, "ad_lead", spend=400, impressions=4000, clicks=40, lead_form="F1", leads=8, platform_rows=rows))
    inr = _metrics(client)["ads"][0]
    assert inr["adLeads"]["value"] == 8 and inr["costPerAdLead"]["value"] == 50.0
    fb = _metrics(client, platform="facebook")["ads"][0]
    assert fb["adLeads"]["value"] == 6 and fb["costPerAdLead"]["value"] == 50.0  # same lead under two action types: counted once
    assert _metrics(client, platform="instagram")["ads"][0]["costPerAdLead"]["value"] == 50.0


def test_platform_ads_come_from_the_placement_breakdown_and_missing_breakdowns_are_partial(client, live):
    rows = [{"publisher_platform": "facebook", "spend": "300", "impressions": "3000", "clicks": "30"},
            {"publisher_platform": "messenger", "spend": "50", "impressions": "500", "clicks": "5"},
            {"publisher_platform": "instagram", "spend": "650", "impressions": "6500", "clicks": "65"}]
    def seed(s):
        _ad(s, "ad1", spend=1000, impressions=10000, clicks=100, platform_rows=rows)
        _ad(s, "ad2", spend=500, impressions=500, clicks=5)  # no breakdown stored
    _seed(live, seed)
    fb = _metrics(client, platform="facebook")["ads"][0]
    assert fb["spend"]["value"] == 350 and fb["impressions"]["value"] == 3500 and fb["spend"]["status"] == "partial"
    assert fb["spend"]["missing"][0]["reason"] == "breakdown_missing"
    ig = _metrics(client, platform="instagram")["ads"][0]
    assert ig["spend"]["value"] == 650 and ig["ctrAllClicks"]["value"] == 1.0


# =================================================================================================== leads: duplicates
def test_one_person_on_several_forms_is_one_person(client, live):
    def seed(s):
        _ad(s, "ad1", lead_form="F1")
        _ad(s, "ad2", lead_form="F2")
        _ad_lead(s, "92001", "ad1", "2026-12-01T10:00:00+0000", phone="+91 98000 00201", platform="facebook")
        _ad_lead(s, "92002", "ad2", "2026-12-02T10:00:00+0000", phone="098000-00201", platform="instagram")  # same number
        _ad_lead(s, "92003", "ad2", "2026-12-03T10:00:00+0000", phone="9800000202", platform="instagram", quality="sbi_strong")
        _ad_lead(s, "92004", "ad2", "2026-12-03T11:00:00+0000", phone=None, platform=None)  # unmatched: its own person
        _ad_lead(s, "92005", "ad2", "2026-12-04T11:00:00+0000", phone="12345", platform=None)  # not a mobile number
        _ad_lead(s, "92006", None, "2026-12-04T12:00:00+0000", phone="9800000299")  # not assigned to an ad: not listed, not counted
    _seed(live, seed)
    leads = _metrics(client)["leads"]
    assert leads["adLeadSubmissions"]["value"] == 5
    assert leads["adLeadPeople"]["value"] == 4 and leads["duplicateSubmissions"]["value"] == 1
    assert leads["adLeadsFacebook"]["value"] == 1 and leads["adLeadsInstagram"]["value"] == 2 and leads["adLeadsPlatformUnknown"]["value"] == 2
    assert leads["stronglyQualified"]["value"] == 1
    assert leads["total"]["value"] == 4 and leads["totalIsUpperBound"] is False


def test_a_lead_stored_by_webhook_and_sync_is_one_record(live):
    with Session(bind=live, join_transaction_mode="create_savepoint") as s:
        _ad_lead(s, "93001", None, "2026-12-01T10:00:00+0000")
        with pytest.raises(Exception):
            with s.begin_nested():
                _ad_lead(s, "93001", None, "2026-12-01T10:00:00+0000")


def test_leads_are_dated_by_when_they_became_leads(client, live):
    def seed(s):
        _ad(s, "ad1", lead_form="F1")
        _ad_lead(s, "94001", "ad1", "2026-11-18T23:00:00+0000")   # 19 Nov 04:30 IST → inside
        _ad_lead(s, "94002", "ad1", "2026-11-18T18:00:00+0000")   # 18 Nov 23:30 IST → before the period
        _ad_lead(s, "94003", "ad1", "2026-12-16T18:29:00+0000")   # 16 Dec 23:59 IST → inside
        _ad_lead(s, "94004", "ad1", "2026-12-16T18:31:00+0000")   # 17 Dec IST (today) → outside
        _ig_lead(s, "lead-u11-1", "u11_handle_1", datetime(2026, 12, 5, tzinfo=timezone.utc))
        _ig_lead(s, "lead-u11-2", "u11_handle_2", datetime(2026, 10, 5, tzinfo=timezone.utc))
    _seed(live, seed)
    leads = _metrics(client)["leads"]
    assert leads["adLeadSubmissions"]["value"] == 2
    assert leads["instagramConversations"]["value"] == 1
    assert leads["total"]["value"] == 3 and leads["totalIsUpperBound"] is True


def test_platform_filter_on_leads(client, live):
    def seed(s):
        _ad(s, "ad1", lead_form="F1")
        _ad_lead(s, "95001", "ad1", "2026-12-01T10:00:00+0000", platform="facebook", phone="9800000301")
        _ad_lead(s, "95002", "ad1", "2026-12-01T10:00:00+0000", platform="instagram", phone="9800000302")
        _ig_lead(s, "lead-u11-3", "u11_handle_3", datetime(2026, 12, 5, tzinfo=timezone.utc))
    _seed(live, seed)
    fb = _metrics(client, platform="facebook")["leads"]
    assert fb["total"]["value"] == 1 and fb["instagramConversations"]["status"] == "not_applicable"
    ig = _metrics(client, platform="instagram")["leads"]
    assert ig["total"]["value"] == 2 and ig["adLeadsFacebook"]["status"] == "not_applicable"


# =================================================================================================== growth
def test_growth_series_are_per_source_with_gaps_as_null(client, live):
    def seed(s):
        _ig(s, "igc_u11a", "eko_one")
        _ig_day(s, "igc_u11a", D_TO, 300)
        _ig_day(s, "igc_u11a", D_TO - timedelta(days=1), None)
        _page(s, "fbp_u11", "Synthetic Page One")
        _fb_day(s, "fbp_u11", D_TO, followers=1200, reach=80, impressions=90)
    _seed(live, seed)
    r = client.get(api("/dashboard/growth?days=7"))
    assert r.status_code == 200
    series = {(x["platform"], x["metric"]): x for x in r.json()["series"]}
    assert set(series) == {("instagram", "reach"), ("facebook", "followers"), ("facebook", "reach"), ("facebook", "views")}
    ig = series[("instagram", "reach")]["points"]
    assert len(ig) == 7 and ig[-1] == {"date": "2026-12-16", "value": 300} and ig[-2]["value"] is None and ig[0]["value"] is None
    assert series[("facebook", "followers")]["points"][-1]["value"] == 1200


# =================================================================================================== best posts
def test_best_posts_rank_each_platform_separately_and_skip_missing_values(client, live):
    def seed(s):
        _ig(s, "igc_u11a", "eko_one")
        for mid, day, reach in (("m1", 3, 500), ("m2", 4, 900), ("m3", 5, None), ("m_old", -40, 99999)):
            s.add(InstagramMedia(id=mid, workspace_id=DEV_WORKSPACE, connection_id="igc_u11a", ig_media_id=f"ig{mid}", media_type="IMAGE",
                                 media_product_type="FEED", caption=f"Post {mid}", posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(days=day),
                                 like_count=10, comments_count=1, first_seen_at=SYNC, last_seen_at=SYNC))
            s.flush()
            s.add(InstagramMediaInsight(workspace_id=DEV_WORKSPACE, media_id=mid, metric="reach", period="lifetime", value=reach,
                                        status="ok" if reach is not None else "unavailable", captured_at=SYNC, api_version="v26.0"))
        _page(s, "fbp_u11", "Synthetic Page One")
        s.add(FacebookPost(id="p1", workspace_id=DEV_WORKSPACE, page_id="fbp_u11", fb_post_id="10_p1", message="FB post", created_time=datetime(2026, 12, 2, tzinfo=timezone.utc),
                           reach=700, status="published", last_synced_at=SYNC))
        s.flush()
    _seed(live, seed)
    body = client.get(api("/dashboard/best-posts?days=28&metric=reach")).json()
    by = {p["platform"]: p for p in body["platforms"]}
    assert [i["id"] for i in by["instagram"]["items"]] == ["m2", "m1"] and by["instagram"]["excluded"] == 1
    assert [i["metricValue"] for i in by["facebook"]["items"]] == [700]
    saves = {p["platform"]: p for p in client.get(api("/dashboard/best-posts?metric=saves")).json()["platforms"]}
    assert saves["facebook"]["notApplicable"] is True


# =================================================================================================== legacy endpoint / isolation
def test_legacy_summary_is_not_served_to_live_workspaces(client, live):
    r = client.get(api("/dashboard/summary"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "data_unavailable"


def test_legacy_summary_still_serves_the_demo_workspace(client):
    r = client.get(api("/dashboard/summary"))
    assert r.status_code == 200 and "kpis" in r.json()


def test_another_workspaces_rows_are_never_counted(client, live, connection, other_workspace):  # noqa: F811
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(AdsMetaAd(workspace_id=OTHER, ad_id="ad_other", account_id="act_9", campaign_id="cx", metrics={"spend": 999, "account_currency": "INR"},
                        last_seen_at=SYNC))
        s.add(AdsLead(workspace_id=OTHER, meta_lead_id="99999", created_time="2026-12-01T10:00:00+0000", answers={}))
        s.commit()
    body = _metrics(client)
    assert body["ads"] == [] and body["leads"]["adLeadSubmissions"]["value"] == 0


def test_live_dashboard_needs_authentication(anon_client):
    for path in ("/dashboard/metrics", "/dashboard/growth", "/dashboard/best-posts"):
        assert anon_client.get(api(path)).status_code == 401


# =================================================================================================== Facebook Page screen (Batch 9)
def test_facebook_page_summary_uses_the_dashboard_period_and_rules(client, live):
    """GET /facebook/pages/{id}/summary: M-1, M-2, M-3, M-5, M-9, M-13 on the Facebook Page screen."""
    start = D_TO - timedelta(days=29)

    def seed(s):
        _page(s, "fbpg_b9", "Synthetic Page Nine", followers=4000)
        for i in range(30):
            _fb_day(s, "fbpg_b9", start + timedelta(days=i), followers=3900 + i, new_followers=3, unfollows=1, reach=100,
                    impressions=50, engagements=10, page_views=2)
        # Outside the period: the day before it, and today (still being counted). Neither may be included.
        for day in (start - timedelta(days=1), D_TO + timedelta(days=1)):
            _fb_day(s, "fbpg_b9", day, followers=9999, new_followers=500, unfollows=0, reach=9999, impressions=9999, engagements=9999,
                    page_views=9999)
    _seed(live, seed)
    r = client.get(api("/facebook/pages/fbpg_b9/summary?days=30"))
    assert r.status_code == 200, r.text
    body = r.json()
    m = body["metrics"]
    assert body["period"] == {"days": 30, "dateFrom": start.isoformat(), "dateTo": D_TO.isoformat(), "timezone": "Asia/Kolkata"}
    assert m["followers"]["value"] == 3929 and m["followers"]["status"] == "reported"  # the last day of the period, not today
    assert (m["newFollowers"]["value"], m["unfollows"]["value"]) == (90, 30)
    assert m["netFollowers"] == {**m["netFollowers"], "value": 60, "status": "reported"} and body["followersDelta"] == 60
    assert m["views"]["value"] == 1500 and m["engagements"]["value"] == 300 and m["pageViews"]["value"] == 60
    assert all(m[k]["status"] == "reported" for k in ("views", "engagements", "pageViews"))
    assert m["reach"]["reason"] == m["engagementRate"]["reason"] == "not_additive"  # 30 × 100 = 3000 is never shown
    assert body["reach"] is None and body["engagementRate"] is None and body["impressions"] is None
    assert [d["date"] for d in body["daily"]] == [(start + timedelta(days=i)).isoformat() for i in range(30)]


def test_facebook_page_summary_with_a_missing_day_has_no_follower_delta(client, live):
    def seed(s):
        _page(s, "fbpg_b9b", "Synthetic Page Ten")
        for i in range(30):
            if i != 4:
                _fb_day(s, "fbpg_b9b", D_TO - timedelta(days=i), new_followers=3, unfollows=1, engagements=10)
    _seed(live, seed)
    body = client.get(api("/facebook/pages/fbpg_b9b/summary?days=30")).json()
    m = body["metrics"]
    assert m["newFollowers"]["status"] == "partial" and m["newFollowers"]["value"] == 87
    assert m["netFollowers"]["status"] == "unavailable" and body["followersDelta"] is None  # never a partial delta (M-5)
    assert m["followers"] == {**m["followers"], "value": None, "status": "unavailable"}  # never 0
    assert m["engagements"]["missing"][0]["reason"] == "not_synced"
    assert [d for d in body["daily"] if d["engagements"] is None] == [{"date": (D_TO - timedelta(days=4)).isoformat(), "followers": None,
                                                                       "reach": None, "engagements": None}]

