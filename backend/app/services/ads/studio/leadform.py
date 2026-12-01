"""Meta lead form (Instant Form) for Ad Studio drafts whose destination is ``lead_form`` (unified plan, Part A).

The default questions ask what Eko's lead qualification needs (docs/LEAD_QUALIFICATION.md): full name, phone, PIN code,
highest education, "can you invest ₹3–5 lakh" and "would you consider ESAF". The question ``key``s are stable and are
what the lead sync maps answers on (``field_labels``), so a label edited by staff still feeds the right qualification
field. The qualification rules themselves are untouched (``app.services.qualification``).

Mirrors ``frontend/src/features/ad-studio/leadFormDefaults.ts`` — keep the keys and default texts identical.
"""

from __future__ import annotations

import re
from typing import Any

from . import payload as payload_builder

QUESTION_TYPES = ("full_name", "phone", "zip", "custom")
META_PREFILL_TYPES = {"full_name": "FULL_NAME", "phone": "PHONE", "zip": "ZIP"}

# Question key → qualification field (several spellings accepted for hand-made keys).
KEY_FIELDS: dict[str, str] = {
    "pincode": "pincode", "pin_code": "pincode", "zip": "pincode",
    "education": "education",
    "can_invest": "can_invest", "invest": "can_invest",
    "esaf_interest": "esaf", "esaf": "esaf",
}
QUALIFYING_FIELDS = ("pincode", "education", "can_invest", "esaf")

DEFAULT_INTRO = "Become an SBI banking point (CSP) in your village. Share a few details and our team will call you."
DEFAULT_THANK_YOU = "Thank you! Our team will call you within 2 working days."
DEFAULT_QUESTIONS: list[dict[str, Any]] = [
    {"key": "full_name", "type": "full_name", "label": "Full name", "options": None},
    {"key": "phone", "type": "phone", "label": "Phone number", "options": None},
    {"key": "pincode", "type": "zip", "label": "PIN code", "options": None},
    {"key": "education", "type": "custom", "label": "Highest education",
     "options": ["10th", "12th or Intermediate", "Graduate", "Post-graduate"]},
    {"key": "can_invest", "type": "custom", "label": "Can you invest ₹3–5 lakh?", "options": ["Yes", "No"]},
    {"key": "esaf_interest", "type": "custom", "label": "If not, would you consider ESAF (zero investment, ₹1,999 registration)?",
     "options": ["Yes", "No"]},
]

PLACEHOLDER_FORM_ID = "<lead form id from Meta>"
PLACEHOLDER_PRIVACY_URL = "<privacy policy URL not set>"
LEAD_AD_LINK = "http://fb.me/"  # Meta's link for on-ad (Instant Form) lead ads


def default_spec(privacy_url: str | None = None) -> dict[str, Any]:
    return {"intro": DEFAULT_INTRO, "questions": [dict(q, options=list(q["options"]) if q["options"] else None) for q in DEFAULT_QUESTIONS],
            "privacy_policy_url": privacy_url or "", "thank_you_text": DEFAULT_THANK_YOU}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "option"


def normalize(spec: dict[str, Any] | None, *, fallback_privacy_url: str | None) -> dict[str, Any]:
    """Validated, stored form spec (snake_case). Raises ValueError with a person-readable message."""
    spec = dict(spec or default_spec())
    questions = []
    seen: set[str] = set()
    for raw in spec.get("questions") or []:
        qtype = raw.get("type")
        if qtype not in QUESTION_TYPES:
            raise ValueError(f"Unknown lead-form question type: {qtype}.")
        label = " ".join(str(raw.get("label") or "").split())
        if not label:
            raise ValueError("Every lead-form question needs text.")
        key = _slug(str(raw.get("key") or label))
        if key in seen:
            raise ValueError(f"Two lead-form questions use the key '{key}'.")
        seen.add(key)
        options = [" ".join(str(o).split()) for o in (raw.get("options") or []) if str(o).strip()] if qtype == "custom" else []
        if qtype == "custom" and raw.get("options") and len(options) < 2:
            raise ValueError("A multiple-choice question needs at least two answers.")
        questions.append({"key": key, "type": qtype, "label": label, "options": options or None})
    if not questions:
        raise ValueError("A lead form needs at least one question.")
    privacy = (spec.get("privacy_policy_url") or "").strip() or (fallback_privacy_url or "").strip()
    if privacy:
        try:
            privacy = payload_builder.normalize_url(privacy)
        except ValueError:
            raise ValueError("The privacy policy link must be a website address like https://eko.in/privacy") from None
    thank_you = " ".join(str(spec.get("thank_you_text") or "").split()) or DEFAULT_THANK_YOU
    intro = " ".join(str(spec.get("intro") or "").split())
    return {"intro": intro, "questions": questions, "privacy_policy_url": privacy or "", "thank_you_text": thank_you}


def field_map(spec: dict[str, Any] | None) -> dict[str, str | None]:
    """Qualification field → the question key that feeds it (None = the form does not ask it)."""
    out: dict[str, str | None] = dict.fromkeys(QUALIFYING_FIELDS)
    for q in (spec or {}).get("questions") or []:
        field = KEY_FIELDS.get(q["key"]) or ("pincode" if q["type"] == "zip" else None)
        if field and out[field] is None:
            out[field] = q["key"]
    return out


def field_labels(spec: dict[str, Any] | None) -> dict[str, str]:
    """Qualification field → the answer label the lead sync will see (custom questions only: Meta names prefilled
    fields itself, and the PIN code is found by its 6 digits anyway)."""
    out: dict[str, str] = {}
    for q in (spec or {}).get("questions") or []:
        field = KEY_FIELDS.get(q["key"])
        if field and q["type"] == "custom" and field not in out:
            out[field] = q["label"]
    return out


def missing_fields_note(spec: dict[str, Any]) -> str | None:
    missing = [f for f, key in field_map(spec).items() if key is None]
    if not missing:
        return None
    names = {"pincode": "PIN code", "education": "education", "can_invest": "investment", "esaf": "ESAF"}
    return ("The lead form does not ask about " + ", ".join(names[f] for f in missing) +
            ": those leads will show 'Check details' until staff fill the answers in.")


def meta_body(spec: dict[str, Any], *, product: str, page_id: str | None, website_url: str) -> dict[str, Any]:
    """The ``POST /{page_id}/leadgen_forms`` body (page_id is kept for the dry-run view and removed before sending)."""
    questions = []
    for q in spec["questions"]:
        if q["type"] in META_PREFILL_TYPES:
            questions.append({"type": META_PREFILL_TYPES[q["type"]], "key": q["key"]})
        else:
            item: dict[str, Any] = {"type": "CUSTOM", "key": q["key"], "label": q["label"]}
            if q.get("options"):
                item["options"] = [{"value": o, "key": f"{q['key']}_{_slug(o)}"} for o in q["options"]]
            questions.append(item)
    body: dict[str, Any] = {
        "page_id": page_id or "<META_ADS_PAGE_ID not set>",
        "name": f"{product} form"[:200],
        "questions": questions,
        "privacy_policy": {"url": spec.get("privacy_policy_url") or PLACEHOLDER_PRIVACY_URL, "link_text": "Privacy policy"},
        "thank_you_page": {"title": "Thank you", "body": spec["thank_you_text"], "button_type": "VIEW_WEBSITE",
                           "button_text": "Visit website", "website_url": website_url},
    }
    if spec.get("intro"):
        body["context_card"] = {"title": product[:60], "content": [spec["intro"]], "style": "PARAGRAPH_STYLE"}
    return body
