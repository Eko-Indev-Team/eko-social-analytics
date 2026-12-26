"""P2-1: the workspace Settings that take effect.

Settings → Data sync: ``sync.enabled`` switches the scheduled Instagram sync off for the workspace, and
``sync.intervalHours`` makes it run less often. The operator's ``INSTAGRAM_SYNC_INTERVAL_MINUTES`` stays the floor:
a workspace can slow its sync down but never make it faster than the server allows. Manual "Sync now" is unaffected.

Settings → AI: ``ai.enabled`` and the per-category switches gate the matching AI jobs (manual and scheduled).
The server's own ``AI_ENABLED`` switch is checked first and always wins.

Settings that nothing honours yet are listed in ``NOT_APPLIED``; the UI shows them disabled with the reason.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models import WorkspaceSettings
from app.models.enums import AIJobKind

# AI job kind → the Settings → AI category that switches it.
AI_CATEGORY = {
    AIJobKind.insights: ("campaignDiagnostics", "Campaign diagnostics"),
    AIJobKind.comment_classification: ("sentiment", "Sentiment & intent"),
    AIJobKind.lead_summary: ("leadAttribution", "Lead attribution"),
}

# Stored settings that no part of the product reads yet. They stay stored (and in the demo), but the UI shows them
# disabled with this reason instead of pretending they work. Removing them needs the owner's approval (D-8).
NOT_APPLIED = (
    "sync.offsetMinute", "sync.streams", "sync.retentionDays", "sync.autoRetry",
    "ai.categories.fatigueAlerts", "ai.confidenceThreshold", "ai.minSampleSize",
)


def _section(db: Session, workspace_id: str, name: str) -> dict[str, Any]:
    value = db.scalar(select(getattr(WorkspaceSettings, name)).where(WorkspaceSettings.workspace_id == workspace_id))
    return value if isinstance(value, dict) else {}


def ai_switched_off_reason(db: Session, workspace_id: str, kind: AIJobKind | None = None) -> str | None:
    """Why this workspace's Settings → AI does not allow ``kind`` (any AI at all when ``kind`` is ``None``);
    ``None`` when it is allowed, also when the workspace has no settings row."""
    ai = _section(db, workspace_id, "ai")
    if ai.get("enabled") is False:
        return "AI is switched off for this workspace in Settings → AI."
    key, label = AI_CATEGORY.get(kind, (None, None)) if kind else (None, None)
    categories = ai.get("categories") if isinstance(ai.get("categories"), dict) else {}
    if key and categories.get(key) is False:
        return f"{label} is switched off for this workspace in Settings → AI."
    return None


def sync_interval_minutes(db: Session, workspace_id: str, floor_minutes: int) -> int | None:
    """Minutes between scheduled syncs for the workspace, or ``None`` when its scheduled sync is switched off."""
    sync = _section(db, workspace_id, "sync")
    if sync.get("enabled") is False:
        return None
    hours = sync.get("intervalHours")
    return max(floor_minutes, int(hours) * 60) if isinstance(hours, int) and hours > 0 else floor_minutes


def sync_rules(workspace_id_col: ColumnElement, floor_minutes: int) -> tuple[ColumnElement[bool], ColumnElement[int]]:
    """SQL form of :func:`sync_interval_minutes` for the scheduler: (switched on, interval in minutes)."""
    where = WorkspaceSettings.workspace_id == workspace_id_col
    switched_on = select(WorkspaceSettings.sync["enabled"].as_boolean()).where(where).scalar_subquery()
    hours = select(cast(WorkspaceSettings.sync["intervalHours"].as_string(), Integer)).where(where).scalar_subquery()
    return func.coalesce(switched_on, True), func.greatest(floor_minutes, func.coalesce(hours * 60, 0))
