"""Tool registry: the only way an agent changes anything.

Each tool has a name, a risk level, the workspace permission a person needs to approve it, ``dry_run`` (what would
happen, no side effects), ``run`` (do it; returns a JSON result, optionally with an ``undo`` record) and an optional
``undo``. ``requires_approval=True`` tools are never auto-executed, whatever the agent's autonomy level — messages to
people and money changes are registered that way in later phases.

Phase 0 registers ``notify`` (in-app notification + email to Owners/Admins when SMTP is configured).
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete

from app.models import Notification
from app.services.common import IST
from app.services.notifications import NotifyResult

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
    # DEMO-2: the tool changes something at Meta (post, reply, hide, ad status / budget, …). The runner refuses it in a
    # demonstration workspace (its dry run stays available as the simulation) and runs it inside a live workspace's
    # provider-write scope; undo is guarded the same way.
    provider_mutation: bool = False
    # The tool commits its own durable records (the advertising operation journal records an intent before sending to
    # Meta), so the runner does not wrap it in a savepoint that its commit would close.
    manages_transaction: bool = False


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
# Who receives an agent notification is decided here, from the category, never by the agent's payload (or AI text).
CATEGORY_AUDIENCE = {"account": "accounts:manage", "campaigns": "ads:manage", "leads": "ads:leads", "content": "write", "ai": "write",
                     "reports": "read"}
# An agent alert about the same problem as a core event uses the core event's key, so a member gets it once (see
# ops_watchdog). Any other key is the agent's own: ``agent:<action id>:<event type>``.
_SHARED_KEY = re.compile(r"^(reauth|token-expiring|permission-lost|sync-failed|ads-sync-failed):[A-Za-z0-9_.:\-]{1,180}$")


def agent_notify(ctx: AgentContext, *, event_type: str, category: str, title: str, body: str, severity: str = "standard",
                 href: str | None = None, action_label: str | None = None, icon: str | None = None, source: str = "NADIA agent",
                 meta: list[dict[str, Any]] | None = None, event_key: str | None = None, member_ids: list[str] | None = None,
                 permission: str | None = None, email: bool = True) -> NotifyResult:
    """Every agent notification goes through the core service (P2-2): per-member rows, the members' preferences, the
    e-mail switch + SMTP + each member's own opt-in, sanitised text, internal links, the action's workspace only."""
    from app.core.tenancy import active_workspace, bind_workspace
    from app.services.notifications import Event, notify

    bound = active_workspace(ctx.db)
    if bound is None:
        bind_workspace(ctx.db, ctx.workspace_id)
    elif bound != ctx.workspace_id:
        raise ToolError("This action belongs to another workspace.")
    key = event_key if event_key and _SHARED_KEY.match(event_key) else f"agent:{ctx.action_id or secrets.token_hex(8)}:{event_type}"
    event = Event(event_type=event_type, key=key, category=category, title=title, body=body, severity=severity, href=href,
                  action_label=action_label, icon=icon, source=source,
                  meta=tuple((str(m.get("label", "")), str(m.get("value", ""))) for m in (meta or []) if isinstance(m, dict)))
    if member_ids is not None:
        result = notify(ctx.db, event, member_ids=member_ids, settings=ctx.settings, now=ctx.now, email=email)
    else:
        audience = permission or CATEGORY_AUDIENCE.get(category, "settings:manage")  # set by tool code, never by payload
        result = notify(ctx.db, event, permission=audience, settings=ctx.settings, now=ctx.now, email=email)
    if result.error:
        raise ToolError(f"The notification could not be written ({result.error}).")
    agent_key = agent_key_of(ctx)  # every agent notification records the agent that sent it (one owner per alert)
    if agent_key:
        for notification_id in result.created:
            row = ctx.db.get(Notification, notification_id)
            if row is not None:
                row.agent_key = agent_key
    return result


def email_skip_reason(ctx: AgentContext, result: NotifyResult | None, *, quiet: bool) -> str | None:
    """Why no e-mail was queued (None when at least one was). Nothing is ever reported as e-mailed here: e-mails are
    queued and the worker records whether each was really sent."""
    from app.services.notifications import email_status

    if result is not None and result.emails_queued:
        return None
    available, reason = email_status(ctx.settings)
    if not available:
        return reason
    if quiet:
        return "quiet_hours"
    return "no_opted_in_recipients"


def remove_notifications(ctx: AgentContext, undo: dict[str, Any] | None) -> int:
    """Undo: delete the notifications an action wrote (its queued e-mails go with them; sent ones cannot be recalled)."""
    undo = undo or {}
    ids = [str(i) for i in (undo.get("notificationIds") or []) if i] or ([str(undo["notificationId"])] if undo.get("notificationId") else [])
    if not ids:
        return 0
    return ctx.db.execute(delete(Notification).where(Notification.id.in_(ids))).rowcount or 0


def _notify_fields(payload: dict[str, Any]) -> dict[str, Any]:
    # Agent (and AI-assisted) text goes through the core notification sanitiser: bounded, secrets masked, internal links only.
    from app.services.notifications import clean, safe_href

    title = clean(payload.get("title"), 300)
    body = clean(payload.get("body"), 4000)
    if not title or not body:
        raise ToolError("A notification needs a title and a message.")
    severity = payload.get("severity") if payload.get("severity") in SEVERITY_TONE else "standard"
    category = payload.get("category") if payload.get("category") in NOTIFY_CATEGORIES else "account"
    meta = [{"label": clean(m["label"], 60), "value": clean(m.get("value", ""), 200)}
            for m in payload.get("meta") or [] if isinstance(m, dict) and m.get("label")][:8]
    return {"title": title, "body": body, "severity": severity, "category": category,
            "href": safe_href(payload.get("href")), "fixLabel": clean(payload.get("fixLabel"), 60) or None, "meta": meta}


def notify_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.notifications import email_status

    fields = _notify_fields(payload)
    quiet = in_quiet_hours(ctx.limits, ctx.now)
    available, reason = email_status(ctx.settings)
    return {"inApp": True, "title": fields["title"], "audience": CATEGORY_AUDIENCE.get(fields["category"], "settings:manage"),
            "emailSkipped": reason if not available else "quiet_hours" if quiet else None,
            "emailNote": "E-mail goes only to recipients who switched it on in their notification settings."}


def notify_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    fields = _notify_fields(payload)
    _tone, icon = SEVERITY_TONE[fields["severity"]]
    quiet = in_quiet_hours(ctx.limits, ctx.now)
    result = agent_notify(ctx, event_type="agent.alert", category=fields["category"], title=fields["title"], body=fields["body"],
                          severity=fields["severity"], href=fields["href"] or "/agents/inbox", action_label=fields["fixLabel"] or "Open",
                          icon=icon, source=str(payload.get("agentTitle") or "NADIA agent"), meta=fields["meta"],
                          event_key=payload.get("eventKey"), email=not quiet)
    ids = list(result.created)
    return {"notificationId": ids[0] if ids else None, "notificationIds": ids, "recipients": len(ids), "alreadyNotified": result.duplicates,
            "skipped": dict(result.skipped), "emailsQueued": result.emails_queued, "emailSkipped": email_skip_reason(ctx, result, quiet=quiet),
            "undo": {"notificationIds": ids}}


def notify_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    removed = remove_notifications(ctx, undo)
    return {"notificationRemoved": bool(removed), "removed": removed, "note": "Emails already sent cannot be recalled."}


register(Tool(
    name="notify", risk="low", permission="write", requires_approval=False,
    description=("In-app notification for the members the category concerns, through NADIA's notification service; e-mail only "
                 "to members who switched it on (and never during quiet hours)."),
    run=notify_run, dry_run=notify_dry_run, undo=notify_undo, editable_fields=("title", "body"),
))
