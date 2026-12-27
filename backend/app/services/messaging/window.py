"""Meta's reply windows, enforced server-side (P1-1 b).

* Standard: a business may reply within 24 hours of the customer's last message (Messenger ``RESPONSE``; Instagram
  Direct likewise).
* Messenger ``HUMAN_AGENT`` tag: a human may reply up to 7 days after the customer's last message, only when the app has
  Meta's Human Agent permission. NADIA uses it only when ``MESSAGING_HUMAN_AGENT_APPROVED`` is on (default off). Instagram
  is kept to 24 hours here.
* No message from the customer yet → no window (a business cannot start a conversation).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.config import Settings
from app.models import Conversation

STANDARD_WINDOW = timedelta(hours=24)
HUMAN_AGENT_WINDOW = timedelta(days=7)
HUMAN_AGENT_TAG = "HUMAN_AGENT"


@dataclass(frozen=True)
class ReplyWindow:
    open: bool
    tag: str | None              # None = standard response; "HUMAN_AGENT" = Messenger tag needed
    ends_at: datetime | None     # when the currently applicable window closes (or closed)
    reason: str | None           # no_customer_message | outside_window when closed


def reply_window(conversation: Conversation, settings: Settings, now: datetime) -> ReplyWindow:
    last = conversation.last_inbound_at
    if last is None:
        return ReplyWindow(False, None, None, "no_customer_message")
    standard_end = last + STANDARD_WINDOW
    if now < standard_end:
        return ReplyWindow(True, None, standard_end, None)
    if conversation.platform == "facebook" and settings.messaging_human_agent_approved:
        agent_end = last + HUMAN_AGENT_WINDOW
        if now < agent_end:
            return ReplyWindow(True, HUMAN_AGENT_TAG, agent_end, None)
        return ReplyWindow(False, None, agent_end, "outside_window")
    return ReplyWindow(False, None, standard_end, "outside_window")
