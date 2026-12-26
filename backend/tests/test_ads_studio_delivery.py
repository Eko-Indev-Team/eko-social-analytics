"""Batch 6 (Ad Studio): schedule (P1-7), lifetime budget and bid strategies (P1-8), placements (P1-9) and the
currency check (P2-11). Meta is simulated (``FakeMeta``); nothing here reaches real Meta or spends money."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.schemas.ads_studio import TargetingIn
from app.services.ads.studio import payload, publish, rules, targeting as tg
from app.services.ads.studio.service import delivery_settings

from .test_ads_safety import posts, published, ready  # noqa: F401
from .test_ads_studio_api import LIVE, api, make_draft, reference, set_limit, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import DATASETS, TARGETING, FakeMeta, _client

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

LATER = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2)


def _build(platform="both", **settings) -> dict:
    t = tg.resolve(DATASETS, districts=["Testpur"], village_codes=[], **TARGETING)
    t.update(settings)
    return payload.build(brief={**rules.DEFAULT_BRIEF, "objective": "traffic"}, copy=rules.caption_to_copy(2), targeting=t,
                         destination={"url": "https://kiosk.eko.in/signup", "number": None}, page_id="123", pixel_id=None,
                         has_image=True, platform=platform)


# ------------------------------------------------------------------------------------------------ P1-9 placements
def test_advantage_placements_send_no_positions():
    targeting = _build()["ad_set"]["targeting"]
    assert not {k for k in targeting if k.endswith("_positions")}


def test_manual_placements_send_the_chosen_positions():
    targeting = _build(placements="manual", facebook_positions=["feed", "story"], instagram_positions=["reels"])["ad_set"]["targeting"]
    assert targeting["facebook_positions"] == ["feed", "story"] and targeting["instagram_positions"] == ["reels"]
    assert targeting["publisher_platforms"] == ["facebook", "instagram"]


def test_instagram_only_removes_facebook_positions():
    manual = dict(placements="manual", facebook_positions=["feed"], instagram_positions=["stream", "story"])
    targeting = _build(platform="instagram", **manual)["ad_set"]["targeting"]
    assert "facebook_positions" not in targeting and targeting["instagram_positions"] == ["stream", "story"]
    both = _build(**manual)
    publish.instagram_only(both, "ig_1", "123")  # the Instagram-only publish path drops them as well
    assert "facebook_positions" not in both["ad_set"]["targeting"]


@pytest.mark.parametrize("fields,message", [
    ({"placements": "manual"}, "at least one position"),
    ({"placements": "advantage", "facebookPositions": ["feed"]}, "only with manual"),
    ({"placements": "manual", "facebookPositions": ["not_a_position"]}, "facebookPositions"),
])
def test_invalid_placements_are_refused(fields, message):
    with pytest.raises(ValidationError, match=message):
        TargetingIn.model_validate(fields)


# ------------------------------------------------------------------------------------------------ P1-7 schedule
def test_the_schedule_is_sent_in_the_ad_account_timezone(provider_write_scope):
    p = _build(start_time="2027-01-05T03:30:00+00:00", end_time="2027-01-10T18:29:00+00:00")
    assert p["ad_set"]["start_time"] == "2027-01-05T03:30:00+00:00" and p["review"]["end_time"] == "2027-01-10T18:29:00+00:00"
    meta = FakeMeta()  # timezone_name Asia/Kolkata
    with _client(meta) as client:
        out = publish.publish(client, p, image=None, image_content_type=None, unresolved=[])
    assert out.error is None
    sent = next(b for m, path, b, _r in meta.requests if m == "POST" and path == "act_42/adsets")
    assert sent["start_time"] == "2027-01-05T09:00:00+05:30" and sent["end_time"] == "2027-01-10T23:59:00+05:30"


def test_an_unreadable_account_timezone_keeps_the_same_instant(provider_write_scope):
    meta = FakeMeta(account={"timezone_name": None})
    p = _build(start_time="2027-01-05T03:30:00+00:00")
    with _client(meta) as client:
        assert publish.publish(client, p, image=None, image_content_type=None, unresolved=[]).error is None
    sent = next(b for m, path, b, _r in meta.requests if m == "POST" and path == "act_42/adsets")
    assert sent["start_time"] == "2027-01-05T03:30:00+00:00"


def test_no_schedule_reads_no_timezone(provider_write_scope):
    meta = FakeMeta()
    with _client(meta) as client:
        publish.publish(client, _build(), image=None, image_content_type=None, unresolved=[])
    assert not [r for r in meta.requests if r[0] == "GET" and r[1] == "act_42"]


@pytest.mark.parametrize("fields,message", [
    ({"startTime": "2027-01-10T00:00:00+05:30", "endTime": "2027-01-05T00:00:00+05:30"}, "end time must be after"),
    ({"endTime": "2020-01-01T00:00:00+00:00"}, "end time must be after"),
    ({"startTime": "2027-01-05T09:00:00"}, "timezone offset"),
    ({"budgetType": "lifetime", "lifetimeBudget": 5000}, "needs an end time"),
    ({"budgetType": "lifetime", "endTime": LATER.isoformat()}, "Enter the lifetime budget"),
    ({"lifetimeBudget": 5000}, "budget type is daily"),
])
def test_invalid_schedules_and_budgets_are_refused(fields, message):
    with pytest.raises(ValidationError, match=message):
        TargetingIn.model_validate(fields)


# ------------------------------------------------------------------------------------------------ P1-8 budget and bids
@pytest.mark.parametrize("strategy,amount,expected", [
    ("LOWEST_COST_WITHOUT_CAP", None, {"bid_strategy": "LOWEST_COST_WITHOUT_CAP"}),
    ("LOWEST_COST_WITH_BID_CAP", 12.5, {"bid_strategy": "LOWEST_COST_WITH_BID_CAP", "bid_amount": 1250}),
    ("COST_CAP", 80, {"bid_strategy": "COST_CAP", "bid_amount": 8000}),
])
def test_payload_per_bid_strategy(strategy, amount, expected):
    ad_set = _build(bid_strategy=strategy, bid_amount=amount)["ad_set"]
    assert {k: ad_set[k] for k in expected} == expected
    if amount is None:
        assert "bid_amount" not in ad_set


@pytest.mark.parametrize("fields,message", [
    ({"bidStrategy": "COST_CAP"}, "needs a bid amount"),
    ({"bidAmount": 10}, "only with a bid cap"),
    ({"bidStrategy": "LOWEST_COST_WITH_MIN_ROAS", "bidAmount": 2}, "bidStrategy"),
])
def test_invalid_bids_are_refused(fields, message):
    with pytest.raises(ValidationError, match=message):
        TargetingIn.model_validate(fields)


def test_a_lifetime_budget_is_sent_as_lifetime_and_guarded_as_a_daily_rate():
    start = datetime(2027, 1, 5, 9, tzinfo=timezone.utc)
    out = delivery_settings({"budget_type": "lifetime", "lifetime_budget": 1000, "start_time": start,
                             "end_time": start + timedelta(days=3, hours=1), "bid_strategy": None})
    assert out["run_days"] == 4 and out["daily_equivalent"] == 250  # rounded up to the paisa, never down
    p = _build(budget_type="lifetime", lifetime_budget=1000.0, daily_budget=250.0, end_time=(start + timedelta(days=4)).isoformat())
    assert p["ad_set"]["lifetime_budget"] == 100_000 and "daily_budget" not in p["ad_set"]
    assert p["review"]["max_total_spend"] == 1000.0 and p["review"]["daily_equivalent"] == 250.0
    assert _build()["review"]["max_total_spend"] is None  # a daily budget with no end is open-ended


def test_lifetime_budget_daily_equivalent_is_checked_against_the_spending_limit(studio, reference, live_dev_workspace):
    admin = studio("usr-rahul", meta=FakeMeta(), **LIVE)
    end = (datetime.now(timezone.utc) + timedelta(days=4, hours=1)).isoformat()
    d = published(admin, targeting={"budgetType": "lifetime", "lifetimeBudget": 2000, "endTime": end})
    review = d["payload"]["review"]
    assert review["budget_type"] == "lifetime" and review["max_total_spend"] == 2000 and review["daily_equivalent"] == 400
    assert d["payload"]["ad_set"]["lifetime_budget"] == 200_000 and "daily_budget" not in d["payload"]["ad_set"]
    set_limit(admin, 300)  # 2000 over 5 days = 400 a day: above the limit
    e = admin.get(api(f"/ads/studio/drafts/{d['id']}/eligibility"), params={"action": "activate"}).json()
    assert "spending_policy" in [c["key"] for c in e["checks"] if c["status"] == "blocked"]
    r = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 200})
    assert r.status_code == 409 and r.json()["error"]["details"]["budgetType"] == "lifetime"  # never turned into a daily budget
    set_limit(admin, 500)
    e = admin.get(api(f"/ads/studio/drafts/{d['id']}/eligibility"), params={"action": "activate"}).json()
    assert {c["key"]: c["status"] for c in e["checks"]}["spending_policy"] == "ok"


# ------------------------------------------------------------------------------------------------ P2-11 currency
def test_minor_units_for_inr_and_refusal_for_other_currencies():
    assert payload.minor_units(499.99) == 49_999 and payload.minor_units(10, "inr") == 1000
    with pytest.raises(ValueError, match="only INR"):
        payload.minor_units(10, "USD")


def test_publishing_to_a_non_inr_ad_account_is_refused_before_any_write(studio, reference, live_dev_workspace):
    meta = FakeMeta(account={"currency": "USD"})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin)
    meta.requests.clear()
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and "currency" in r.json()["error"]["details"]["eligibility"]["blocking"]
    assert not posts(meta)


def test_the_api_stores_and_shows_delivery_settings(studio, reference):
    admin = studio("usr-rahul", meta=FakeMeta())
    d = make_draft(admin, targeting={"placements": "manual", "instagramPositions": ["reels"], "bidStrategy": "COST_CAP", "bidAmount": 90,
                                     "startTime": LATER.isoformat()})
    ad_set = d["payload"]["ad_set"]
    assert ad_set["targeting"]["instagram_positions"] == ["reels"] and "facebook_positions" not in ad_set["targeting"]
    assert ad_set["bid_strategy"] == "COST_CAP" and ad_set["bid_amount"] == 9000 and ad_set["start_time"] == LATER.isoformat()
    bad = admin.post(api("/ads/studio/drafts"), json={**_body(), "targeting": {"budgetType": "lifetime", "lifetimeBudget": 10}})
    assert bad.status_code == 422


def _body():
    from .test_ads_studio_api import draft_body
    return draft_body()
