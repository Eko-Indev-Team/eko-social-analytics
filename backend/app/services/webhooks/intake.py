"""Turn a verified Meta webhook body into durable event rows (one per change / messaging item).

Called by the endpoint *after* the signature check and *before* it answers 200:

* :func:`parse_body` validates the envelope (``{"object": str, "entry": [...]}``), splits every entry's ``changes`` and
  ``messaging`` items into :class:`EventDraft` s (several entries and several changes per request are normal) and keeps
  only a sanitized copy of each change — never Facebook / Instagram user ids, never message text.
* :func:`accept` inserts them with ``ON CONFLICT DO NOTHING`` on ``(source, dedup_key)`` and returns the ids that are
  new, so redeliveries and concurrent duplicate deliveries are no-ops. The caller commits, then dispatches the new ids.

Direct messages (phase 3, docs/AGENTS_PLAN.md §2b): the event row stays sanitized as before. A message's text and the
other person's scoped id ride along on the draft (``EventDraft.dm``, never in the event payload) and :func:`accept`
saves them as a ``direct_messages`` row ONLY when the DM Responder agent is switched on in the workspace that owns the
account; otherwise they are dropped here, exactly as before.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field as dc_field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Agent, DirectMessage, FacebookPage, InstagramConnection, MetaWebhookEvent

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
    # The message itself (text, other person's id), kept out of the payload, of equality and of repr; see the module doc.
    dm: dict[str, Any] | None = dc_field(default=None, compare=False, repr=False)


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


DM_TEXT_MAX = 2000


def _dm(obj: str, account_id: str | None, item: dict) -> dict[str, Any] | None:
    """The DM a ``messaging`` item carries (a received or echoed text/attachment message), or None."""
    body = item.get("message")
    if obj not in ("instagram", "page") or not account_id or not isinstance(body, dict) or not _id(body.get("mid")):
        return None
    sender = _id((item.get("sender") or {}).get("id")) if isinstance(item.get("sender"), dict) else None
    recipient = _id((item.get("recipient") or {}).get("id")) if isinstance(item.get("recipient"), dict) else None
    echo = bool(body.get("is_echo")) or sender == account_id
    thread = recipient if echo else sender
    if not thread or thread == account_id:
        return None
    text = body.get("text") if isinstance(body.get("text"), str) else None
    ts = item.get("timestamp")
    return {"platform": "instagram" if obj == "instagram" else "facebook", "accountId": account_id, "threadId": thread,
            "mid": _id(body.get("mid")), "direction": "out" if echo else "in", "text": text[:DM_TEXT_MAX] if text else None,
            "hasAttachments": bool(body.get("attachments")),
            "timestamp": ts if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None}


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
            draft = EventDraft(obj, "messages" if kind == "message" else f"messaging_{kind}", account_id, _digest(key), payload,
                               dm=_dm(obj, account_id, item) if kind == "message" else None)
            drafts.setdefault(draft.dedup_key, draft)
        if len(drafts) > MAX_EVENTS_PER_REQUEST:
            raise InvalidPayload("too many events in one request")
    return list(drafts.values())


# --------------------------------------------------------------------------------- accept
def accept(db: Session, *, source: str, app_id: str | None, drafts: list[EventDraft], now: datetime,
           keep_dms: bool = True) -> list[str]:
    """Insert the drafts (deduplicated); returns the ids of the rows that are new. Does not commit. ``keep_dms=False``
    (MESSAGING_ENABLED: the inbox stores every DM) skips the DM Responder's own copy, so each DM is stored once."""
    if not drafts:
        return []
    rows = [{"id": f"mwh_{secrets.token_hex(10)}", "source": source, "app_id": (app_id or None) and app_id[:64], "object": d.object,
             "field": d.field, "account_id": d.account_id, "dedup_key": d.dedup_key, "payload": d.payload, "status": "queued",
             "attempts": 0, "received_at": now} for d in drafts]
    stmt = insert(MetaWebhookEvent).values(rows).on_conflict_do_nothing(index_elements=["source", "dedup_key"]).returning(MetaWebhookEvent.id)
    new_ids = list(db.execute(stmt).scalars())
    if keep_dms:
        save_direct_messages(db, [d.dm for d in drafts if d.dm], now)
    return new_ids


def dm_workspace(db: Session, platform: str, account_id: str) -> str | None:
    """The workspace that owns the Instagram account / Facebook Page AND has the DM Responder switched on, else None."""
    if platform == "instagram":
        owners = select(InstagramConnection.workspace_id).where(InstagramConnection.ig_user_id == account_id)
    else:
        owners = select(FacebookPage.workspace_id).where(FacebookPage.page_id == account_id, FacebookPage.status != "disconnected")
    return db.scalar(select(Agent.workspace_id).where(Agent.key == "dm_responder", Agent.enabled.is_(True),
                                                      Agent.workspace_id.in_(owners)).limit(1))


def save_direct_messages(db: Session, dms: list[dict[str, Any]], now: datetime) -> int:
    """Store the DMs whose account belongs to a workspace with the DM Responder on (deduplicated on platform + mid)."""
    from datetime import timezone

    saved = 0
    owners: dict[tuple[str, str], str | None] = {}
    for dm in dms:
        key = (dm["platform"], dm["accountId"])
        if key not in owners:
            owners[key] = dm_workspace(db, *key)
        workspace_id = owners[key]
        if not workspace_id:
            continue
        sent_at = datetime.fromtimestamp(dm["timestamp"] / 1000, tz=timezone.utc) if dm.get("timestamp") else now
        result = db.execute(insert(DirectMessage).values(
            id=f"dm_{secrets.token_hex(10)}", workspace_id=workspace_id, platform=dm["platform"], account_id=dm["accountId"],
            thread_id=dm["threadId"], mid=dm["mid"], direction=dm["direction"], text=dm.get("text"),
            has_attachments=bool(dm.get("hasAttachments")), sent_at=sent_at,
        ).on_conflict_do_nothing(index_elements=["platform", "mid"]))
        saved += result.rowcount or 0
    return saved
