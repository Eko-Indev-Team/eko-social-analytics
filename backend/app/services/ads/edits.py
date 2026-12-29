"""P1-13: editing a published Ad Studio ad on Meta, one journalled change at a time (P0-2).

Documented Meta contract (Marketing API ad set and ad references) this relies on:
- an ad set is updated with ``POST /{ad_set_id}`` and Meta's own example sends ``targeting``, ``bid_amount`` and
  ``end_time`` (``targeting`` replaces the whole targeting spec, so NADIA sends the full spec it published, changed);
- an ad is updated with ``POST /{ad_id}``; "Only update fields that were used during ad creation can be updated" and
  ``adset_id`` "can not be updated";
- ARCHIVED objects allow only ``name`` and a status change to DELETED; DELETED objects only ``name``.

Not offered, because Meta's documentation does not establish it or it would change spending outside NADIA's guards:
- replacing an ad's creative (not documented for updates: a blocker until verified live);
- moving an ad to another ad set (documented as impossible);
- switching daily ↔ lifetime budget, changing a lifetime budget or the end of a lifetime-budget ad set (changes the
  daily rate the spending guard checks), changing the optimisation goal or billing event;
- anything on an archived or deleted object, an external object, an ad with an open operation, or in a demo workspace.

Every change: demo check, write policy, journal ``pending`` committed before sending, credential re-check under locks,
then ``confirmed`` (local state updated), ``rejected`` (local state untouched, AC-P1-13b) or ``unknown`` (never resent;
the reconciler compares Meta's value with the requested and previous values).
"""

from __future__ import annotations

import copy as _copy
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, UnprocessableError
from app.models import AdsStudioDraft

from . import operations, write_policy
from .studio import payload as payload_builder, special_categories
from .studio.meta import MetaPublishError
from .studio.targeting import GENDER_CODES

CAP_STRATEGIES = ("LOWEST_COST_WITH_BID_CAP", "COST_CAP")
CLOSED_STATUSES = ("ARCHIVED", "DELETED")
NOT_OFFERED = {
    "creative": "Replacing an ad's creative is not offered: Meta's documentation does not establish that an ad's creative can be "
                "updated, so it needs live verification first. Create a new ad instead.",
    "ad_set_move": "Meta does not allow moving an ad to another ad set.",
    "budget_type": "Switching between daily and lifetime budget, or changing a lifetime budget, is not offered.",
    "optimization": "The optimisation goal and billing event are not changed after publishing.",
}


class EditNotAllowed(ConflictError):
    code = "edit_not_allowed"


def _provider_status(draft: AdsStudioDraft, obj: str) -> str | None:
    return (((draft.result or {}).get("provider_state") or {}).get("objects") or {}).get(obj, {}).get("status")


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def edit_options(db: Session, draft: AdsStudioDraft, *, now: datetime | None = None) -> dict[str, Any]:
    """What may be edited now, per object, and why the rest is not offered (AC-P1-13c). Empty lists = nothing."""
    now = now or datetime.now(timezone.utc)
    ids = draft.meta_ids or {}
    out: dict[str, Any] = {"ad_set": [], "ad": [], "not_offered": dict(NOT_OFFERED), "reason": None}
    if ((draft.brief or {}).get("target") or {}).get("mode") == "existing_ad_set":
        out["reason"] = "existing_ad_set"  # ads added to an existing ad set: NADIA never edits that ad set
        return out
    if draft.mode != "live" or not all(ids.get(k) for k in ("campaign_id", "ad_set_id", "ad_id")):
        out["reason"] = "not_published"
        return out
    if draft.status not in ("built", "active"):
        out["reason"] = "draft_state"
        return out
    if write_policy.classify(db, draft=draft) != "nadia":
        out["reason"] = "external"
        return out
    targeting = draft.targeting or {}
    if _provider_status(draft, "ad_set") not in CLOSED_STATUSES:
        fields = ["targeting"]
        if (targeting.get("bid_strategy") or "LOWEST_COST_WITHOUT_CAP") in CAP_STRATEGIES:
            fields.append("bid_amount")
        end = _parse_time(targeting.get("end_time"))
        if (targeting.get("budget_type") or "daily") == "daily" and (end is None or end > now):
            fields.append("end_time")
        out["ad_set"] = fields
    if _provider_status(draft, "ad") not in CLOSED_STATUSES:
        out["ad"] = ["name"]
    return out


def _sent_targeting(draft: AdsStudioDraft) -> dict:
    return _copy.deepcopy(((draft.payload or {}).get("ad_set") or {}).get("targeting") or (draft.targeting or {}).get("meta_targeting") or {})


def _targeting_compare(spec: dict) -> dict:
    return {"targeting.age_min": spec.get("age_min"), "targeting.age_max": spec.get("age_max"),
            "targeting.genders": sorted(spec.get("genders") or []) or None}


def build_change(draft: AdsStudioDraft, obj: str, field: str, value: Any, *, now: datetime | None = None) -> dict:
    """The Meta fields to send, what Meta should then report (``compare``) and what it reported before (``previous``)."""
    now = now or datetime.now(timezone.utc)
    targeting = draft.targeting or {}
    payload = draft.payload or {}
    if obj == "ad" and field == "name":
        name = " ".join(str(value or "").split())[:400]
        if not name:
            raise UnprocessableError("The ad name cannot be empty.", details={"field": "value"})
        previous = (draft.result or {}).get("ad_name") or (payload.get("ad") or {}).get("name")
        return {"fields": {"name": name}, "compare": {"name": name}, "previous": {"name": previous}, "value": name}
    if obj != "ad_set":
        raise UnprocessableError("Choose the ad set or the ad.", details={"field": "object"})
    if field == "bid_amount":
        try:
            amount = float(value)
        except (TypeError, ValueError):
            raise UnprocessableError("Enter the bid amount in rupees.", details={"field": "value"}) from None
        if not (0 < amount <= 1_000_000):
            raise UnprocessableError("The bid amount must be above 0 and at most ₹10,00,000.", details={"field": "value"})
        minor = payload_builder.minor_units(amount)
        before = targeting.get("bid_amount")
        return {"fields": {"bid_amount": minor}, "compare": {"bid_amount": minor},
                "previous": {"bid_amount": payload_builder.minor_units(before) if before is not None else None}, "value": amount}
    if field == "end_time":
        end = _parse_time(value)
        if end is None:
            raise UnprocessableError("The end time needs a timezone offset, for example 2027-01-05T09:00:00+05:30.", details={"field": "value"})
        start = _parse_time(targeting.get("start_time"))
        if end <= max(now, start or now):
            raise UnprocessableError("The end time must be in the future and after the start time.", details={"field": "value"})
        return {"fields": {"end_time": end.isoformat()}, "compare": {"end_time": end.isoformat()},
                "previous": {"end_time": targeting.get("end_time")}, "value": end.isoformat()}
    if field == "targeting":
        if not isinstance(value, dict):
            raise UnprocessableError("Send ageMin, ageMax and gender.", details={"field": "value"})
        try:
            age_min, age_max = int(value.get("ageMin")), int(value.get("ageMax"))
        except (TypeError, ValueError):
            raise UnprocessableError("Send ageMin and ageMax as whole numbers.", details={"field": "value"}) from None
        gender = value.get("gender") or "all"
        if not (18 <= age_min <= age_max <= 65) or gender not in ("all", "male", "female"):
            raise UnprocessableError("Ages must be 18 to 65 (minimum not above maximum) and gender all, male or female.",
                                     details={"field": "value"})
        spec = _sent_targeting(draft)
        previous = _targeting_compare(spec)
        spec.update({"age_min": age_min, "age_max": age_max})
        spec.pop("genders", None)
        if GENDER_CODES.get(gender):
            spec["genders"] = list(GENDER_CODES[gender])
        declaration = special_categories.declaration_of(draft.brief)
        broken = special_categories.violations((declaration or {}).get("categories") or [], spec)
        if broken:
            raise UnprocessableError("This targeting breaks the ad's special ad category restrictions.", details={"violations": broken})
        return {"fields": {"targeting": spec}, "compare": _targeting_compare(spec), "previous": previous,
                "value": {"age_min": age_min, "age_max": age_max, "gender": gender}}
    raise UnprocessableError("That field cannot be edited.", details={"field": "field"})


def apply(draft: AdsStudioDraft, op) -> None:
    """A confirmed (or person-recorded) edit → the draft's local copy of what is on Meta."""
    req = op.request or {}
    field, obj = req.get("field"), req.get("object")
    sent = req.get("fields") or {}
    targeting = dict(draft.targeting or {})
    payload = _copy.deepcopy(draft.payload or {})
    ad_set = payload.setdefault("ad_set", {})
    if obj == "ad" and field == "name":
        draft.result = {**(draft.result or {}), "ad_name": sent["name"]}
        payload.setdefault("ad", {})["name"] = sent["name"]
    elif field == "bid_amount":
        targeting["bid_amount"] = float(req["value"])
        ad_set["bid_amount"] = sent["bid_amount"]
    elif field == "end_time":
        targeting["end_time"] = sent["end_time"]
        ad_set["end_time"] = sent["end_time"]
        payload.setdefault("review", {})["end_time"] = sent["end_time"]
    elif field == "targeting":
        v = req["value"]
        targeting.update({"age_min": v["age_min"], "age_max": v["age_max"], "gender": v["gender"]})
        meta = dict(targeting.get("meta_targeting") or {})
        meta.update({"age_min": v["age_min"], "age_max": v["age_max"]})
        meta.pop("genders", None)
        if sent["targeting"].get("genders"):
            meta["genders"] = sent["targeting"]["genders"]
        targeting["meta_targeting"] = meta
        ad_set["targeting"] = sent["targeting"]
    draft.targeting = targeting
    draft.payload = payload


def _dig(row: dict, path: str) -> Any:
    value: Any = row
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    if path.endswith("genders"):
        return sorted(value) or None if isinstance(value, list) else None
    return value


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str) and (ta := _parse_time(a)) and (tb := _parse_time(b)):
        return ta == tb
    if isinstance(a, (int, float)) and isinstance(b, (str, int, float)) and not isinstance(b, bool):
        try:
            return abs(float(a) - float(b)) < 0.5
        except ValueError:
            return False
    return a == b


def observe(client, op) -> tuple[Any, bool, bool]:
    """Reconciliation read for an ``edit``: (value seen, applied, not applied)."""
    req = op.request or {}
    wanted, previous = req.get("compare") or {}, req.get("previous") or {}
    top = sorted({k.split(".")[0] for k in wanted})
    row = client.read_object(str(req["object_id"]), ",".join(["id", *top]))
    seen = {k: _dig(row, k) for k in wanted}
    applied = all(_same(wanted[k], seen[k]) for k in wanted)
    not_applied = all(_same(previous.get(k), seen[k]) for k in wanted)
    return seen, applied, not_applied


def edit_live(db: Session, settings: Settings, draft_id: str, *, obj: str, field: str, value: Any, transport=None,
              idempotency_key: str | None = None, actor=None):
    """One edit of a published ad set or ad on Meta. Returns ``controls.ControlResult``."""
    from . import controls
    from .studio import service as studio

    actor = actor or controls.Actor(None)
    draft = controls._draft(db, draft_id)

    def precheck(d: AdsStudioDraft) -> None:
        allowed = edit_options(db, d)
        if field not in allowed.get(obj, []):
            raise EditNotAllowed("This change is not offered for this ad in its current state.",
                                 details={"object": obj, "field": field, "allowed": {k: allowed[k] for k in ("ad_set", "ad")},
                                          "reason": allowed.get("reason")})

    precheck(draft)
    change = build_change(draft, obj, field, value)
    object_id = str((draft.meta_ids or {}).get("ad_set_id" if obj == "ad_set" else "ad_id"))
    request = {"object": obj, "object_id": object_id, "field": field, **change, "previous_draft_status": draft.status}
    begun, _ = controls._prepare(db, settings, draft, operation="edit", request=request, idempotency_key=idempotency_key, actor=actor,
                                 precheck=precheck, eligibility_action=None, transport=transport,
                                 intent={"action": "edit", "object": obj, "field": field, "value": change["value"]})
    if begun.replay:
        return controls.ControlResult(controls._draft(db, draft_id), begun.op, True)
    client, draft, op = controls._begin_execute(db, settings, begun.op.id, draft_id,
                                                lambda d: studio._client_for(db, settings, d, transport, write=True), precheck, actor=actor)
    label = f"{obj.replace('_', ' ')} {field.replace('_', ' ')}"
    with client, controls.provider_writes(db, draft.workspace_id, "ads.edit"):
        try:
            client.update_object(object_id, change["fields"])
        except MetaPublishError as exc:
            if exc.ambiguous:
                operations.mark_unknown(op, "unconfirmed_write", exc.safe_message, provider_ids={"object_id": object_id})
                operations.mark_draft_unresolved(draft, op, exc.safe_message)
                operations.notify_unresolved(db, op)
                controls._audit(db, draft, op, "Ad Studio: Meta change unconfirmed",
                                f"Meta did not confirm the {label} change of Ad Studio draft {draft.id}; NADIA will not resend it.")
                db.flush()
                return controls.ControlResult(draft, op)
            operations.reject(op, "provider_rejected", exc.safe_message)
            controls._audit(db, draft, op, "Ad Studio: edit refused by Meta",
                            f"Meta refused the {label} change of Ad Studio draft {draft.id}; nothing changed in NADIA.")
            db.commit()
            raise controls._meta_error(exc) from None
    operations.confirm(op)
    apply(draft, op)
    draft.error = None
    controls._audit(db, draft, op, "Ad Studio: Meta ad updated", f"Changed the {label} of Meta draft {draft.id}.",
                    extra={"object": obj, "field": field, "value": change["value"]})
    db.flush()
    return controls.ControlResult(draft, op)
