"""The Meta ad account's outstanding bill, with NADIA's GST estimate (Ads dashboard "Outstanding balance" card).

One read-only ``GET /act_{id}`` (the eligibility read, :meth:`MetaStudioClient.account_health` with ``billing=True``):
``balance`` (Meta: "Bill amount due for this Ad Account"), ``amount_spent``, ``currency`` and ``is_prepay_account``.

* Units: ``balance`` and ``amount_spent`` are taken to be in the currency's minor unit (paise for INR), like
  ``spend_cap`` in the same reference table. **Assumed; units not stated in Meta's docs.**
* GST: Meta's reference does not say whether amounts include tax. NADIA adds ``ADS_GST_PERCENT`` (default 18, an
  unverified assumption for Indian GST on Meta ads) to the balance and labels the GST and the total as an estimate to
  check against the Meta invoice. Only INR accounts get GST figures.
* Unavailable is never zero: no credential, no ad account, or a failed read → ``available: false`` with a reason and
  every amount ``null``.
* A demonstration workspace never calls Meta: it gets sample figures marked ``sample: true``.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.common import utcnow

GST_NOTE = "GST is NADIA's estimate ({percent}% of the amount due). Check it against your Meta invoice."
NO_GST_NOTE = "GST is estimated only for ad accounts billed in rupees (INR)."
SAMPLE_NOTE = "Sample figures for the demonstration workspace, not a real Meta bill."
CENT = Decimal("0.01")

# Sample figures for a demonstration workspace (synthetic; never shown in a live workspace).
SAMPLE_ACCOUNT = {"balance": "1245000", "amount_spent": "8632050", "currency": "INR", "is_prepay_account": False}


def minor_to_major(value: Any) -> Decimal | None:
    """A Meta amount string in minor units (paise) → rupees, 2 decimals. Missing or not a number → ``None``.
    Minor units are assumed; units not stated in Meta's docs (``balance``, ``amount_spent``)."""
    if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
        return None
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite():
        return None
    return (amount / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def gst_on(amount: Decimal, percent: Decimal) -> Decimal:
    """GST on ``amount`` at ``percent``, rounded half-up to the paisa."""
    return (amount * percent / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def _unavailable(reason: str, message: str, gst_percent: float) -> dict:
    return {"available": False, "reason": reason, "message": message, "sample": False, "source": None,
            "outstandingBalance": None, "gstPercent": None, "gstAmount": None, "outstandingWithGst": None, "amountSpent": None,
            "currency": None, "isPrepay": None, "adAccountId": None, "asOf": utcnow().isoformat(timespec="seconds"),
            "note": GST_NOTE.format(percent=f"{gst_percent:g}")}


def summarize(raw: dict, *, gst_percent: float, source: str, ad_account_id: str | None = None) -> dict:
    """Meta's account fields → the card's figures (rupees). GST only for INR and only when the balance is known."""
    currency = str(raw.get("currency") or "").upper() or None
    balance = minor_to_major(raw.get("balance"))
    spent = minor_to_major(raw.get("amount_spent"))
    prepay = raw.get("is_prepay_account")
    percent = Decimal(str(gst_percent))
    inr = currency == "INR"
    gst = gst_on(balance, percent) if inr and balance is not None else None
    out = {"available": balance is not None, "reason": None if balance is not None else "balance_missing",
           "message": None if balance is not None else "Meta did not return the ad account's amount due.",
           "sample": source == "sample", "source": source,
           "outstandingBalance": float(balance) if balance is not None else None,
           "gstPercent": float(percent) if inr else None,
           "gstAmount": float(gst) if gst is not None else None,
           "outstandingWithGst": float(balance + gst) if gst is not None and balance is not None else None,
           "amountSpent": float(spent) if spent is not None else None,
           "currency": currency, "isPrepay": prepay if isinstance(prepay, bool) else None,
           "adAccountId": ad_account_id, "asOf": utcnow().isoformat(timespec="seconds"),
           "note": (SAMPLE_NOTE + " " + GST_NOTE.format(percent=f"{gst_percent:g}")) if source == "sample"
           else (GST_NOTE.format(percent=f"{gst_percent:g}") if inr else NO_GST_NOTE)}
    return out


def account_balance(db: Session, settings: Settings, *, workspace_id: str, transport=None) -> dict:
    """The workspace's selected ad account: amount due, GST estimate and total. Read-only; never raises for Meta."""
    from app.services.demo_policy import is_demo_workspace

    from . import controls

    percent = float(settings.ads_gst_percent)
    if is_demo_workspace(db, workspace_id):
        return summarize(SAMPLE_ACCOUNT, gst_percent=percent, source="sample")
    snapshot = controls.credential_snapshot(db, settings, None, workspace_id=workspace_id)
    if snapshot.get("kind") is None:
        return _unavailable("not_connected", "No Meta advertising credential is connected for this workspace. Connect the Facebook "
                            "business (Settings → Facebook) with an ad account.", percent)
    if not snapshot.get("ad_account_id"):
        return _unavailable("no_ad_account", "No ad account is selected for this workspace.", percent)
    try:
        with controls.read_client(db, settings, snapshot, transport=transport) as client:
            raw = client.account_health(billing=True)
    except Exception as exc:  # noqa: BLE001 — unreadable ⇒ unavailable, never 0
        detail = getattr(exc, "safe_message", None) or getattr(exc, "message", None) or exc.__class__.__name__
        return _unavailable("meta_unavailable", f"Meta could not be read just now: {detail}", percent)
    return summarize(raw or {}, gst_percent=percent, source="meta", ad_account_id=f"act_{snapshot['ad_account_id']}")
