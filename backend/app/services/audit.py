"""Activity-log (audit trail) recording for changes made through the API.

Every user-triggered write records one ``activity_events`` row in the same transaction as the
change itself, so the audit entry and the change are committed — or rolled back — together.

Provenance is recorded truthfully:

* ``origin`` names the channel and the deployment environment, e.g. ``NADIA API · production`` or
  ``NADIA worker · production``. The environment comes from ``APP_ENV``; it is never hard-coded.
* ``response_status`` is ``Pending response`` while the request runs. After the response is sent, the request
  middleware replaces it with the real HTTP status (``app/core/middleware.py``). Background work (workers, webhook
  processing, scheduled agents) has no HTTP response and says so.
* ``ip_address``, ``user_agent`` and ``request_id`` come from the request context. They are empty for background
  work. Nothing secret (tokens, passwords, codes) is ever stored here.
"""

from __future__ import annotations

import secrets
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.core.request_context import BACKGROUND_STATUS, PENDING_RESPONSE, current_audit_context
from app.models import ActivityEvent

from .common import session_member, utcnow

Channel = Literal["API", "worker", "agents"]


def _app_env(explicit: str | None) -> str:
    if explicit:
        return explicit
    from app.core.config import get_settings  # lazy: workers and scripts build settings from the environment

    try:
        return get_settings().app_env
    except Exception:  # noqa: BLE001 - an unreadable config must not block an audit row
        return "unknown environment"


def origin_label(channel: Channel | None = None) -> str:
    """``NADIA <channel> · <APP_ENV>``. The channel defaults to ``API`` inside a request, else ``worker``."""
    ctx = current_audit_context()
    resolved = channel or ("API" if ctx is not None else "worker")
    return f"NADIA {resolved} · {_app_env(ctx.app_env if ctx else None)}"


def record_activity(db: Session, *, channel: Channel | None = None, **fields: Any) -> ActivityEvent:
    """Low-level: add an audit row with explicit fields (see ``ActivityEvent``).

    ``channel`` overrides the detected channel (``agents`` for agent actions). Callers may pass ``outcome``,
    ``origin`` or ``response_status`` explicitly; otherwise the truthful defaults above apply.
    """
    ctx = current_audit_context()
    values: dict[str, Any] = {
        "id": f"EVT_API_{secrets.token_hex(5).upper()}",
        "occurred_at": utcnow(),
        "outcome": "success",
        "origin": origin_label(channel),
        "response_status": PENDING_RESPONSE if ctx is not None else BACKGROUND_STATUS,
        "ip_address": ctx.ip_address if ctx else None,
        "user_agent": ctx.user_agent if ctx else None,
        "request_id": ctx.request_id if ctx else None,
    }
    values.update(fields)
    event = ActivityEvent(**values)
    db.add(event)
    if ctx is not None and event.response_status == PENDING_RESPONSE:
        ctx.event_ids.append(event.id)
    return event


def record_user_change(
    db: Session,
    *,
    category: str,
    kind: str,
    icon: str,
    title: str,
    summary: str,
    target_label: str,
    target_to: str,
    module: str,
    payload: dict[str, Any],
    diff: list[dict[str, str]] | None = None,
    account_id: str | None = None,
    narrative_suffix: str = "Stored in the NADIA database only — nothing was sent to Instagram.",
) -> ActivityEvent:
    """Audit entry for a change made by the signed-in member."""
    actor = session_member(db)
    return record_activity(
        db, category=category, kind=kind, kind_icon=icon, kind_tone="neutral", kind_icon_class="text-text-secondary",
        title=title, summary=summary, narrative=f"{actor.name}: {summary} {narrative_suffix}",
        target={"label": target_label, "to": target_to, "module": module}, actor_id=actor.id, account_id=account_id,
        payload=payload, diff=diff or None,
    )


def diff_rows(before: dict[str, Any], after: dict[str, Any], labels: dict[str, str]) -> list[dict[str, str]]:
    """Field-level before/after rows for the fields that changed."""

    def text(value: Any) -> str:
        if value is None or value == "":
            return "—"
        if isinstance(value, list):
            return ", ".join(map(str, value)) or "—"
        return str(getattr(value, "value", value))

    return [
        {"field": labels.get(key, key), "before": text(before.get(key)), "after": text(after[key])}
        for key in after
        if text(before.get(key)) != text(after[key])
    ]
