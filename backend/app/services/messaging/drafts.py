"""AI-assisted reply drafts (P1-1 d). A draft is returned as text and stored nowhere; it is never sent.

The customer's messages are customer data: ``AIGateway.generate(data_class="customer")`` refuses them unless
``AI_CUSTOMER_DATA_APPROVED`` is on (D-2), and masks PII when it is. Sending stays a separate, explicit human action
(``send.send_reply`` with ``origin="ai_draft"``), which applies every send safeguard again.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.prompts import MESSAGE_DRAFT_PROMPT_VERSION, MESSAGE_DRAFT_SYSTEM, data_block
from app.ai.safety import injection_suspected, sanitize_untrusted
from app.ai.schemas import MessageReplyDraft
from app.ai.service import AIGateway
from app.core.config import Settings
from app.models import Conversation, Message

from .send import ensure_enabled

HISTORY = 12


def draft_reply(db: Session, settings: Settings, gateway: AIGateway, conversation: Conversation) -> dict:
    ensure_enabled(settings)
    rows = list(db.scalars(select(Message).where(Message.conversation_id == conversation.id, Message.text.is_not(None))
                           .order_by(Message.sent_at.desc()).limit(HISTORY)))
    rows.reverse()
    history = [{"from": "customer" if m.direction == "inbound" else "eko", "text": sanitize_untrusted(m.text, max_chars=800)} for m in rows]
    suspected = any(injection_suspected(m.text) for m in rows if m.direction == "inbound")
    gen = gateway.generate(task="message_reply_draft", prompt_version=MESSAGE_DRAFT_PROMPT_VERSION, schema=MessageReplyDraft,
                           data_class="customer", system=MESSAGE_DRAFT_SYSTEM, user=data_block("CONVERSATION", history),
                           max_output_tokens=400)
    out: MessageReplyDraft = gen.output  # type: ignore[assignment]
    return {"text": out.reply, "uncertainty": "high" if suspected else out.uncertainty, "injectionSuspected": suspected,
            "requiresHumanSend": True}
