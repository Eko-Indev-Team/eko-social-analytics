"""ADS-DATA-1 verification (Batch 14): tenant isolation, inclusive date ranges and currency, all through a mocked
Meta provider (FakeMeta of test_ads_hierarchy; synthetic ids only, GET calls only, no credentials)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import AdsDataSyncState, AdsEntity, AdsInsightDaily
from app.services.ads import hierarchy

from .conftest import DEV_WORKSPACE, api
from .test_ads_hierarchy import ACCOUNT, FakeMeta, _seeded, _settings, _sync, ws  # noqa: F401 — fixture
from .test_isolation import OTHER, other_workspace  # noqa: F401 — shared second-tenant fixture


class _Spend(dict):
    """Every day's per-ad spend is ``value`` (FakeMeta reads ``spend.get(day, default)``)."""

    def __init__(self, value: str):
        super().__init__()
        self.value = value

    def get(self, key, default=None):  # noqa: ARG002 — same signature as dict.get
        return self.value

    def __bool__(self):  # FakeMeta keeps ``spend or {}``: an empty dict would be dropped
        return True


class _UsdMeta(FakeMeta):
    def get(self, path, params=None):
        if path == f"act_{ACCOUNT}":
            self.calls.append((path, dict(params or {})))
            return {"id": f"act_{ACCOUNT}", "currency": "USD"}
        return super().get(path, params)


def _views(client, day: date) -> dict:
    since = day - timedelta(days=6)
    campaigns = client.get(api(f"/ads/data?since={since}&until={day}")).json()
    first = campaigns["items"][0]["id"]
    return {
        "campaigns": campaigns,
        "totals": client.get(api(f"/ads/data/totals?since={since}&until={day}")).json(),
        "detail": client.get(api(f"/ads/data/campaign/{first}?since={since}&until={day}")).json(),
        "report": client.get(api("/reports/live?days=7")).json()["ads"],
    }


def _strip_times(v):
    """Leave out wall-clock fields (generated/synced/attempted times) so two reads can be compared."""
    if isinstance(v, dict):
        return {k: _strip_times(x) for k, x in v.items() if not k.endswith(("At", "_at")) and k not in ("generatedAt",)}
    if isinstance(v, list):
        return [_strip_times(x) for x in v]
    return v


def test_same_meta_account_in_another_workspace_is_stored_and_read_apart(ws, client, connection, other_workspace):
    _seeded(ws)  # ours: 12 ads at 10.25 a day
    day = date.today()
    before = _views(client, day)

    # The other tenant connects the very same Meta ad account, with different spend.
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, OTHER)
        out = hierarchy.run(s, _settings(), FakeMeta(campaigns=1, adsets_per=1, ads_per=1, spend=_Spend("99.00")), OTHER, today=day)
        s.flush()
        assert [v["state"] for v in out.values()] == ["complete"]
        theirs = hierarchy.period_totals(s, day, day)
        assert [g["metrics"]["spend"] for g in theirs["groups"]] == [99.0]  # they see only their own figures
        assert s.scalar(select(AdsInsightDaily.spend).where(AdsInsightDaily.level == "account", AdsInsightDaily.day == day)) == 99

    # Every one of our reads is unchanged: their rows never reach our lists, totals, drill-down or live report.
    after = _views(client, day)
    assert _strip_times(after) == _strip_times(before)
    assert after["totals"]["groups"][0]["metrics"]["spend"] == pytest.approx(7 * 12 * 10.25)  # 7 days, 12 ads
    # Each tenant holds its own copy of the account's rows.
    ours = ws.scalars(select(AdsEntity.workspace_id).where(AdsEntity.level == "campaign")).all()
    assert len(ours) == 3 and set(ours) == {DEV_WORKSPACE}  # our 3 campaigns; their 1 is not in our workspace


def test_a_date_range_includes_both_end_days_and_equals_its_single_days(ws, client):
    _seeded(ws)
    until = date.today()
    since = until - timedelta(days=2)

    def totals(a: date, b: date) -> dict:
        return client.get(api(f"/ads/data/totals?since={a}&until={b}")).json()["groups"][0]["metrics"]

    days = [totals(since + timedelta(days=i), since + timedelta(days=i)) for i in range(3)]
    whole = totals(since, until)
    for k in ("impressions", "clicks", "linkClicks", "leads"):
        assert whole[k] == sum(d[k] for d in days)
    assert whole["spend"] == pytest.approx(sum(d["spend"] for d in days))
    assert whole["daysWithData"] == 3 and whole["impressions"] == 3 * 12 * 100  # both end days counted
    # The stored rows agree: exactly the three account days, nothing outside the range.
    stored = ws.scalars(select(AdsInsightDaily.day).where(AdsInsightDaily.level == "account",
                                                          AdsInsightDaily.day.between(since, until))).all()
    assert sorted(stored) == [since, since + timedelta(days=1), until]


def test_currency_comes_from_the_ad_account_and_amounts_stay_exact(ws, client):
    day = date.today()
    meta = _UsdMeta(campaigns=1, adsets_per=1, ads_per=1, spend=_Spend("0.10"))
    _sync(ws, meta, today=day)
    ws.flush()
    assert ws.scalar(select(AdsDataSyncState.currency)) == "USD"
    since = day - timedelta(days=2)
    body = client.get(api(f"/ads/data/totals?since={since}&until={day}")).json()
    assert [g["currency"] for g in body["groups"]] == ["USD"]  # never relabelled as the workspace's INR
    assert body["groups"][0]["metrics"]["spend"] == 0.3  # 3 x 0.10 summed exactly (Decimal), not 0.30000000000000004
    report = client.get(api("/reports/live?days=7")).json()["ads"]
    assert [g["currency"] for g in report["groups"]] == ["USD"]
