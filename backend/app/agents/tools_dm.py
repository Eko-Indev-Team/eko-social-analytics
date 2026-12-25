"""DM tools (owner: ``dm_responder``, docs/AGENTS_PLAN.md §2b phase 3).

* ``send_dm_reply`` — one reply in an Instagram or Messenger conversation, sent through the account that received the
  message (Instagram: ``POST /{ig-user-id}/messages``; Messenger: ``POST /{page-id}/messages`` with
  ``messaging_type=RESPONSE``). It ALWAYS needs approval (a message to a person). Before sending it checks again that
  the account still has the messaging permission (``instagram_business_manage_messages`` / ``instagram_manage_messages``
  or ``pages_messaging``) and that the person wrote within the last 24 hours (Meta's standard messaging window); the
  reply is stored as an outbound ``DirectMessage``. No undo: a sent message cannot be taken back.

Tests replace ``SENDER["send"]``; no Graph call is ever made in tests.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.models import DirectMessage, FacebookPage, InstagramConnection
from app.models.enums import IgConnectionStatus

from .base import AgentContext
from .sources import IG_DM_SCOPES
from .tools import Tool, ToolError, register

WINDOW_HOURS = 24
FB_DM_SCOPE = "pages_messaging"
MAX_DM_CHARS = 1000


def ig_dm_connection(db: Any, account_id: str) -> InstagramConnection | None:
    """The connected Instagram account with this id that may send DMs, else None."""
    return db.scalar(select(InstagramConnection).where(
        InstagramConnection.ig_user_id == account_id, InstagramConnection.status == IgConnectionStatus.connected).limit(1))


def fb_dm_page(db: Any, account_id: str) -> FacebookPage | None:
    return db.scalar(select(FacebookPage).where(FacebookPage.page_id == account_id, FacebookPage.status == "connected").limit(1))


def missing_permission(db: Any, platform: str, account_id: str) -> str | None:
    """The Meta permission this account still lacks to send DMs (None = it may send)."""
    if platform == "instagram":
        conn = ig_dm_connection(db, account_id)
        return None if conn is not None and set(conn.granted_scopes or []) & set(IG_DM_SCOPES) else "instagram_manage_messages"
    page = fb_dm_page(db, account_id)
    return None if page is not None and FB_DM_SCOPE in set(page.granted_scopes or []) else FB_DM_SCOPE


def last_inbound(db: Any, platform: str, thread_id: str) -> datetime | None:
    return db.scalar(select(DirectMessage.sent_at).where(DirectMessage.platform == platform, DirectMessage.thread_id == thread_id,
                                                         DirectMessage.direction == "in").order_by(DirectMessage.sent_at.desc()).limit(1))


def _send(ctx: AgentContext, platform: str, account_id: str, thread_id: str, text: str) -> str | None:
    """The Graph call. Replaced in tests; only ever reached from an approved action."""
    if platform == "instagram":
        from app.models import InstagramToken
        from app.services.instagram.crypto import TokenCipher
        from app.services.instagram.provider import InstagramClient, ProviderError

        conn = ig_dm_connection(ctx.db, account_id)
        token_row = ctx.db.get(InstagramToken, conn.id) if conn is not None else None
        if conn is None or token_row is None:
            raise ToolError("not_configured: no Instagram token is stored for this account. Reconnect it.")
        try:
            token = TokenCipher.from_settings(ctx.settings).decrypt(token_row.ciphertext, token_row.key_version)
        except Exception:  # noqa: BLE001 — never leak key material
            raise ToolError("not_configured: the stored Instagram token cannot be read. Reconnect the account.") from None
        try:
            client = InstagramClient(ctx.settings).use_flow(conn.auth_mode)
        except RuntimeError:
            raise ToolError("not_configured: the Instagram integration is not configured on the server.") from None
        try:
            body = client._graph_post(f"{conn.ig_user_id}/messages", token,  # noqa: SLF001 — same client, POST plumbing
                                      {"recipient": json.dumps({"id": thread_id}), "message": json.dumps({"text": text})}, retry=False)
        except ProviderError as exc:
            raise ToolError(f"Instagram refused the message: {exc.safe_message}") from None
        finally:
            client.close()
        return body.get("message_id") if isinstance(body, dict) else None
    from app.services.facebook.connections import TokenDecryptError, page_token
    from app.services.instagram.crypto import TokenCipher

    from .tools_content import FACEBOOK_CLIENT_FACTORY

    page = fb_dm_page(ctx.db, account_id)
    if page is None:
        raise ToolError("not_configured: the Facebook Page is not connected.")
    try:
        token = page_token(TokenCipher.from_settings(ctx.settings), page)
    except TokenDecryptError:
        raise ToolError("not_configured: the Page token cannot be read. Reconnect the Page.") from None
    client = FACEBOOK_CLIENT_FACTORY(ctx.settings)
    try:
        body = client._post(f"{page.page_id}/messages", token,  # noqa: SLF001 — same client, POST plumbing
                            {"recipient": json.dumps({"id": thread_id}), "messaging_type": "RESPONSE", "message": json.dumps({"text": text})})
    except Exception as exc:  # noqa: BLE001 — FacebookError and friends; the message is safe (no token)
        raise ToolError(f"Facebook refused the message: {getattr(exc, 'safe_message', None) or type(exc).__name__}") from None
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()
    return (body.get("message_id") or body.get("id")) if isinstance(body, dict) else None


SENDER = {"send": _send}


def _checks(ctx: AgentContext, payload: dict[str, Any]) -> tuple[str, str, str, str]:
    platform = str(payload.get("platform") or "")
    account_id, thread_id = str(payload.get("accountId") or ""), str(payload.get("threadId") or "")
    text = " ".join(str(payload.get("text") or "").split()) if "\n" not in str(payload.get("text") or "") else str(payload.get("text")).strip()
    if platform not in ("instagram", "facebook") or not account_id or not thread_id:
        raise ToolError("The action does not name the conversation (platform, account and thread).")
    if not text:
        raise ToolError("The reply is empty.")
    if len(text) > MAX_DM_CHARS:
        raise ToolError(f"A reply is at most {MAX_DM_CHARS} characters.")
    missing = missing_permission(ctx.db, platform, account_id)
    if missing:
        raise ToolError(f"not_configured: waiting for Meta permission {missing}; nothing was sent.")
    last = last_inbound(ctx.db, platform, thread_id)
    if last is None or ctx.now - last > timedelta(hours=WINDOW_HOURS):
        raise ToolError("The 24-hour reply window has closed (Meta only allows a reply within 24 hours of the person's last message).")
    return platform, account_id, thread_id, text


def dm_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    platform, _account, thread_id, text = _checks(ctx, payload)
    return {"wouldSend": True, "platform": platform, "threadKey": f"{platform}:{thread_id}", "characters": len(text)}


def dm_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    platform, account_id, thread_id, text = _checks(ctx, payload)
    message_id = SENDER["send"](ctx, platform, account_id, thread_id, text)
    mid = str(message_id or f"nadia_{secrets.token_hex(8)}")[:128]
    if ctx.db.scalar(select(DirectMessage.id).where(DirectMessage.platform == platform, DirectMessage.mid == mid)) is None:
        ctx.db.add(DirectMessage(id=f"dm_{secrets.token_hex(10)}", platform=platform, account_id=account_id, thread_id=thread_id,
                                 mid=mid, direction="out", text=text[:2000], has_attachments=False, sent_at=ctx.now))
        ctx.db.flush()
    return {"sent": True, "messageId": message_id, "platform": platform, "threadKey": f"{platform}:{thread_id}"}


register(Tool(
    name="send_dm_reply", risk="medium", permission="write", requires_approval=True,
    description=("Reply in an Instagram or Messenger conversation within Meta's 24-hour window. Needs instagram_manage_messages or "
                 "pages_messaging. Always needs approval; a sent message cannot be undone."),
    run=dm_run, dry_run=dm_dry_run, editable_fields=("text",), content_fields=("text",), content_channel="message",
))
