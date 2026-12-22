"""Turn a verified Meta webhook body into durable event rows (one per change / messaging item).

Called by the endpoint *after* the signature check and *before* it answers 200:

* :func:`parse_body` validates the envelope (``{"object": str, "entry": [...]}``), splits every entry's ``changes`` and
  ``messaging`` items into :class:`EventDraft` s (several entries and several changes per request are normal) and keeps
  only a sanitized copy of each change — never Facebook / Instagram user ids, never message text.
* :func:`accept` inserts them with ``ON CONFLICT DO NOTHING`` on ``(source, dedup_key)`` and returns the ids that are
  new, so redeliveries and concurrent duplicate deliveries are no-ops. The caller commits, then dispatches the new ids.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import MetaWebhookEvent

MAX_EVENTS_PER_REQUEST = 1000  # Meta batches at most 1000 updates per request
_ID_MAX = 64


class InvalidPayload(ValueError):
    """The body is not a Meta webhook envelope (→ 400). The message is safe to log (no payload content)."""


@dataclass(frozen=True)
class EventDraft:
    object: str
    field: str
    account_id: str | None
    dedup_key: str
    payload: dict[str, Any]


# ------------------------------------------------------------------------------------ helpers
def _id(value: object) -> str | None:
    """A Meta id as a bounded string (ids arrive as strings or integers)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | str):
        text = str(value).strip()
        return text[:_ID_MAX] if text else None
    return None


def _scalar(value: object, limit: int = 200) -> str | int | bool | None:
    if isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        return value[:limit]
    return None


def _text(value: object, limit: int = 8000) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _canonical(*parts: object) -> str:
    return json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _pick(value: dict, keys: tuple[str, ...], *, ids: tuple[str, ...] = ()) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in keys:
        if key in value:
            item = _id(value[key]) if key in ids else _scalar(value[key])
            if item is not None:
                out[key] = item
    return out


# ------------------------------------------------------------------------------- sanitizers
def _sanitize_change(obj: str, field: str, account_id: str | None, value: dict) -> dict[str, Any]:
    if obj == "page" and field == "leadgen":
        return _pick(value, ("leadgen_id", "page_id", "form_id", "ad_id", "adgroup_id", "created_time"),
                     ids=("leadgen_id", "page_id", "form_id", "ad_id", "adgroup_id"))
    if obj == "page" and field == "feed":
        out = _pick(value, ("item", "verb", "comment_id", "post_id", "parent_id", "created_time", "edited_time", "reaction_type", "published"),
                    ids=("comment_id", "post_id", "parent_id"))
        if (message := _text(value.get("message"))) is not None:
            out["message"] = message
        author = value.get("from") if isinstance(value.get("from"), dict) else {}
        if author:  # display name only; the author's Facebook id is never stored
            out["from"] = {"name": _text(author.get("name"), 200), "is_page": bool(account_id and _id(author.get("id")) == account_id)}
        return out
    if obj == "instagram" and field in ("comments", "live_comments"):
        out = _pick(value, ("id", "parent_id"), ids=("id", "parent_id"))
        if (text := _text(value.get("text"))) is not None:
            out["text"] = text
        media = value.get("media") if isinstance(value.get("media"), dict) else {}
        if media:
            out["media"] = _pick(media, ("id", "media_product_type"), ids=("id",))
        author = value.get("from") if isinstance(value.get("from"), dict) else {}
        if author:  # username only; the Instagram-scoped user id is never stored
            out["from"] = {"username": _text(author.get("username"), 64), "is_self": bool(account_id and _id(author.get("id")) == account_id)}
        return out
    if obj == "instagram" and field == "mentions":
        return _pick(value, ("media_id", "comment_id"), ids=("media_id", "comment_id"))
    if obj == "permissions":
        return _pick(value, ("verb",))
    if obj == "ad_account":
        return _pick(value, ("id", "level", "status_name", "error_code", "error_summary"), ids=("id",))
    # Unsupported field: keep only which keys arrived (enough to diagnose, nothing personal).
    return {"keys": sorted(str(k)[:64] for k in value)[:50]}


def _sanitize_messaging(item: dict) -> tuple[str, dict[str, Any], str | None]:
    """(kind, sanitized payload, stable id) for one ``entry.messaging`` item. No text, no sender / recipient ids."""
    kind = next((k for k in ("message", "reaction", "read", "postback", "referral", "optin", "message_edit") if k in item), "other")
    body = item.get(kind) if isinstance(item.get(kind), dict) else {}
    mid = _id(body.get("mid")) if body else None
    out: dict[str, Any] = {"kind": kind, "timestamp": _scalar(item.get("timestamp"))}
    if mid:
        out["mid"] = mid
    if kind == "message":
        out["is_echo"] = bool(body.get("is_echo"))
        out["has_attachments"] = bool(body.get("attachments"))
    return kind, out, mid


# ---------------------------------------------------------------------------------- parse
def parse_body(body: bytes) -> list[EventDraft]:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise InvalidPayload("body is not valid JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("object"), str) or not isinstance(data.get("entry"), list):
        raise InvalidPayload("body is not a Meta webhook envelope")
    obj = data["object"].strip().lower()[:32]
    if not obj:
        raise InvalidPayload("object is empty")
    # User-level objects (permissions) carry the Facebook user id in entry.id: never stored.
    keep_account = obj not in ("permissions", "user")

    drafts: dict[str, EventDraft] = {}
    for entry in data["entry"]:
        if not isinstance(entry, dict):
            raise InvalidPayload("entry item is not an object")
        account_id = _id(entry.get("id"))
        changes = entry.get("changes", [])
        messaging = entry.get("messaging", [])
        if not isinstance(changes, list) or not isinstance(messaging, list):
            raise InvalidPayload("changes / messaging is not a list")
        for change in changes:
            if not isinstance(change, dict) or not isinstance(change.get("field"), str):
                raise InvalidPayload("change without a field")
            field = change["field"].strip().lower()[:64]
            value = change.get("value") if isinstance(change.get("value"), dict) else {}
            if obj == "page" and field == "leadgen" and _id(value.get("leadgen_id")):
                key = _canonical(obj, "leadgen", _id(value.get("leadgen_id")))
            else:
                key = _canonical(obj, account_id, field, value)
            draft = EventDraft(obj, field, account_id if keep_account else None, _digest(key),
                               _sanitize_change(obj, field, account_id, value))
            drafts.setdefault(draft.dedup_key, draft)
        for item in messaging:
            if not isinstance(item, dict):
                raise InvalidPayload("messaging item is not an object")
            kind, payload, mid = _sanitize_messaging(item)
            key = _canonical(obj, "messaging", kind, mid) if mid else _canonical(obj, account_id, "messaging", item)
            draft = EventDraft(obj, "messages" if kind == "message" else f"messaging_{kind}", account_id, _digest(key), payload)
            drafts.setdefault(draft.dedup_key, draft)
        if len(drafts) > MAX_EVENTS_PER_REQUEST:
            raise InvalidPayload("too many events in one request")
    return list(drafts.values())


# --------------------------------------------------------------------------------- accept
def accept(db: Session, *, source: str, app_id: str | None, drafts: list[EventDraft], now: datetime) -> list[str]:
    """Insert the drafts (deduplicated); returns the ids of the rows that are new. Does not commit."""
    if not drafts:
        return []
    rows = [{"id": f"mwh_{secrets.token_hex(10)}", "source": source, "app_id": (app_id or None) and app_id[:64], "object": d.object,
             "field": d.field, "account_id": d.account_id, "dedup_key": d.dedup_key, "payload": d.payload, "status": "queued",
             "attempts": 0, "received_at": now} for d in drafts]
    stmt = insert(MetaWebhookEvent).values(rows).on_conflict_do_nothing(index_elements=["source", "dedup_key"]).returning(MetaWebhookEvent.id)
    return list(db.execute(stmt).scalars())
