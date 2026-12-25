"""Tool registry: the only way an agent changes anything.

Each tool has a name, a risk level, the workspace permission a person needs to approve it, ``dry_run`` (what would
happen, no side effects), ``run`` (do it; returns a JSON result, optionally with an ``undo`` record) and an optional
``undo``. ``requires_approval=True`` tools are never auto-executed, whatever the agent's autonomy level — messages to
people and money changes are registered that way in later phases.

Phase 0 registers ``notify`` (in-app notification + email to Owners/Admins when SMTP is configured).
"""

from __future__ import annotations

import html
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select

from app.models import Notification, TeamMember
from app.services.common import IST

from .base import AgentContext

logger = logging.getLogger("nadia.agents.tools")

ToolFn = Callable[[AgentContext, dict[str, Any]], dict[str, Any]]
UndoFn = Callable[[AgentContext, dict[str, Any], dict[str, Any]], dict[str, Any]]


class ToolError(Exception):
    """A tool refused or failed; the message is safe to show (no secrets, no provider payloads)."""


@dataclass(frozen=True)
class Tool:
    name: str
    risk: str                      # low | medium | high
    permission: str                # workspace permission needed to approve / undo (at least "write")
    requires_approval: bool
    description: str
    run: ToolFn
    dry_run: ToolFn
    undo: UndoFn | None = None
    # Payload fields a person may edit in the inbox before approving (others are fixed).
    editable_fields: tuple[str, ...] = ()
    # compliance_guard: payload fields this tool posts or sends (checked by the runner before execution) and the
    # channel they go to ("public_reply" | "post" | "ad" | "message" | "email").
    content_fields: tuple[str, ...] = ()
    content_channel: str = "public_reply"


_REGISTRY: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    _REGISTRY[tool.name] = tool
    return tool


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


def get_tool(name: str) -> Tool:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise ToolError(f"Unknown tool: {name}") from None


def has_tool(name: str) -> bool:
    return name in _REGISTRY


def all_tools() -> list[Tool]:
    return list(_REGISTRY.values())


# --------------------------------------------------------------------------------------------- quiet hours
def _minutes(hhmm: str) -> int:
    hour, _, minute = hhmm.partition(":")
    return int(hour) * 60 + int(minute or 0)


def agent_key_of(ctx: AgentContext) -> str | None:
    """The key of the agent whose action is running (stored on the notifications its tools create)."""
    key = getattr(ctx.agent, "key", None)
    return str(key) if key else None


def in_quiet_hours(limits: dict[str, Any] | None, now: datetime) -> bool:
    """``limits["quiet_hours"] = {"start": "22:00", "end": "07:00"}`` in IST; the window may wrap midnight."""
    quiet = (limits or {}).get("quiet_hours")
    if not quiet or not quiet.get("start") or not quiet.get("end"):
        return False
    try:
        start, end = _minutes(quiet["start"]), _minutes(quiet["end"])
    except (TypeError, ValueError):
        return False
    local = now.astimezone(IST)
    current = local.hour * 60 + local.minute
    if start == end:
        return False
    return start <= current < end if start < end else (current >= start or current < end)


# -------------------------------------------------------------------------------------------------- notify
SEVERITY_TONE = {"urgent": ("amber", "error"), "high": ("amber", "warning"), "standard": ("slate", "info")}
NOTIFY_CATEGORIES = ("campaigns", "leads", "content", "account", "ai", "reports")


def _notify_fields(payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("body") or "").strip()
    if not title or not body:
        raise ToolError("A notification needs a title and a message.")
    severity = payload.get("severity") if payload.get("severity") in SEVERITY_TONE else "standard"
    category = payload.get("category") if payload.get("category") in NOTIFY_CATEGORIES else "account"
    return {"title": title[:300], "body": body[:4000], "severity": severity, "category": category,
            "href": payload.get("href") or None, "fixLabel": payload.get("fixLabel") or None,
            "meta": [m for m in payload.get("meta") or [] if isinstance(m, dict) and m.get("label")][:8]}


def _recipients(ctx: AgentContext) -> list[str]:
    rows = ctx.db.scalars(select(TeamMember).where(TeamMember.access.in_(("Owner", "Admin")), TeamMember.status == "active"))
    return sorted({m.email for m in rows if m.email})


def notify_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    fields = _notify_fields(payload)
    quiet = in_quiet_hours(ctx.limits, ctx.now)
    emails = _recipients(ctx) if ctx.settings.smtp_configured and not quiet else []
    return {"inApp": True, "title": fields["title"], "emailRecipients": len(emails),
            "emailSkipped": None if emails else ("quiet_hours" if quiet else "smtp_not_configured" if not ctx.settings.smtp_configured else "no_recipients")}


def notify_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.mailer import send_email

    fields = _notify_fields(payload)
    tone, icon = SEVERITY_TONE[fields["severity"]]
    local = ctx.now.astimezone(IST)
    agent_title = payload.get("agentTitle") or "NADIA agent"
    notification = Notification(
        id=f"ntf_agent_{secrets.token_hex(8)}", workspace_id=ctx.workspace_id, category=fields["category"], priority=fields["severity"],
        title=fields["title"], body=fields["body"], time_label="Just now", timestamp_label=local.strftime("%b %d, %Y • %H:%M IST"),
        group="today", read=False, href=fields["href"], icon=icon, tone=tone,
        badge={"label": agent_title, "tone": tone, "dot": fields["severity"] != "standard"},
        tags=[{"label": f"Agent: {agent_title}"}],
        primary_action={"label": fields["fixLabel"] or "Open", "href": fields["href"] or "/agents/inbox"},
        secondary_action={"label": "Dismiss", "kind": "dismiss"},
        meta=[{"label": str(m["label"]), "value": str(m.get("value", ""))} for m in fields["meta"]],
        # Newest first among notifications ordered by position.
        position=-(int(ctx.now.timestamp()) % 2_000_000_000), agent_key=agent_key_of(ctx),
    )
    ctx.db.add(notification)
    ctx.db.flush()

    emailed, skipped = 0, None
    if not ctx.settings.smtp_configured:
        skipped = "smtp_not_configured"
    elif in_quiet_hours(ctx.limits, ctx.now):
        skipped = "quiet_hours"
    else:
        recipients = _recipients(ctx)
        link = f"{ctx.settings.frontend_url.rstrip('/')}{fields['href'] or '/agents/inbox'}"
        text = f"{fields['body']}\n\n{fields['fixLabel'] or 'Open NADIA'}: {link}\n\nSent by the NADIA {agent_title} agent."
        body = (f'<p style="font-family:Arial,sans-serif;font-size:14px">{html.escape(fields["body"])}</p>'
                f'<p><a href="{html.escape(link, quote=True)}">{html.escape(fields["fixLabel"] or "Open NADIA")}</a></p>')
        for to in recipients:
            if send_email(ctx.settings, to=to, subject=f"[NADIA] {fields['title']}", text=text, html_body=body):
                emailed += 1
        if not recipients:
            skipped = "no_recipients"
    return {"notificationId": notification.id, "emailed": emailed, "emailSkipped": skipped,
            "undo": {"notificationId": notification.id}}


def notify_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    notification_id = (undo or {}).get("notificationId")
    removed = 0
    if notification_id:
        removed = ctx.db.execute(delete(Notification).where(Notification.id == notification_id)).rowcount or 0
    return {"notificationRemoved": bool(removed), "note": "Emails already sent cannot be recalled."}


register(Tool(
    name="notify", risk="low", permission="write", requires_approval=False,
    description="In-app notification, plus an email to Owners and Admins when SMTP is configured (not during quiet hours).",
    run=notify_run, dry_run=notify_dry_run, undo=notify_undo, editable_fields=("title", "body"),
))
