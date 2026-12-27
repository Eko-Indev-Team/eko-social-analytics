"""Batch 17 M1 (P1-8): campaign budget optimisation (CBO). Meta is simulated (``FakeMeta``); nothing here reaches real
Meta or spends money.

Documented Meta contract used (Marketing API campaign reference, Advantage campaign budget guide):
- the budget is set on the campaign or on the ad set, "not both";
- with a campaign budget the bid strategy is set on the campaign and all ad sets share it;
- a bid cap or cost cap is given per ad set in ``bid_amount``.
Not established without live Meta (left unchanged): whether ``is_adset_budget_sharing_enabled`` is required on campaigns
without a campaign budget (Meta's examples send 0, which NADIA keeps sending), and MIN_ROAS (deferred by the owner).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.schemas.ads_studio import TargetingIn

from .test_ads_safety import posts, published, running  # noqa: F401
from .test_ads_studio_api import LIVE, api, reference, set_limit, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_delivery import _build
from .test_ads_studio_rules import FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

STRATEGIES = [
    ("LOWEST_COST_WITHOUT_CAP", None, None),
    ("LOWEST_COST_WITH_BID_CAP", 12.5, 1250),
    ("COST_CAP", 80, 8000),
]


@pytest.mark.parametrize("strategy,amount,minor", STRATEGIES)
def test_cbo_daily_payload_per_bid_strategy(strategy, amount, minor):
    p = _build(budget_level="campaign", bid_strategy=strategy, bid_amount=amount)
    campaign, ad_set = p["campaign"], p["ad_set"]
    assert campaign["daily_budget"] == 50_000 and campaign["bid_strategy"] == strategy
    assert "lifetime_budget" not in campaign and "is_adset_budget_sharing_enabled" not in campaign
    assert not {"daily_budget", "lifetime_budget", "bid_strategy"} & set(ad_set)  # budget on one level, never both
    if minor is None:
        assert "bid_amount" not in ad_set
    else:
        assert ad_set["bid_amount"] == minor  # the cap stays on the ad set
    assert p["review"]["budget_level"] == "campaign" and p["review"]["bid_strategy"] == strategy


@pytest.mark.parametrize("strategy,amount,minor", STRATEGIES)
def test_cbo_lifetime_payload_per_bid_strategy(strategy, amount, minor):
    end = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
    p = _build(budget_level="campaign", budget_type="lifetime", lifetime_budget=1000.0, daily_budget=250.0, end_time=end,
               bid_strategy=strategy, bid_amount=amount)
    campaign, ad_set = p["campaign"], p["ad_set"]
    assert campaign["lifetime_budget"] == 100_000 and "daily_budget" not in campaign and campaign["bid_strategy"] == strategy
    assert not {"daily_budget", "lifetime_budget", "bid_strategy"} & set(ad_set)
    assert ad_set["end_time"] == end  # Meta: stop time is set on the ad set (campaign stop_time is read-only)
    assert ad_set.get("bid_amount") == minor
    assert p["review"]["max_total_spend"] == 1000.0 and p["review"]["daily_equivalent"] == 250.0


def test_ad_set_budget_stays_the_default():
    p = _build()
    assert p["campaign"]["is_adset_budget_sharing_enabled"] is False
    assert not {"daily_budget", "lifetime_budget", "bid_strategy"} & set(p["campaign"])
    assert p["ad_set"]["daily_budget"] == 50_000 and p["ad_set"]["bid_strategy"] == "LOWEST_COST_WITHOUT_CAP"
    assert p["review"]["budget_level"] == "ad_set"


@pytest.mark.parametrize("fields,message", [
    ({"budgetLevel": "account"}, "budgetLevel"),
    ({"budgetLevel": "campaign", "bidStrategy": "LOWEST_COST_WITH_MIN_ROAS"}, "bidStrategy"),  # MIN_ROAS deferred
    ({"budgetLevel": "campaign", "bidStrategy": "COST_CAP"}, "needs a bid amount"),
    ({"budgetLevel": "campaign", "budgetType": "lifetime", "lifetimeBudget": 100}, "needs an end time"),
])
def test_invalid_cbo_settings_are_refused(fields, message):
    with pytest.raises(ValidationError, match=message):
        TargetingIn.model_validate(fields)


def test_publish_sends_the_budget_on_the_campaign_only(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    published(admin, targeting={"budgetLevel": "campaign", "dailyBudget": 400, "bidStrategy": "COST_CAP", "bidAmount": 90})
    bodies = {path: body for _m, path, body in posts(meta)}
    assert bodies["act_42/campaigns"]["daily_budget"] == 40_000 and bodies["act_42/campaigns"]["bid_strategy"] == "COST_CAP"
    assert "is_adset_budget_sharing_enabled" not in bodies["act_42/campaigns"]
    adset = bodies["act_42/adsets"]
    assert adset["bid_amount"] == 9000 and not {"daily_budget", "lifetime_budget", "bid_strategy"} & set(adset)
    assert adset["status"] == "PAUSED" and bodies["act_42/campaigns"]["status"] == "PAUSED"


def test_cbo_lifetime_daily_equivalent_is_guarded_and_total_shown(studio, reference, live_dev_workspace):
    admin = studio("usr-rahul", meta=FakeMeta(), **LIVE)
    end = (datetime.now(timezone.utc) + timedelta(days=4, hours=1)).isoformat()
    d = published(admin, targeting={"budgetLevel": "campaign", "budgetType": "lifetime", "lifetimeBudget": 2000, "endTime": end})
    review = d["payload"]["review"]
    assert review["budget_level"] == "campaign" and review["max_total_spend"] == 2000 and review["daily_equivalent"] == 400
    set_limit(admin, 300)  # 2000 over 5 days = 400 a day: above the limit (AC-P1-8b)
    e = admin.get(api(f"/ads/studio/drafts/{d['id']}/eligibility"), params={"action": "activate"}).json()
    assert "spending_policy" in [c["key"] for c in e["checks"] if c["status"] == "blocked"]
    set_limit(admin, 500)
    e = admin.get(api(f"/ads/studio/drafts/{d['id']}/eligibility"), params={"action": "activate"}).json()
    assert {c["key"]: c["status"] for c in e["checks"]}["spending_policy"] == "ok"


def test_cbo_budget_changes_go_to_the_campaign(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = running(admin, meta, targeting={"budgetLevel": "campaign", "dailyBudget": 400})
    meta.requests.clear()
    down = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 250})
    assert down.status_code == 200, down.text
    assert posts(meta) == [("POST", "id_campaigns", {"daily_budget": 25000})]  # never an ad-set budget under CBO
    meta.requests.clear()
    unconfirmed = admin.patch(api(f"/ads/studio/drafts/{d['id']}/business-campaign"), json={"dailyBudget": 300})
    assert unconfirmed.status_code == 422 and not posts(meta)  # AC-P1-6b confirmation applies unchanged
