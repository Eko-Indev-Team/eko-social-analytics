"""Tools of the growth agents added on 2026-12-24 (``lead_catcher``, ``content_calendar``).

* ``send_private_reply`` — Instagram "private reply": one DM to the person who commented, addressed by the comment id
  (``POST /{ig-user-id}/messages`` with ``recipient={"comment_id": …}``; Meta docs, Instagram Platform → Private Replies).
  Meta allows it within 7 days of the comment and once per comment. ALWAYS needs approval, never in quiet hours, never twice.
* ``share_content_plan`` — shares an approved weekly content plan with the team as an in-app task. Nothing is published.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.models import AgentAction, InstagramComment, InstagramConnection
from app.models.enums import IgConnectionStatus

from .base import AgentContext
from .sources import IG_DM_SCOPES
from .tools import Tool, ToolError, in_quiet_hours, register
from .tools_content import task_run, task_undo

PRIVATE_REPLY_WINDOW = timedelta(days=7)
PRIVATE_REPLY_MAX = 1000


# ------------------------------------------------------------------------------------------ send_private_reply
def _send_private_reply(ctx: AgentContext, connection: InstagramConnection, ig_comment_id: str, text: str) -> dict[str, Any] | str | None:
    """The Graph call. Replaced in tests; only ever reached from an approved action."""
    from app.models import InstagramToken
    from app.services.instagram.crypto import TokenCipher
    from app.services.instagram.provider import InstagramClient, ProviderError

    token_row = ctx.db.get(InstagramToken, connection.id)
    if token_row is None:
        raise ToolError("not_configured: no Instagram token is stored for this account. Reconnect it.")
    try:
        token = TokenCipher.from_settings(ctx.settings).decrypt(token_row.ciphertext, token_row.key_version)
    except Exception:  # noqa: BLE001 — never leak key material
        raise ToolError("not_configured: the stored Instagram token cannot be read. Reconnect the account.") from None
    try:
        client = InstagramClient(ctx.settings).use_flow(connection.auth_mode)
    except RuntimeError:
        raise ToolError("not_configured: the Instagram integration is not configured on the server.") from None
    try:
        body = client._graph_post(f"{connection.ig_user_id}/messages", token,  # noqa: SLF001 — same client, POST plumbing
                                  {"recipient": json.dumps({"comment_id": ig_comment_id}), "message": json.dumps({"text": text})}, retry=False)
    except ProviderError as exc:
        raise ToolError(f"Instagram refused the private reply: {exc.safe_message}") from None
    finally:
        client.close()
    # recipient_id = the commenter's Instagram-scoped id: the DM thread this reply opens (it stays Lead catcher's).
    return {"message_id": body.get("message_id"), "recipient_id": body.get("recipient_id")} if isinstance(body, dict) else None


SENDER = {"send": _send_private_reply}


def can_private_reply(connection: InstagramConnection | None) -> bool:
    return bool(connection is not None and connection.status == IgConnectionStatus.connected
                and set(connection.granted_scopes or []) & set(IG_DM_SCOPES))


def _private_checks(ctx: AgentContext, payload: dict[str, Any]) -> tuple[InstagramComment, InstagramConnection, str]:
    if not ctx.settings.instagram_enabled:
        raise ToolError("not_configured: Instagram is not configured on this server.")
    comment = ctx.db.get(InstagramComment, str(payload.get("commentId") or ""))
    if comment is None:
        raise ToolError("This Instagram comment is no longer in NADIA (it may have been deleted).")
    connection = ctx.db.get(InstagramConnection, comment.connection_id)
    if not can_private_reply(connection):
        raise ToolError("not_configured: the Instagram account has no messaging permission (instagram_business_manage_messages). "
                        "Reconnect it with that permission.")
    at = comment.commented_at or comment.first_seen_at
    if at is not None and ctx.now - at > PRIVATE_REPLY_WINDOW:
        raise ToolError("Instagram allows a private reply only within 7 days of the comment; this one is older.")
    if in_quiet_hours(ctx.limits, ctx.now):
        raise ToolError("Quiet hours: no messages are sent now. Approve again after the quiet window.")
    sent = ctx.db.scalar(select(AgentAction.id).where(AgentAction.kind == "send_private_reply", AgentAction.target_id == comment.id,
                                                      AgentAction.status == "done").limit(1))
    if sent:
        raise ToolError("A private reply was already sent for this comment; Instagram allows only one.")
    text = str(payload.get("message") or "").strip()
    if not text:
        raise ToolError("The message is empty.")
    return comment, connection, text[:PRIVATE_REPLY_MAX]


def private_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        comment, connection, text = _private_checks(ctx, payload)
    except ToolError as exc:
        return {"wouldSend": False, "reason": str(exc)}
    return {"wouldSend": True, "from": f"@{connection.username}", "to": f"@{comment.username or 'unknown'}", "characters": len(text)}


def private_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    comment, connection, text = _private_checks(ctx, payload)
    sent = SENDER["send"](ctx, connection, comment.ig_comment_id, text)
    message_id, recipient = (sent.get("message_id"), sent.get("recipient_id")) if isinstance(sent, dict) else (sent, None)
    out = {"sent": True, "messageId": message_id, "from": f"@{connection.username}", "commentId": comment.id}
    if recipient:  # the DM conversation this reply opened is Lead catcher's (DM Responder leaves it alone)
        out["threadKey"] = f"instagram:{recipient}"
    return out


# ------------------------------------------------------------------------------------------ share_content_plan
def plan_text(payload: dict[str, Any]) -> str:
    lines = []
    for day in payload.get("days") or []:
        if isinstance(day, dict):
            lines.append(f"• {day.get('dayLabel', '')} {day.get('time', '')} · {day.get('platform', '')} · {day.get('theme', '')}: "
                         f"{day.get('idea', '')}".strip())
    return "\n".join(lines)


def _plan_payload(payload: dict[str, Any]) -> dict[str, Any]:
    days = [d for d in payload.get("days") or [] if isinstance(d, dict)]
    if not days:
        raise ToolError("The plan has no days.")
    return {"title": str(payload.get("title") or "Weekly content plan"), "body": (str(payload.get("summary") or "").strip() + "\n\n" + plan_text(payload)).strip(),
            "href": "/content", "category": "content", "agentTitle": payload.get("agentTitle") or "Weekly content calendar",
            "meta": [{"label": "Posts", "value": len(days)}, {"label": "Week", "value": payload.get("weekLabel", "")}]}


def plan_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    _plan_payload(payload)
    return {"inApp": True, "posts": len(payload.get("days") or []), "publishes": False}


def plan_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    return task_run(ctx, _plan_payload(payload))


register(Tool(
    name="send_private_reply", risk="medium", permission="write", requires_approval=True,
    description="Instagram private reply: one DM to the person who commented (within 7 days of the comment, once per comment; "
                "needs instagram_business_manage_messages; always needs approval; not in quiet hours).",
    run=private_run, dry_run=private_dry_run, undo=None, editable_fields=("message",),
    content_fields=("message",), content_channel="message",
))
register(Tool(
    name="share_content_plan", risk="low", permission="write", requires_approval=True,
    description="Shares the approved weekly content plan with the team as an in-app task. Nothing is published or scheduled.",
    run=plan_run, dry_run=plan_dry_run, undo=task_undo, editable_fields=("summary",),
))
