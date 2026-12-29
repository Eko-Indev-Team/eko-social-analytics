"""Outstanding balance with GST (Ads dashboard card): GET /ads/studio/account-balance.

Meta's ``balance`` and ``amount_spent`` are taken as minor units (paise; assumed, Meta's docs state no unit). GST is
``ADS_GST_PERCENT`` (default 18) on the balance, INR accounts only. Unavailable is never 0; a demonstration workspace
gets sample figures and never calls Meta. Meta is always the simulated Graph API; every value is synthetic.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.ads import balance

from .conftest import api
from .test_ads_studio_api import LIVE, studio  # noqa: F401 — imported fixture
from .test_ads_studio_rules import TOKEN, FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

AMOUNTS = ("outstandingBalance", "gstPercent", "gstAmount", "outstandingWithGst", "amountSpent")


# ------------------------------------------------------------------------------------------------ conversion and maths
@pytest.mark.parametrize("raw, rupees", [("1245050", Decimal("12450.50")), ("0", Decimal("0.00")), ("99", Decimal("0.99")),
                                         (1500, Decimal("15.00")), ("-2500", Decimal("-25.00")), (" 100 ", Decimal("1.00"))])
def test_minor_units_become_rupees(raw, rupees):
    assert balance.minor_to_major(raw) == rupees


@pytest.mark.parametrize("raw", [None, "", "  ", "abc", "NaN", "Infinity", True])
def test_a_missing_or_bad_amount_is_none_never_zero(raw):
    assert balance.minor_to_major(raw) is None


def test_gst_is_rounded_half_up_to_the_paisa():
    assert balance.gst_on(Decimal("12450.50"), Decimal("18")) == Decimal("2241.09")  # 2241.09
    assert balance.gst_on(Decimal("0.25"), Decimal("18")) == Decimal("0.05")  # 0.045 → 0.05
    assert balance.gst_on(Decimal("100.00"), Decimal("0")) == Decimal("0.00")


def test_inr_summary_adds_gst_to_the_balance():
    out = balance.summarize({"balance": "1245050", "amount_spent": "8632050", "currency": "inr", "is_prepay_account": False},
                            gst_percent=18, source="meta", ad_account_id="act_42")
    assert out["available"] is True and out["reason"] is None and out["sample"] is False and out["source"] == "meta"
    assert out["outstandingBalance"] == 12450.50 and out["amountSpent"] == 86320.50 and out["currency"] == "INR"
    assert out["gstPercent"] == 18 and out["gstAmount"] == 2241.09 and out["outstandingWithGst"] == 14691.59
    assert out["isPrepay"] is False and out["adAccountId"] == "act_42"
    assert "estimate" in out["note"] and "Meta invoice" in out["note"]


def test_non_inr_accounts_get_no_gst_figures():
    out = balance.summarize({"balance": "5000", "amount_spent": "12000", "currency": "USD"}, gst_percent=18, source="meta")
    assert out["available"] is True and out["outstandingBalance"] == 50.0 and out["amountSpent"] == 120.0 and out["currency"] == "USD"
    assert out["gstPercent"] is None and out["gstAmount"] is None and out["outstandingWithGst"] is None
    assert "INR" in out["note"]


def test_a_missing_balance_is_unavailable_not_zero():
    out = balance.summarize({"amount_spent": "12000", "currency": "INR"}, gst_percent=18, source="meta")
    assert out["available"] is False and out["reason"] == "balance_missing"
    assert out["outstandingBalance"] is None and out["gstAmount"] is None and out["outstandingWithGst"] is None
    assert out["amountSpent"] == 120.0  # what Meta did send is still shown


def test_a_non_bool_prepay_flag_is_unknown():
    out = balance.summarize({"balance": "0", "currency": "INR", "is_prepay_account": "yes"}, gst_percent=18, source="meta")
    assert out["isPrepay"] is None and out["outstandingBalance"] == 0.0 and out["outstandingWithGst"] == 0.0


# ------------------------------------------------------------------------------------------------ API
def _get(client) -> dict:
    r = client.get(api("/ads/studio/account-balance"))
    assert r.status_code == 200, r.text
    return r.json()


def test_demo_workspace_gets_sample_figures_and_never_calls_meta(studio):
    meta = FakeMeta()
    body = _get(studio("usr-mansi", meta=meta, **LIVE))  # the seeded dev workspace is a demonstration workspace
    assert body["sample"] is True and body["source"] == "sample" and body["available"] is True
    assert body["outstandingBalance"] == 12450.0 and body["gstAmount"] == 2241.0 and body["outstandingWithGst"] == 14691.0
    assert body["amountSpent"] == 86320.5 and body["currency"] == "INR" and body["adAccountId"] is None
    assert "Sample" in body["note"]
    assert meta.requests == []


def test_live_account_balance_is_read_from_meta_with_gst(studio, live_dev_workspace):
    meta = FakeMeta(account={"balance": "1245050", "amount_spent": "8632050", "is_prepay_account": False})
    body = _get(studio("usr-mansi", meta=meta, **LIVE))
    assert body["available"] is True and body["sample"] is False and body["source"] == "meta"
    assert body["outstandingBalance"] == 12450.50 and body["gstPercent"] == 18
    assert body["gstAmount"] == 2241.09 and body["outstandingWithGst"] == 14691.59
    assert body["amountSpent"] == 86320.50 and body["currency"] == "INR" and body["isPrepay"] is False
    assert body["adAccountId"] == "act_42" and body["asOf"]
    # one read-only GET of the ad account, asking for the billing fields; nothing is written
    assert [(m, p) for m, p, _b, _r in meta.requests] == [("GET", "act_42")]
    fields = meta.requests[0][3].url.params["fields"].split(",")
    assert {"balance", "amount_spent", "currency", "is_prepay_account"} <= set(fields)


def test_gst_percent_is_a_setting(studio, live_dev_workspace):
    meta = FakeMeta(account={"balance": "100000"})
    body = _get(studio("usr-mansi", meta=meta, ads_gst_percent=5, **LIVE))
    assert body["gstPercent"] == 5 and body["gstAmount"] == 50.0 and body["outstandingWithGst"] == 1050.0


def test_live_non_inr_account_has_no_gst(studio, live_dev_workspace):
    body = _get(studio("usr-mansi", meta=FakeMeta(account={"balance": "5000", "currency": "USD"}), **LIVE))
    assert body["available"] is True and body["currency"] == "USD" and body["outstandingBalance"] == 50.0
    assert body["gstPercent"] is None and body["gstAmount"] is None and body["outstandingWithGst"] is None


def test_meta_unreadable_is_an_unavailable_state_never_zero(studio, live_dev_workspace):
    body = _get(studio("usr-mansi", meta=FakeMeta(fail_on="act_42"), **LIVE))
    assert body["available"] is False and body["reason"] == "meta_unavailable" and body["sample"] is False
    assert all(body[k] is None for k in AMOUNTS)
    assert "access_token" not in body["message"] and TOKEN not in str(body)


def test_no_credential_is_an_unavailable_state(studio, live_dev_workspace):
    meta = FakeMeta()
    body = _get(studio("usr-mansi", meta=meta))
    assert body["available"] is False and body["reason"] == "not_connected"
    assert all(body[k] is None for k in AMOUNTS)
    assert meta.requests == []


def test_eligibility_reads_leave_out_the_billing_fields():
    """The eligibility check keeps its own field list, so a billing field the token may not see never blocks spending."""
    from app.services.ads.studio.meta import MetaConfig, MetaStudioClient

    meta = FakeMeta()
    with MetaStudioClient(MetaConfig(token="t", api_version="v26.0", account_id="act_42", page_id="p"), transport=meta.transport,
                          read_only=True) as client:
        client.account_health()
    assert "balance" not in meta.requests[0][3].url.params["fields"]
