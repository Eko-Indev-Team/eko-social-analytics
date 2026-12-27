"""Where the DM Responder reads and writes conversations: exactly ONE stored copy of each DM.

* MESSAGING_ENABLED on: the messaging inbox (``conversations`` / ``messages``) already stores every DM, so it is the
  agent's store too. Webhook intake keeps no copy of its own in ``direct_messages``.
* MESSAGING_ENABLED off: there is no inbox, so intake keeps the minimal ``direct_messages`` copy (only for workspaces
  with the DM Responder on, pruned after ``DM_KEEP_DAYS``).

Callers see the same plain ``DM`` records either way (direction ``in`` / ``out``; ``thread_id`` = the customer's
PSID / IGSID). Every query runs under the bound workspace like any other agent read.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.models import Conversation, DirectMessage, Message


@dataclass(frozen=True)
class DM:
    platform: str
    account_id: str
    thread_id: str
    mid: str | None
    direction: str  # "in" | "out"
    text: str | None
    sent_at: datetime


def uses_inbox(settings: Any) -> bool:
    return bool(getattr(settings, "messaging_enabled", False))


def recent(db: Any, settings: Any, since: datetime) -> list[DM]:
    """Every DM sent at or after ``since``, oldest first."""
    if uses_inbox(settings):
        rows = db.execute(select(Message, Conversation).join(Conversation, Message.conversation_id == Conversation.id)
                          .where(Message.sent_at >= since, Message.status != "failed").order_by(Message.sent_at))
        return [DM(m.platform, c.account_external_id, c.participant_id, m.provider_message_id,
                   "in" if m.direction == "inbound" else "out", m.text, m.sent_at) for m, c in rows]
    return [DM(r.platform, r.account_id, r.thread_id, r.mid, r.direction, r.text, r.sent_at)
            for r in db.scalars(select(DirectMessage).where(DirectMessage.sent_at >= since).order_by(DirectMessage.sent_at))]


def last_inbound(db: Any, settings: Any, platform: str, thread_id: str) -> datetime | None:
    if uses_inbox(settings):
        return db.scalar(select(Message.sent_at).join(Conversation, Message.conversation_id == Conversation.id)
                         .where(Conversation.platform == platform, Conversation.participant_id == thread_id,
                                Message.direction == "inbound").order_by(Message.sent_at.desc()).limit(1))
    return db.scalar(select(DirectMessage.sent_at).where(DirectMessage.platform == platform, DirectMessage.thread_id == thread_id,
                                                         DirectMessage.direction == "in").order_by(DirectMessage.sent_at.desc()).limit(1))


AGENT_KEY_PREFIX = "dm_responder:"  # idempotency_key of the replies the agent sent (inbox mode), told apart from staff replies


def agent_reply_texts(db: Any, settings: Any, since: datetime) -> list[str]:
    """The text of every reply the DM Responder itself sent at or after ``since``."""
    if uses_inbox(settings):
        return [t for t in db.scalars(select(Message.text).where(
            Message.direction == "outbound", Message.sent_at >= since, Message.idempotency_key.like(AGENT_KEY_PREFIX + "%"))) if t]
    return [t for t in db.scalars(select(DirectMessage.text).where(DirectMessage.direction == "out", DirectMessage.sent_at >= since)) if t]


def record_outbound(db: Any, settings: Any, *, platform: str, account_id: str, thread_id: str, provider_mid: str | None,
                    text: str, now: datetime, workspace_id: str | None = None, account_ref: str | None = None) -> None:
    """Store the agent's sent reply once. In inbox mode it becomes an outbound inbox message (origin ``ai_draft``: written
    by the agent, sent after a person approved it), so Meta's page echo of it is recognised as a duplicate."""
    if uses_inbox(settings):
        from app.services.messaging.store import conversation_for

        if provider_mid and db.scalar(select(Message.id).where(Message.platform == platform,
                                                               Message.provider_message_id == provider_mid)) is not None:
            return
        if not workspace_id or not account_ref:
            return  # no connected account to file it under (the send itself already needed one)
        conv = conversation_for(db, workspace_id=workspace_id, platform=platform, account_ref=account_ref,
                                account_external_id=account_id, participant_id=thread_id, participant_name=None)
        db.add(Message(id=f"msg_{secrets.token_hex(8)}", workspace_id=workspace_id, conversation_id=conv.id, platform=platform,
                       provider_message_id=provider_mid, direction="outbound", origin="ai_draft", text=text[:2000],
                       status="sent", sent_at=now, has_attachments=False,
                       idempotency_key=AGENT_KEY_PREFIX + secrets.token_hex(10)))
        if conv.last_message_at is None or now > conv.last_message_at:
            conv.last_message_at = now
        db.flush()
        return
    mid = str(provider_mid or f"nadia_{secrets.token_hex(8)}")[:128]
    if db.scalar(select(DirectMessage.id).where(DirectMessage.platform == platform, DirectMessage.mid == mid)) is None:
        db.add(DirectMessage(id=f"dm_{secrets.token_hex(10)}", platform=platform, account_id=account_id, thread_id=thread_id,
                             mid=mid, direction="out", text=text[:2000], has_attachments=False, sent_at=now))
        db.flush()
