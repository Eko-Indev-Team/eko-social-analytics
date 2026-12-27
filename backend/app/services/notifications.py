"""Core notification service (P2-2): one ``notify()`` for API routes, workers, webhooks and agents alike.

What it guarantees
------------------
* **Persistent, per recipient.** ``notify()`` writes one ``notifications`` row per eligible member: their own row with
  their own read state. Rows without a recipient (seed data and notifications from before P2-2) stay shared by the
  workspace, exactly as before.
* **Private.** A personal row is visible only to its recipient: no role (Owner and Admin included) can list, count,
  read, mark or dismiss another member's notifications; for them it does not exist (404). Legacy shared rows (no
  recipient) behave as before P2-2: every member sees them, their read flag is one flag for the whole workspace
  (NTF-5), and only members with ``write`` may dismiss them. ``entity_type`` / ``entity_id`` and links are references
  only: opening them goes through the destination page and its own permission checks.
* **Workspace-bound.** It needs a session bound to a workspace (``bind_workspace``) and writes only there. Workers bind
  the workspace of the record they process before calling it; an unbound session is refused, never guessed.
* **Idempotent.** Every event carries a key. A unique index on ``(workspace, recipient, key)`` with
  ``INSERT … ON CONFLICT DO NOTHING`` makes repeats, retries and concurrent producers create one row per recipient.
* **Preferences.** A member receives an event only when the workspace has in-app notifications and the category
  switched on (Settings, ``settings:manage``) and the member has not switched the category off (their own
  preferences). ``security`` is mandatory: always delivered in-app.
* **Never breaks the business operation.** The rows are written in a SAVEPOINT of the caller's transaction: if the
  business transaction rolls back, so does its notification (no notice for something that did not happen); if writing
  the notification fails, only the savepoint is rolled back and the failure is logged.
* **Safe content.** Titles, bodies and metadata are length-bounded and passed through the log redaction rules plus
  token patterns; links must be internal paths (``/…``). Producers put no raw payloads, tokens or contact details in.

E-mail (optional channel)
-------------------------
Off unless ``NOTIFICATIONS_EMAIL_ENABLED=true`` and SMTP is configured, and only for members who switched e-mail on.
Then a ``notification_deliveries`` row (``pending``) is written with the notification; the worker's beat task
``deliver_due_emails`` claims due rows (``FOR UPDATE SKIP LOCKED``), sends, and records ``sent`` or the error class,
retrying with backoff up to ``NOTIFICATIONS_EMAIL_MAX_ATTEMPTS`` before ``failed``. Nothing is reported as sent before
the SMTP server accepted it. Everything (switch, SMTP, live workspace, active membership, current address, opt-in,
category) is checked again right before sending. Delivery is **at-least-once, not exactly-once**: a worker killed
after the SMTP server accepted a message but before ``sent`` was recorded re-sends that e-mail once the claim expires
(5 min), so a member can occasionally get a duplicate. A row that used every attempt is never claimed again.

Report e-mails (P2-3, notifications with ``entity_type = "report_run"``) may attach the run's stored figures as CSV
and/or XLSX (``reports.attachment_format``). The files are rebuilt at each attempt from the run's immutable,
digest-checked figures (``live_report_delivery.email_attachments``), so a retry carries the same bytes; the recipient
must still be one of the report's recipients; files over ``REPORT_ATTACHMENT_MAX_BYTES`` are left out (the e-mail says
so). ``notification_deliveries.attachments`` lists the files (name, size, SHA-256) only after the SMTP server accepted
the message, and ``attachment_note`` says why files were left out.

Agents use this service too (``app.agents.tools.agent_notify``): their alerts, tasks and lead hand-overs follow the
same recipients, preferences, e-mail opt-in, sanitising and workspace rules; no agent sends notification e-mail itself.
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import redact
from app.core.tenancy import CrossTenantWriteError, active_workspace, bind_workspace
from app.models import Notification, NotificationDelivery, NotificationPreference, TeamMember, Workspace, WorkspaceSettings
from app.services.common import IST, utcnow
from app.services.permissions import ROLE_PERMISSIONS

logger = logging.getLogger("nadia.notifications")

CATEGORIES = ("campaigns", "leads", "content", "account", "ai", "reports", "security", "system")
MANDATORY = frozenset({"security"})
SEVERITIES = ("urgent", "high", "standard")
STYLE = {"urgent": ("amber", "error"), "high": ("amber", "warning"), "standard": ("slate", "info")}  # tone, default icon

MAX_TITLE, MAX_BODY, MAX_META, MAX_META_LABEL, MAX_META_VALUE = 200, 1000, 8, 60, 200
_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_KEY = re.compile(r"^[A-Za-z0-9_.:\-]{1,200}$")
_SAFE_HREF = re.compile(r"^/(?!/)[A-Za-z0-9\-._~/?=&%#+]*$")
_EXTRA_SECRETS = [
    (re.compile(r"\bEAA[A-Za-z0-9]{20,}"), "[redacted]"),  # Meta access tokens
    (re.compile(r"\bIG[A-Za-z0-9]{40,}"), "[redacted]"),  # Instagram tokens
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [redacted]"),
    (re.compile(r"\b[A-Za-z0-9_\-]{48,}\b"), "[redacted]"),  # long opaque strings (keys, secrets)
]


class NotificationInputError(ValueError):
    """A producer passed an invalid event (a programming error, never a user input)."""


def clean(value: object, limit: int) -> str:
    """Bounded, single-spaced text with secrets masked."""
    out = redact(" ".join(str(value or "").split()))
    for pattern, replacement in _EXTRA_SECRETS:
        out = pattern.sub(replacement, out)
    return out[:limit]


def safe_href(href: str | None) -> str | None:
    """Only same-origin paths ("/accounts?x=1"); anything else (schemes, "//host", backslashes) is dropped."""
    if not href:
        return None
    href = str(href).strip()
    if len(href) > 300 or not _SAFE_HREF.match(href) or ":" in href.split("?", 1)[0]:
        return None
    return href


@dataclass(frozen=True)
class Event:
    """One thing that happened. ``key`` identifies it: the same key never notifies the same member twice."""

    event_type: str  # dotted, e.g. "sync.failed"
    key: str
    category: str
    title: str
    body: str
    severity: str = "standard"
    href: str | None = None
    action_label: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    icon: str | None = None
    source: str = "NADIA"
    meta: tuple[tuple[str, str], ...] = ()


@dataclass
class NotifyResult:
    created: list[str] = field(default_factory=list)  # notification ids written now
    duplicates: int = 0  # recipients who already had this event
    skipped: dict[str, int] = field(default_factory=dict)  # reason -> recipients
    emails_queued: int = 0
    error: str | None = None  # error class when writing failed (the caller's transaction is unaffected)


def _validate(event: Event) -> None:
    if not _EVENT_TYPE.match(event.event_type or "") or len(event.event_type) > 80:
        raise NotificationInputError(f"invalid event_type {event.event_type!r}")
    if not _KEY.match(event.key or ""):
        raise NotificationInputError("invalid event key")
    if event.category not in CATEGORIES:
        raise NotificationInputError(f"unknown category {event.category!r}")
    if event.severity not in SEVERITIES:
        raise NotificationInputError(f"unknown severity {event.severity!r}")
    if not clean(event.title, MAX_TITLE) or not clean(event.body, MAX_BODY):
        raise NotificationInputError("a notification needs a title and a body")


# ------------------------------------------------------------------------------------------ preferences
def workspace_preferences(db: Session) -> dict[str, Any]:
    row = db.get(WorkspaceSettings, active_workspace(db))
    return (row.notification_preferences if row is not None else None) or {}


def member_preferences(db: Session, member_ids: Iterable[str]) -> dict[str, NotificationPreference]:
    ids = list(member_ids)
    if not ids:
        return {}
    return {p.member_id: p for p in db.scalars(select(NotificationPreference).where(NotificationPreference.member_id.in_(ids)))}


def category_enabled(category: str, workspace_prefs: dict[str, Any], member_pref: NotificationPreference | None) -> str | None:
    """None when the member gets this category in-app, else the reason they do not."""
    if category in MANDATORY:
        return None
    if (workspace_prefs.get("channels") or {}).get("inApp") is False:
        return "workspace_in_app_off"
    if (workspace_prefs.get("categories") or {}).get(category) is False:
        return "workspace_category_off"
    if member_pref is not None and (member_pref.categories or {}).get(category) is False:
        return "member_category_off"
    return None


def workspace_is_demo(db: Session, workspace_id: str) -> bool:
    """Demo workspaces never send e-mail (their notifications are in-app only)."""
    return bool(db.scalar(select(Workspace.is_demo).where(Workspace.id == workspace_id)))


def opted_in_addresses(db: Session, settings: Settings | None, emails: Iterable[str], *, category: str) -> tuple[list[str], list[str]]:
    """(allowed, left out): of ``emails``, the addresses of active members of the bound workspace who switched e-mail on
    in their own notification settings and did not switch ``category`` off. Every other address is left out: no e-mail
    leaves NADIA for someone who did not opt in. Nothing is allowed while e-mail is off or in a demo workspace."""
    wanted = list(dict.fromkeys(e.strip().lower() for e in emails if e and e.strip()))
    workspace_id = active_workspace(db)
    if workspace_id is None or settings is None or not email_status(settings)[0] or workspace_is_demo(db, workspace_id):
        return [], wanted
    members = {(m.email or "").lower(): m for m in db.scalars(select(TeamMember).where(TeamMember.status == "active"))}
    prefs = member_preferences(db, (m.id for m in members.values()))
    ws_prefs = workspace_preferences(db)
    allowed, left_out = [], []
    for email in wanted:
        member = members.get(email)
        pref = prefs.get(member.id) if member else None
        ok = member is not None and pref is not None and pref.email_enabled and category_enabled(category, ws_prefs, pref) is None
        (allowed if ok else left_out).append(email)
    return allowed, left_out


def email_status(settings: Settings) -> tuple[bool, str | None]:
    if not settings.notifications_email_enabled:
        return False, "disabled"
    if not settings.smtp_configured:
        return False, "smtp_not_configured"
    return True, None


# ------------------------------------------------------------------------------------------- recipients
def recipients(db: Session, *, member_ids: Iterable[str] | None = None, permission: str | None = None) -> list[TeamMember]:
    """Active members of the bound workspace: the given ids and/or every member whose role holds ``permission``."""
    if member_ids is None and permission is None:
        raise NotificationInputError("notify needs member_ids or a permission")
    rows = db.scalars(select(TeamMember).where(TeamMember.status == "active").order_by(TeamMember.id))
    wanted = set(member_ids or ())
    out = []
    for member in rows:
        role = getattr(member.access, "value", member.access)
        if member.id in wanted or (permission is not None and permission in ROLE_PERMISSIONS.get(role, frozenset())):
            out.append(member)
    return out


# ------------------------------------------------------------------------------------------------ notify
def _settings_or_none() -> Settings | None:
    """Application settings when they can be read; None means "treat e-mail as off" (in-app never depends on it)."""
    try:
        return get_settings()
    except Exception:  # noqa: BLE001 — e.g. a process without the full environment
        return None


def notify(db: Session, event: Event, *, member_ids: Iterable[str] | None = None, permission: str | None = None,
           settings: Settings | None = None, now: datetime | None = None, email: bool = True) -> NotifyResult:
    """Write ``event`` for every eligible recipient in the bound workspace (see the module docstring).

    ``email=False`` keeps this event in-app only (e.g. agent quiet hours). It can only narrow e-mail, never widen it:
    e-mail still needs the switch, SMTP, a live (non-demo) workspace and the member's own opt-in."""
    _validate(event)
    workspace_id = active_workspace(db)
    if workspace_id is None:
        raise CrossTenantWriteError("notify() needs a session bound to a workspace")
    settings = settings or _settings_or_none()
    now = now or utcnow()
    result = NotifyResult()
    try:
        with db.begin_nested():
            members = recipients(db, member_ids=member_ids, permission=permission)
            ws_prefs = workspace_preferences(db)
            prefs = member_preferences(db, (m.id for m in members))
            email_on = email and settings is not None and email_status(settings)[0] and not workspace_is_demo(db, workspace_id)
            tone, default_icon = STYLE[event.severity]
            href = safe_href(event.href)
            meta = [{"label": clean(label, MAX_META_LABEL), "value": clean(value, MAX_META_VALUE)}
                    for label, value in event.meta[:MAX_META] if clean(label, MAX_META_LABEL)]
            title, body = clean(event.title, MAX_TITLE), clean(event.body, MAX_BODY)
            source = clean(event.source, 60) or "NADIA"
            for member in members:
                reason = category_enabled(event.category, ws_prefs, prefs.get(member.id))
                if reason:
                    result.skipped[reason] = result.skipped.get(reason, 0) + 1
                    continue
                notification_id = f"ntf_{secrets.token_hex(10)}"
                inserted = db.execute(
                    insert(Notification).values(
                        id=notification_id, workspace_id=workspace_id, is_demo=False, recipient_member_id=member.id,
                        event_type=event.event_type, event_key=event.key, entity_type=clean(event.entity_type, 40) or None,
                        entity_id=clean(event.entity_id, 120) or None, category=event.category, priority=event.severity,
                        title=title, body=body, time_label="Just now", timestamp_label=now.astimezone(IST).strftime("%b %d, %Y • %H:%M IST"),
                        group="today", read=False, href=href, icon=clean(event.icon, 40) or default_icon, tone=tone,
                        badge={"label": source, "tone": tone, "dot": event.severity != "standard"}, tags=[{"label": source}],
                        primary_action={"label": clean(event.action_label, 60) or "Open", "href": href or "/notifications"},
                        secondary_action={"label": "Dismiss", "kind": "dismiss"}, meta=meta,
                        position=-(int(now.timestamp()) % 2_000_000_000), created_at=now, updated_at=now,
                    ).on_conflict_do_nothing(
                        index_elements=["workspace_id", "recipient_member_id", "event_key"],
                        index_where=text("event_key IS NOT NULL AND recipient_member_id IS NOT NULL"),
                    ).returning(Notification.id)
                ).scalar()
                if inserted is None:
                    result.duplicates += 1
                    continue
                result.created.append(inserted)
                pref = prefs.get(member.id)
                if email_on and pref is not None and pref.email_enabled and member.email:
                    db.execute(insert(NotificationDelivery).values(
                        id=f"ntd_{secrets.token_hex(10)}", workspace_id=workspace_id, notification_id=inserted, channel="email",
                        status="pending", attempts=0, next_attempt_at=now, created_at=now, updated_at=now,
                    ).on_conflict_do_nothing(index_elements=["notification_id", "channel"]))
                    result.emails_queued += 1
    except NotificationInputError:
        raise
    except Exception as exc:  # noqa: BLE001 — a notification must never fail the business operation that raised it
        logger.error("notification not written event=%s error=%s", event.event_type, exc.__class__.__name__)
        return NotifyResult(error=exc.__class__.__name__)
    if result.created or result.duplicates:
        logger.info("notification event=%s created=%s duplicates=%s emails=%s", event.event_type, len(result.created),
                    result.duplicates, result.emails_queued)
    return result


# -------------------------------------------------------------------------------------------- the inbox
def visible_to(member_id: str):
    """A member sees their own rows and the workspace's shared (legacy / seed) rows: never another member's."""
    return or_(Notification.recipient_member_id == member_id, Notification.recipient_member_id.is_(None))


def inbox_query(member_id: str, *, unread: bool | None = None, category: str | None = None):
    query = select(Notification).where(visible_to(member_id))
    if unread is not None:
        query = query.where(Notification.read.is_(not unread))
    if category:
        query = query.where(Notification.category == category)
    # Deterministic: newest first by position (seed rows keep their designed order), then creation time, then id.
    return query.order_by(Notification.position, Notification.created_at.desc(), Notification.id.desc())


def unread_count(db: Session, member_id: str) -> int:
    return db.scalar(select(func.count()).select_from(Notification).where(visible_to(member_id), Notification.read.is_(False))) or 0


def get_visible(db: Session, member_id: str, notification_id: str) -> Notification | None:
    return db.scalar(select(Notification).where(Notification.id == notification_id, visible_to(member_id)))


def mark_all_read(db: Session, member_id: str, *, now: datetime | None = None) -> int:
    db.execute(update(Notification).where(visible_to(member_id), Notification.read.is_(False))
               .values(read=True, read_at=now or utcnow()).execution_options(synchronize_session=False))
    return db.scalar(select(func.count()).select_from(Notification).where(visible_to(member_id))) or 0


def relative_labels(created_at: datetime, now: datetime | None = None) -> tuple[str, str, str]:
    """(time label, full timestamp, group) for a real notification, computed when it is read."""
    now = now or utcnow()
    seconds = max(0, int((now - created_at).total_seconds()))
    if seconds < 60:
        label = "Just now"
    elif seconds < 3600:
        label = f"{seconds // 60}m ago"
    elif seconds < 86400:
        label = f"{seconds // 3600}h ago"
    else:
        label = f"{seconds // 86400}d ago"
    local, today = created_at.astimezone(IST), now.astimezone(IST).date()
    days = (today - local.date()).days
    group = "today" if days <= 0 else "yesterday" if days == 1 else "week" if days < 7 else "earlier"
    return label, local.strftime("%b %d, %Y • %H:%M IST"), group


# ---------------------------------------------------------------------------------------------- e-mail
Sender = Callable[..., bool]
CLAIM_SECONDS = 300


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(3600, 60 * (2 ** max(0, attempts - 1))))


def claim_due(db: Session, *, now: datetime, limit: int, max_attempts: int = 5) -> list[str]:
    """Scheduler step (unbound session, like the other schedulers): claim due deliveries for this worker.

    ``FOR UPDATE SKIP LOCKED`` plus the ``sending`` state with a claim deadline mean two workers never hold the same
    row. A claim that expired (the worker died mid-send) is taken over, unless the row already used every attempt: then
    it is closed as ``failed`` (``abandoned``) instead of being sent again and again."""
    due = or_(
        (NotificationDelivery.status == "pending") & or_(NotificationDelivery.next_attempt_at.is_(None), NotificationDelivery.next_attempt_at <= now),
        (NotificationDelivery.status == "sending") & (NotificationDelivery.claimed_until < now),  # a worker died mid-send
    )
    rows = db.scalars(select(NotificationDelivery).where(due).order_by(NotificationDelivery.created_at, NotificationDelivery.id)
                      .limit(limit).with_for_update(skip_locked=True)).all()
    claimed = []
    for row in rows:
        if row.attempts >= max_attempts:
            row.status, row.claimed_until, row.last_error = "failed", None, "abandoned"
            logger.error("notification e-mail abandoned after %s attempts delivery=%s", row.attempts, row.id)
            continue
        row.status, row.claimed_until, row.attempts = "sending", now + timedelta(seconds=CLAIM_SECONDS), row.attempts + 1
        claimed.append(row.id)
    db.commit()
    return claimed


def _message(settings: Settings, notification: Notification, extra: str | None = None) -> tuple[str, str, str]:
    link = f"{settings.frontend_url.rstrip('/')}{notification.href or '/notifications'}"
    subject = f"[NADIA] {notification.title}"
    added = f"\n\n{extra}" if extra else ""
    text_body = (f"{notification.body}{added}\n\nOpen in NADIA: {link}\n\n"
                 "You get this e-mail because e-mail is on in your NADIA notification preferences.")
    html_extra = f'<p style="font-family:Arial,sans-serif;font-size:14px">{html.escape(extra)}</p>' if extra else ""
    html_body = (f'<p style="font-family:Arial,sans-serif;font-size:14px">{html.escape(notification.body)}</p>{html_extra}'
                 f'<p><a href="{html.escape(link, quote=True)}">Open in NADIA</a></p>'
                 '<p style="font-family:Arial,sans-serif;font-size:12px;color:#6b7280">You get this e-mail because e-mail is on in '
                 "your NADIA notification preferences.</p>")
    return subject, text_body, html_body


def deliver_one(session_factory, settings: Settings, delivery_id: str, *, sender: Sender, now: datetime | None = None) -> str:
    """Send one claimed delivery and record the real outcome."""
    now = now or utcnow()
    with session_factory() as db:
        delivery = db.get(NotificationDelivery, delivery_id, with_for_update=True)  # unbound: find the row's workspace
        if delivery is None or delivery.status != "sending":
            return "skipped"
        bind_workspace(db, delivery.workspace_id)
        notification = db.get(Notification, delivery.notification_id)
        member = db.get(TeamMember, notification.recipient_member_id) if notification and notification.recipient_member_id else None
        pref = db.get(NotificationPreference, member.id) if member else None
        # Everything is checked again now, not when the e-mail was queued: the switch and SMTP, a live workspace, the
        # member still active in this workspace (their current address is read now), their e-mail opt-in and category.
        available, reason = email_status(settings)
        stop = (reason if not available
                else "demo_workspace" if workspace_is_demo(db, delivery.workspace_id)
                else "recipient_unavailable" if (member is None or member.status != "active" or not member.email
                                                 or member.workspace_id != delivery.workspace_id
                                                 or notification.workspace_id != delivery.workspace_id)
                else "opted_out" if pref is None or not pref.email_enabled
                else "category_off" if category_enabled(notification.category, workspace_preferences(db), pref)
                else None)
        files, note, extra = [], None, None
        if not stop and notification.entity_type == "report_run":
            # A report e-mail (P2-3): the recipient must still be on the report, and files come from the run's stored,
            # digest-checked figures, rebuilt identically on every attempt.
            from app.services.live_report_delivery import email_attachments
            files, note, extra, stop = email_attachments(db, settings, notification, member)
        if stop:
            delivery.status, delivery.last_error, delivery.claimed_until = "failed", stop, None
            db.commit()
            return "failed"
        subject, text_body, html_body = _message(settings, notification, extra)
        kwargs = {"attachments": files} if files else {}
        try:
            sender(settings, to=member.email, subject=subject, text=text_body, html_body=html_body, raise_errors=True, **kwargs)
        except Exception as exc:  # noqa: BLE001 — record the error class only (never addresses or content)
            delivery.last_error, delivery.claimed_until = exc.__class__.__name__[:120], None
            if delivery.attempts >= settings.notifications_email_max_attempts:
                delivery.status = "failed"
                logger.error("notification e-mail failed permanently delivery=%s error=%s", delivery.id, delivery.last_error)
            else:
                delivery.status, delivery.next_attempt_at = "pending", now + _backoff(delivery.attempts)
                logger.warning("notification e-mail retry scheduled delivery=%s attempt=%s error=%s", delivery.id, delivery.attempts,
                               delivery.last_error)
            db.commit()
            return delivery.status
        delivery.status, delivery.sent_at, delivery.last_error, delivery.claimed_until = "sent", now, None, None
        # recorded only now that the SMTP server accepted the message with these files
        delivery.attachments = [{"name": f.filename, "bytes": len(f.data), "sha256": hashlib.sha256(f.data).hexdigest()}
                                for f in files] or None
        delivery.attachment_note = note
        db.commit()
        return "sent"


def deliver_due_emails(session_factory, settings: Settings, *, sender: Sender | None = None, now: datetime | None = None,
                       limit: int = 20) -> dict[str, int]:
    """Beat task body: claim due e-mail deliveries and send them. While e-mail is off, due rows are closed as ``failed``
    with the reason (never sent, never reported as sent); the in-app notification is unaffected."""
    if sender is None:
        from app.services.mailer import send_email as sender
    now = now or utcnow()
    with session_factory() as db:
        ids = claim_due(db, now=now, limit=limit, max_attempts=settings.notifications_email_max_attempts)
    outcomes: dict[str, int] = {}
    for delivery_id in ids:
        outcome = deliver_one(session_factory, settings, delivery_id, sender=sender, now=now)
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    return outcomes
