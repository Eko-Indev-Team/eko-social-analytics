"""Lead tools for ``lead_followup`` (Team A, Phase 1).

* ``create_call_task`` — an internal task for the team (low risk). NADIA has no tasks table, so a task is: a dated line
  in the Instagram lead's ``notes`` (ad leads have no notes column) + an in-app notification naming the assignee + an
  email to the assignee when SMTP is configured (not in quiet hours). The done ``agent_actions`` row is the task record.
* ``send_instagram_dm`` — a message to a person, so it **always needs approval**. It is ``not_configured`` unless a
  connected Instagram account has the ``instagram_manage_messages`` / ``instagram_business_manage_messages`` permission
  and the lead has an Instagram-scoped recipient id. It never sends in quiet hours. Cannot be undone.
* ``assign_lead`` — hands the lead to a caller (team member): note on Instagram leads + notification (+ email).
* ``mark_handover`` — "export ready": Instagram leads move to status ``qualified`` (when new/contacted) with a note.

Lead keys are the unified ids: ``ig:<leads.id>`` or ``ad:<ads_leads.meta_lead_id>``. Payloads never hold a phone
number (actions are readable by every Member; ad-lead PII needs ``ads:leads``), only the lead link.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select

from app.models import AdsLead, InstagramConnection, Lead, TeamMember
from app.models.enums import IgConnectionStatus, LeadStatus
from app.services.common import IST

from .base import AgentContext
from .sources import IG_DM_SCOPES
from .tools import Tool, ToolError, agent_notify, email_skip_reason, in_quiet_hours, register, remove_notifications

logger = logging.getLogger("nadia.agents.tools_leads")


# ------------------------------------------------------------------------------------------------ helpers
def split_lead_key(key: str | None) -> tuple[str, str]:
    kind, _, raw = str(key or "").partition(":")
    if kind not in ("ig", "ad") or not raw:
        raise ToolError("This action has no valid lead.")
    return kind, raw


def lead_href(key: str) -> str:
    return f"/leads?lead={key}"


def _lead_row(ctx: AgentContext, key: str) -> Lead | AdsLead:
    kind, raw = split_lead_key(key)
    row = ctx.db.get(Lead, raw) if kind == "ig" else ctx.db.scalar(select(AdsLead).where(AdsLead.meta_lead_id == raw))
    if row is None:
        raise ToolError("The lead no longer exists.")
    return row


def _note_line(ctx: AgentContext, text: str) -> str:
    return f"[{ctx.now.astimezone(IST).strftime('%d %b %Y %H:%M')} NADIA agent] {text}"


def _append_note(row: Lead | AdsLead, line: str) -> bool:
    if not isinstance(row, Lead):
        return False
    row.notes = f"{row.notes.rstrip()}\n{line}" if row.notes else line
    return True


def _remove_note(ctx: AgentContext, key: str, line: str | None) -> bool:
    if not line:
        return False
    try:
        row = _lead_row(ctx, key)
    except ToolError:
        return False
    if not isinstance(row, Lead) or not row.notes or line not in row.notes:
        return False
    row.notes = "\n".join(part for part in row.notes.split("\n") if part != line).strip() or None
    return True


def _member(ctx: AgentContext, member_id: str | None) -> TeamMember | None:
    if not member_id:
        return None
    member = ctx.db.get(TeamMember, member_id)
    return member if member is not None and getattr(member.status, "value", member.status) == "active" else None


def _notify(ctx: AgentContext, *, title: str, body: str, href: str, assignee: TeamMember | None, label: str) -> tuple[list[str], int, str | None]:
    """In-app notification for the assignee (or, with no assignee, the members with lead access) through the core
    notification service; e-mail only if the recipient switched it on, never during quiet hours.
    Returns (notification ids, e-mails queued, why no e-mail was queued)."""
    quiet = in_quiet_hours(ctx.limits, ctx.now)
    result = agent_notify(ctx, event_type="agent.lead_task", category="leads", title=title, body=body, href=href, action_label=label,
                          icon="call", source="Lead follow-up", meta=[{"label": "Assigned to", "value": assignee.name}] if assignee else None,
                          member_ids=[assignee.id] if assignee else None, email=not quiet)
    return list(result.created), result.emails_queued, email_skip_reason(ctx, result, quiet=quiet)


def _drop_notification(ctx: AgentContext, undo: dict[str, Any]) -> bool:
    return bool(remove_notifications(ctx, undo))


def _text(payload: dict[str, Any], field: str, *, required: bool = True, limit: int = 2000) -> str:
    value = str(payload.get(field) or "").strip()
    if required and not value:
        raise ToolError(f"The {field} is empty.")
    return value[:limit]


# ------------------------------------------------------------------------------------------ create_call_task
def call_task_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    key = payload.get("leadKey")
    row = _lead_row(ctx, key)
    assignee = _member(ctx, payload.get("assigneeId"))
    return {"leadKey": key, "note": isinstance(row, Lead), "inApp": True, "assignee": assignee.name if assignee else None}


def call_task_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    key = payload.get("leadKey")
    title, body = _text(payload, "title", limit=300), _text(payload, "body")
    row = _lead_row(ctx, key)
    assignee = _member(ctx, payload.get("assigneeId"))
    line = _note_line(ctx, f"Call task: {title} — {body}".replace("\n", " "))
    noted = _append_note(row, line)
    ids, queued, skipped = _notify(ctx, title=f"Call task: {title}", body=body, href=lead_href(key), assignee=assignee, label="Open lead")
    ctx.db.flush()
    return {"leadKey": key, "noted": noted, "notificationId": ids[0] if ids else None, "notificationIds": ids,
            "assigneeId": assignee.id if assignee else None, "emailsQueued": queued, "emailSkipped": skipped,
            "undo": {"notificationIds": ids, "noteLine": line if noted else None, "leadKey": key}}


def call_task_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    undo = undo or {}
    return {"notificationRemoved": _drop_notification(ctx, undo),
            "noteRemoved": _remove_note(ctx, undo.get("leadKey") or payload.get("leadKey"), undo.get("noteLine")),
            "note": "Emails already sent cannot be recalled."}


# ------------------------------------------------------------------------------------------ send_instagram_dm
def dm_connection(ctx: AgentContext) -> InstagramConnection | None:
    for conn in ctx.db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected)
                               .order_by(InstagramConnection.id)):
        if set(conn.granted_scopes or []) & set(IG_DM_SCOPES):
            return conn
    return None


def _send_dm(ctx: AgentContext, connection: InstagramConnection, recipient_id: str, text: str) -> str | None:
    """Instagram messaging API (``POST /{ig-user-id}/messages``). Replaced in tests; never called without approval."""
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
                                  {"recipient": json.dumps({"id": recipient_id}), "message": json.dumps({"text": text})}, retry=False)
    except ProviderError as exc:
        raise ToolError(f"Instagram refused the message: {exc.safe_message}") from None
    finally:
        client.close()
    return body.get("message_id") if isinstance(body, dict) else None


def _dm_checks(ctx: AgentContext, payload: dict[str, Any]) -> tuple[InstagramConnection, str, str]:
    key = payload.get("leadKey")
    kind, _raw = split_lead_key(key)
    if kind != "ig":
        raise ToolError("Instagram DMs are only for Instagram leads.")
    connection = dm_connection(ctx)
    if connection is None:
        raise ToolError("not_configured: no connected Instagram account has the instagram_manage_messages permission.")
    recipient = str(payload.get("recipientId") or "").strip()
    if not recipient:
        raise ToolError("not_configured: NADIA has no Instagram-scoped recipient id for this lead, so a DM cannot be addressed.")
    if in_quiet_hours(ctx.limits, ctx.now):
        raise ToolError("Quiet hours: no messages are sent now. Approve again after the quiet window.")
    _dm_messaging_gate(ctx, connection, recipient)
    return connection, recipient, _text(payload, "body", limit=1000)


def _dm_messaging_gate(ctx: AgentContext, connection: InstagramConnection, recipient: str) -> None:
    """Batch 8 (P1-1): an approved agent DM obeys the same server rules as a reply typed in the inbox — MESSAGING_ENABLED
    must be on and the customer must have written within Meta's 24-hour window (a business cannot start a conversation)."""
    from app.models import Conversation
    from app.services.messaging.window import reply_window

    if not ctx.settings.messaging_enabled:
        raise ToolError("messaging_disabled: MESSAGING_ENABLED is off on this server, so no Instagram DM is sent.")
    conversation = ctx.db.scalar(select(Conversation).where(
        Conversation.platform == "instagram", Conversation.account_external_id == connection.ig_user_id,
        Conversation.participant_id == recipient))
    if conversation is None:
        raise ToolError("no_customer_message: this person has not written to the account in the inbox, so a DM cannot start "
                        "the conversation.")
    window = reply_window(conversation, ctx.settings, ctx.now)
    if not window.open:
        raise ToolError(f"{window.reason}: Meta's reply window for this conversation has closed.")


def dm_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        connection, _recipient, text = _dm_checks(ctx, payload)
    except ToolError as exc:
        return {"wouldSend": False, "reason": str(exc)}
    return {"wouldSend": True, "from": f"@{connection.username}", "characters": len(text)}


def dm_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    connection, recipient, text = _dm_checks(ctx, payload)
    _lead_row(ctx, payload.get("leadKey"))
    message_id = _send_dm(ctx, connection, recipient, text)
    return {"sent": True, "messageId": message_id, "from": f"@{connection.username}", "leadKey": payload.get("leadKey")}


# ------------------------------------------------------------------------------------------------ assign_lead
def assign_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    _lead_row(ctx, payload.get("leadKey"))
    member = _member(ctx, payload.get("assigneeId"))
    return {"assignee": member.name if member else None, "ok": member is not None}


def assign_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    key = payload.get("leadKey")
    row = _lead_row(ctx, key)
    member = _member(ctx, payload.get("assigneeId"))
    if member is None:
        raise ToolError("The caller is not an active team member any more. Update the caller list in the agent settings.")
    line = _note_line(ctx, f"Assigned to {member.name} for the hand-over call.")
    noted = _append_note(row, line)
    body = str(payload.get("body") or f"A qualified lead was assigned to you ({member.name}). Call them and complete the hand-over.")
    ids, queued, skipped = _notify(ctx, title=str(payload.get("title") or "Lead assigned to you"), body=body, href=lead_href(key),
                                   assignee=member, label="Open lead")
    ctx.db.flush()
    return {"leadKey": key, "assigneeId": member.id, "assigneeName": member.name, "noted": noted, "notificationId": ids[0] if ids else None,
            "notificationIds": ids, "emailsQueued": queued, "emailSkipped": skipped,
            "undo": {"notificationIds": ids, "noteLine": line if noted else None, "leadKey": key}}


def assign_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    undo = undo or {}
    return {"notificationRemoved": _drop_notification(ctx, undo),
            "noteRemoved": _remove_note(ctx, undo.get("leadKey") or payload.get("leadKey"), undo.get("noteLine")),
            "note": "The lead is no longer assigned (the agent may propose a new caller on its next run)."}


# ---------------------------------------------------------------------------------------------- mark_handover
def handover_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    row = _lead_row(ctx, payload.get("leadKey"))
    return {"leadKey": payload.get("leadKey"), "statusChange": isinstance(row, Lead) and getattr(row.status, "value", row.status) in ("new", "contacted")}


def handover_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    key = payload.get("leadKey")
    row = _lead_row(ctx, key)
    previous = None
    if isinstance(row, Lead):
        previous = getattr(row.status, "value", row.status)
        if previous in ("new", "contacted"):
            row.status = LeadStatus.qualified
    line = _note_line(ctx, f"Export ready: qualified ({payload.get('qualification') or 'qualified'}), handed over.")
    noted = _append_note(row, line)
    ctx.db.flush()
    return {"leadKey": key, "exportReady": True, "previousStatus": previous, "noted": noted,
            "undo": {"leadKey": key, "previousStatus": previous, "noteLine": line if noted else None}}


def handover_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    undo = undo or {}
    key = undo.get("leadKey") or payload.get("leadKey")
    restored = False
    previous = undo.get("previousStatus")
    if previous:
        try:
            row = _lead_row(ctx, key)
        except ToolError:
            row = None
        if isinstance(row, Lead) and getattr(row.status, "value", row.status) == "qualified" and previous != "qualified":
            row.status = LeadStatus(previous)
            restored = True
    return {"statusRestored": restored, "noteRemoved": _remove_note(ctx, key, undo.get("noteLine"))}


# ------------------------------------------------------------------------------------------------ register
register(Tool(
    name="create_call_task", risk="low", permission="write", requires_approval=False,
    description="Internal call task for the team: a note on the lead (Instagram leads), an in-app notification and an email to the assignee.",
    run=call_task_run, dry_run=call_task_dry_run, undo=call_task_undo, editable_fields=("title", "body"),
))
register(Tool(
    name="send_instagram_dm", provider_mutation=True, risk="medium", permission="write", requires_approval=True,
    description="Instagram DM to the lead (needs instagram_manage_messages; always needs approval; not in quiet hours).",
    run=dm_run, dry_run=dm_dry_run, undo=None, editable_fields=("body",),
))
register(Tool(
    name="assign_lead", risk="low", permission="write", requires_approval=False,
    description="Assign a qualified lead to a caller (round-robin over the configured team members) and notify them.",
    run=assign_run, dry_run=assign_dry_run, undo=assign_undo, editable_fields=("title", "body"),
))
register(Tool(
    name="mark_handover", risk="low", permission="write", requires_approval=False,
    description="Mark a qualified lead export ready (Instagram leads move to status qualified).",
    run=handover_run, dry_run=handover_dry_run, undo=handover_undo, editable_fields=("title",),
))
