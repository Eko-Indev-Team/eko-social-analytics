"""Store one message fetched from Meta by its id (P1-1 a). Idempotent: the same mid is stored once per workspace.

The caller (a webhook handler) has already bound the session to the workspace that owns the connected Page / Instagram
account, so the tenant filter applies to every read here. ``graph`` is Meta's ``GET /<MESSAGE_ID>`` answer.
"""

from __future__ import annotations

import secrets
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Conversation, Message, MessageAttachment
from app.services.common import utcnow
from app.services.facebook.sync import parse_time

MAX_TEXT = 8000


def _party(value: object) -> tuple[str | None, str | None]:
    if not isinstance(value, dict):
        return None, None
    pid = value.get("id")
    name = value.get("name") or value.get("username")
    return (str(pid)[:64] if isinstance(pid, str | int) and str(pid) else None,
            str(name)[:200] if isinstance(name, str) and name.strip() else None)


def _recipient(value: object) -> tuple[str | None, str | None]:
    if isinstance(value, dict) and isinstance(value.get("data"), list) and value["data"]:
        return _party(value["data"][0])
    return _party(value)


def _attachment_types(value: object) -> list[str]:
    rows = value.get("data") if isinstance(value, dict) else value
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows[:20]:
        if isinstance(row, dict):
            kind = row.get("type") or ("image" if row.get("image_data") else "video" if row.get("video_data") else
                                       (str(row.get("mime_type") or "file").split("/")[0]))
            out.append(str(kind)[:32])
    return out


def conversation_for(db: Session, *, workspace_id: str, platform: str, account_ref: str, account_external_id: str,
                     participant_id: str, participant_name: str | None) -> Conversation:
    db.execute(insert(Conversation).values(
        id=f"mcv_{secrets.token_hex(8)}", workspace_id=workspace_id, platform=platform, account_ref=account_ref,
        account_external_id=account_external_id, participant_id=participant_id, participant_name=participant_name,
    ).on_conflict_do_nothing(index_elements=["workspace_id", "platform", "account_external_id", "participant_id"]))
    conv = db.scalar(select(Conversation).where(
        Conversation.workspace_id == workspace_id, Conversation.platform == platform,
        Conversation.account_external_id == account_external_id, Conversation.participant_id == participant_id,
    ).with_for_update())
    assert conv is not None
    if participant_name and conv.participant_name != participant_name:
        conv.participant_name = participant_name
    conv.account_ref = account_ref  # a reconnected Page / account gets a new local id
    return conv


def store_fetched(db: Session, *, workspace_id: str, platform: str, account_ref: str, account_external_id: str,
                  graph: dict, now: datetime | None = None, count_unread: bool = True) -> str:
    """Returns ``message_saved`` | ``echo_saved`` | ``message_duplicate`` | ``message_unaddressed``.

    ``count_unread=False`` (the old-conversation import, ``messaging.history``) stores the message without raising the
    conversation's unread count: history is not news."""
    mid = graph.get("id")
    if not isinstance(mid, str) or not mid:
        return "message_unaddressed"
    if db.scalar(select(Message.id).where(Message.workspace_id == workspace_id, Message.platform == platform,
                                          Message.provider_message_id == mid)) is not None:
        return "message_duplicate"  # redelivered / replayed webhook, or the echo of a reply NADIA sent
    sender_id, sender_name = _party(graph.get("from"))
    recipient_id, recipient_name = _recipient(graph.get("to"))
    outbound = sender_id == account_external_id
    participant_id, participant_name = (recipient_id, recipient_name) if outbound else (sender_id, sender_name)
    if not participant_id or participant_id == account_external_id:
        return "message_unaddressed"
    at = parse_time(graph.get("created_time")) or now or utcnow()
    conv = conversation_for(db, workspace_id=workspace_id, platform=platform, account_ref=account_ref,
                            account_external_id=account_external_id, participant_id=participant_id, participant_name=participant_name)
    text = graph.get("message")
    kinds = _attachment_types(graph.get("attachments"))
    message_id = f"msg_{secrets.token_hex(8)}"
    inserted = db.execute(insert(Message).values(
        id=message_id, workspace_id=workspace_id, conversation_id=conv.id, platform=platform, provider_message_id=mid,
        direction="outbound" if outbound else "inbound", origin="page_echo" if outbound else "customer",
        text=text[:MAX_TEXT] if isinstance(text, str) and text else None, status="sent" if outbound else "received",
        sent_at=at, has_attachments=bool(kinds),
    ).on_conflict_do_nothing(index_elements=["workspace_id", "platform", "provider_message_id"]).returning(Message.id)).scalar()
    if inserted is None:
        return "message_duplicate"  # a concurrent delivery stored it first
    for kind in kinds:
        db.add(MessageAttachment(id=f"mat_{secrets.token_hex(8)}", workspace_id=workspace_id, message_id=message_id,
                                 attachment_type=kind, created_at=at))
    if conv.last_message_at is None or at > conv.last_message_at:
        conv.last_message_at = at
    if not outbound:
        if conv.last_inbound_at is None or at > conv.last_inbound_at:
            conv.last_inbound_at = at
        if count_unread:
            conv.unread_count = (conv.unread_count or 0) + 1
    db.flush()
    return "echo_saved" if outbound else "message_saved"
