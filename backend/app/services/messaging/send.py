"""Send a reply (P1-1 b, c, e): the only code path that sends a message to a customer.

Order of checks (nothing is written and nothing is sent until all pass):

1. text and idempotency key are valid; a key already used in this workspace returns that message (never sent twice);
2. ``MESSAGING_ENABLED`` is on                                   → else 409 ``messaging_disabled``;
3. live workspace and live integration mode (DEMO-2, Wave 0 B5)  → else 409 ``demo_workspace`` / ``integration_read_only``;
4. Meta's reply window is open (``window``)                       → else 409 ``outside_window`` / ``no_customer_message``;
5. the connection is usable: connected, messaging permission granted, token readable → else 409 with the reason.

Then the outbound row is committed as ``sending`` (unique per workspace + key, so a concurrent duplicate request fails on
the database), Meta is called once inside a ``provider_writes`` scope (no automatic retry), and the row becomes ``sent``
(with Meta's mid), ``failed`` (Meta refused: nothing was delivered) or ``unknown`` (no answer: it may have been delivered;
staff decide whether to send again, with a new key). Every attempt is audited.

Nothing here generates text: an AI draft reaches this function only as the text a person chose to send (``origin``).
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, UnprocessableError
from app.models import Conversation, FacebookPage, InstagramConnection, InstagramToken, Message
from app.models.enums import IgConnectionStatus
from app.services import audit
from app.services.common import utcnow
from app.services.demo_policy import ensure_provider_writes_allowed, provider_writes
from app.services.facebook import connections as fb_conn
from app.services.facebook.provider import FacebookError
from app.services.instagram.crypto import TokenCipher, TokenDecryptError
from app.services.instagram.provider import ProviderError

from .window import reply_window

FB_PAGE_SCOPES = ("pages_messaging",)
IG_DM_SCOPES = ("instagram_business_manage_messages", "instagram_manage_messages")
MAX_TEXT = {"facebook": 2000, "instagram": 1000}
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
ORIGINS = ("staff", "ai_draft")


class MessagingRefused(ConflictError):
    code = "messaging_refused"

    def __init__(self, reason: str, message: str, **details: Any) -> None:
        super().__init__(message, details={"reason": reason, **details})


DISABLED_MESSAGE = ("Messaging is switched off on this server (MESSAGING_ENABLED=false): NADIA does not store or send "
                    "messages. An administrator can enable it after Meta's App Review.")


def ensure_enabled(settings: Settings) -> None:
    if not settings.messaging_enabled:
        raise MessagingRefused("messaging_disabled", DISABLED_MESSAGE)


def _validate(conversation: Conversation, text: str, key: str, origin: str) -> str:
    body = (text or "").strip()
    limit = MAX_TEXT.get(conversation.platform, 1000)
    if not body or len(body) > limit:
        raise UnprocessableError(f"Write a reply of 1 to {limit} characters.", details={"field": "text"})
    if not KEY_PATTERN.match(key or ""):
        raise UnprocessableError("A unique idempotency key (8–80 letters, digits, - or _) is required.", details={"field": "idempotencyKey"})
    if origin not in ORIGINS:
        raise UnprocessableError("Unknown message origin.", details={"field": "origin"})
    return body


def _existing(db: Session, conversation: Conversation, key: str) -> Message | None:
    row = db.scalar(select(Message).where(Message.workspace_id == conversation.workspace_id, Message.idempotency_key == key))
    if row is not None and row.conversation_id != conversation.id:
        raise UnprocessableError("This idempotency key was already used for another conversation.", details={"field": "idempotencyKey"})
    return row


class _Target:
    """The connection a reply goes out through, with its decrypted token (resolved only after every other check)."""

    def __init__(self, platform: str, row: FacebookPage | InstagramConnection, token: str) -> None:
        self.platform, self.row, self.token = platform, row, token


def _unusable(reason: str, message: str) -> MessagingRefused:
    return MessagingRefused("credential_unusable", message, credential=reason)


def _resolve(db: Session, cipher: TokenCipher, conversation: Conversation) -> _Target:
    if conversation.platform == "facebook":
        page = db.get(FacebookPage, conversation.account_ref)
        if page is None or page.status not in fb_conn.ACTIVE_STATUSES or page.page_id != conversation.account_external_id:
            raise _unusable("connection_unavailable", "The Facebook Page is not connected. Reconnect it in Settings.")
        if not set(FB_PAGE_SCOPES) <= set(page.granted_scopes or []):
            raise _unusable("scope_missing", "The Page was connected without the pages_messaging permission. Reconnect it with that "
                                             "permission (needs Meta's App Review).")
        try:
            token = fb_conn.page_token(cipher, page)
        except TokenDecryptError:
            raise _unusable("token_unreadable", "The Page's token cannot be used. Reconnect the Page.") from None
        return _Target("facebook", page, token)
    connection = db.get(InstagramConnection, conversation.account_ref)
    if connection is None or connection.status != IgConnectionStatus.connected or connection.ig_user_id != conversation.account_external_id:
        raise _unusable("connection_unavailable", "The Instagram account is not connected. Reconnect it in Settings.")
    if connection.auth_mode == "unified":
        raise _unusable("unsupported_setup", "Replies are supported for Instagram accounts connected with Instagram Login only.")
    if not set(IG_DM_SCOPES) & set(connection.granted_scopes or []):
        raise _unusable("scope_missing", "The Instagram account was connected without the messaging permission. Reconnect it with "
                                         "instagram_business_manage_messages (needs Meta's App Review).")
    row = db.get(InstagramToken, connection.id)
    if row is None or (row.expires_at is not None and row.expires_at <= utcnow()):
        raise _unusable("token_expired", "The Instagram access token expired. Reconnect the account.")
    try:
        token = cipher.decrypt(row.ciphertext, row.key_version)
    except TokenDecryptError:
        raise _unusable("token_unreadable", "The stored Instagram token cannot be read. Reconnect the account.") from None
    return _Target("instagram", connection, token)


def _audit(db: Session, message: Message, conversation: Conversation, outcome: str) -> None:
    audit.record_user_change(
        db, category="leads", kind="Message Reply", icon="send", title=f"Message reply {outcome}",
        summary=f"Reply to a {conversation.platform} conversation: {outcome}.", target_label="Inbox",
        target_to=f"/messages?conversation={conversation.id}", module="messages",
        payload={"messageId": message.id, "conversationId": conversation.id, "platform": conversation.platform, "status": message.status,
                 "origin": message.origin, "tag": message.message_tag, "failureCode": message.failure_code},
        narrative_suffix="Sent to Meta only when the status is sent; the text is kept in NADIA's messages table, not in the audit.",
    )


def send_reply(db: Session, settings: Settings, cipher: Callable[[], TokenCipher], conversation: Conversation, *, text: str,
               idempotency_key: str, member_id: str, origin: str = "staff", facebook_client: Callable[[], Any],
               instagram_client: Callable[[], Any]) -> Message:
    body = _validate(conversation, text, idempotency_key, origin)
    if (existing := _existing(db, conversation, idempotency_key)) is not None:
        return existing  # the same request again (double click, retry): nothing is sent twice
    ensure_enabled(settings)
    operation = f"{conversation.platform}.send_message"
    ensure_provider_writes_allowed(db, conversation.workspace_id, operation)
    now = utcnow()
    window = reply_window(conversation, settings, now)
    if not window.open:
        text_reason = ("The customer has not written yet: a business cannot start a conversation." if window.reason == "no_customer_message"
                       else "Meta's reply window has closed: the customer must write again before you can reply.")
        raise MessagingRefused(window.reason or "outside_window", text_reason,
                               windowEndsAt=window.ends_at.isoformat() if window.ends_at else None)
    try:
        target = _resolve(db, cipher(), conversation)
        client = (facebook_client if target.platform == "facebook" else instagram_client)()
    except RuntimeError:  # token key or Meta app not configured on this server
        raise _unusable("integration_not_configured", "The Meta integration is not configured on this server.") from None

    message = Message(id=f"msg_{secrets.token_hex(8)}", workspace_id=conversation.workspace_id, conversation_id=conversation.id,
                      platform=conversation.platform, direction="outbound", origin=origin, text=body, status="sending", sent_at=now,
                      idempotency_key=idempotency_key, sent_by_member_id=member_id, message_tag=window.tag)
    db.add(message)
    try:
        db.commit()  # durable before Meta is called: a crash after the call can never lead to a second send
    except IntegrityError:
        db.rollback()
        client.close()
        existing = _existing(db, conversation, idempotency_key)
        if existing is None:
            raise
        return existing
    try:
        with provider_writes(db, conversation.workspace_id, operation):
            if target.platform == "facebook":
                mid = client.send_message(target.token, conversation.account_external_id, conversation.participant_id, body, tag=window.tag)
            else:
                mid = client.use_flow(target.row.auth_mode).send_message(target.token, conversation.account_external_id,
                                                                         conversation.participant_id, body)
    except (FacebookError, ProviderError) as exc:
        message.status = "unknown" if exc.kind == "unavailable" else "failed"
        message.failure_code = exc.kind
        message.failure_message = exc.safe_message
        if exc.kind == "token_invalid":
            if target.platform == "facebook":
                fb_conn.mark_expired(target.row)
            else:
                from app.services.instagram.connections import mark_needs_reauth

                mark_needs_reauth(target.row, "token_invalid", exc.safe_message)
    else:
        message.status, message.provider_message_id = "sent", mid
        conversation.last_message_at = now
        conversation.unread_count = 0
    finally:
        client.close()
    _audit(db, message, conversation, message.status)
    db.flush()
    return message
