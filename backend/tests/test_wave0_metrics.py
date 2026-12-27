"""Wave 0 metric safety (M-27, M-17, M-19): pure tests, mocked Meta only (synthetic ids, never real Meta)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services.ads.lead_actions import lead_count
from app.services.ads.meta import all_ads
from app.services.ads.studio import optimizer, service
from app.services.ads.studio.meta import MetaPublishError, parse_insights

ROW = {"date_start": "2026-12-18", "date_stop": "2026-12-18", "reach": "10", "impressions": "20", "spend": "150",
       "actions": [{"action_type": "lead", "value": "3"}, {"action_type": "onsite_conversion.lead_grouped", "value": "3"}]}


# ------------------------------------------------------------------------------------------------ M-17
@pytest.mark.parametrize("actions,expected", [
    ([{"action_type": "lead", "value": "3"}, {"action_type": "onsite_conversion.lead_grouped", "value": "3"}], 3),
    ([{"action_type": "lead", "value": "2"}, {"action_type": "onsite_conversion.lead_grouped", "value": "5"}], 5),
    ([{"action_type": "onsite_conversion.lead_grouped", "value": "4"}], 4),
    ([{"action_type": "link_click", "value": "9"}], 0),
    (None, 0),
])
def test_studio_and_sync_count_the_same_leads(actions, expected):
    """Both lead types present → the larger one, never the sum; the Studio and the sync agree on the same Meta row."""
    studio = parse_insights({"spend": "10", "actions": actions})["leads"]
    sync = all_ads.extract_actions(actions).get("leads", 0)
    assert studio == sync == lead_count(actions) == expected


def test_extract_actions_accepts_a_generator():
    gen = (a for a in [{"action_type": "lead", "value": "2"}, {"action_type": "link_click", "value": "7"}])
    assert all_ads.extract_actions(gen) == {"leads": 2, "link_clicks": 7}


# ------------------------------------------------------------------------------------------------ M-19
def test_no_row_is_unavailable_never_zero():
    assert parse_insights(None) is None and parse_insights({}) is None
    assert parse_insights({"spend": "0", "actions": []})["spend"] == 0.0  # a real row of 0 stays 0


# ------------------------------------------------------------------------------------------------ M-27
def test_a_lifetime_total_can_never_pass_or_fail_the_daily_check():
    lifetime = {"spend": 100000, "cpa": None}
    guard = {"max_daily_spend": 500, "target_cpa": None}
    assert [a for a, _ in optimizer.evaluate(lifetime, guard, today_spend=100)] == ["hold"]
    assert [a for a, _ in optimizer.evaluate({"spend": 1, "cpa": None}, guard, today_spend=600)] == ["pause"]


def test_unknown_today_is_unavailable_never_under_budget():
    acts = optimizer.evaluate({"spend": 0, "cpa": 50}, {"max_daily_spend": 500, "target_cpa": 150}, today_spend=None)
    names = [a for a, _ in acts]
    assert names == ["budget_unavailable"]  # no "hold", and no "increase_budget" while today is unknown
    assert optimizer.explain(acts)[0]["tone"] == "warn"


class FakeClient:
    def __init__(self, tz="Asia/Kolkata", today=None, tz_error=None):
        self.tz, self.today, self.tz_error, self.presets = tz, today, tz_error, []

    def account_timezone(self):
        if self.tz_error:
            raise self.tz_error
        return self.tz

    def campaign_insights(self, campaign_id, *, date_preset="maximum"):
        self.presets.append(date_preset)
        return self.today


def _at(monkeypatch, iso):
    monkeypatch.setattr(service, "_utcnow", lambda: datetime.fromisoformat(iso).replace(tzinfo=timezone.utc))


def test_timezone_boundary(monkeypatch):
    """20:00 UTC on 18 Dec is already 19 Dec in Kolkata: a row for 18 Dec is not today's and gives unavailable."""
    _at(monkeypatch, "2026-12-18T20:00:00")
    stale = service._today_spend(FakeClient(today={**ROW}), "1")
    assert stale["status"] == "unavailable" and stale["date"] == "2026-12-19" and stale["spend"] is None
    fresh = service._today_spend(FakeClient(today={**ROW, "date_start": "2026-12-19", "date_stop": "2026-12-19"}), "1")
    assert fresh["status"] == "ok" and fresh["spend"] == 150.0 and fresh["timezone"] == "Asia/Kolkata"
    # The same instant in a US account is still 18 Dec there.
    us = service._today_spend(FakeClient(tz="America/Los_Angeles", today={**ROW}), "1")
    assert us["status"] == "ok" and us["date"] == "2026-12-18"


@pytest.mark.parametrize("client,reason", [
    (FakeClient(today=None), "no row for today"),
    (FakeClient(tz=None, today=ROW), "timezone could not be read"),
    (FakeClient(tz="Not/AZone", today=ROW), "not recognised"),
    (FakeClient(tz_error=MetaPublishError("boom"), today=ROW), "timezone could not be read"),
    (FakeClient(today={**ROW, "spend": None}), "no spend value"),
])
def test_missing_today_gives_unavailable(monkeypatch, client, reason):
    _at(monkeypatch, "2026-12-18T06:00:00")
    out = service._today_spend(client, "1")
    assert out["status"] == "unavailable" and out["spend"] is None and reason in out["reason"]


def test_expired_token_is_not_hidden_as_unavailable(monkeypatch):
    _at(monkeypatch, "2026-12-18T06:00:00")
    with pytest.raises(MetaPublishError):
        service._today_spend(FakeClient(tz_error=MetaPublishError("x", token_expired=True)), "1")
