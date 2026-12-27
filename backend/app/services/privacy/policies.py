"""Workspace retention policies and legal holds: validation, change control and audit (P0-5, P0-6).

Precedence, strongest first (docs/PRIVACY.md §4):

1. Mandatory deletion classes (``classes.MANDATORY_DELETION_CLASSES``) — always removed for a matched deletion request;
   no policy row may exist for them.
2. Protected classes and protected records (unresolved advertising operations, open or unknown revocations, receipts,
   audit evidence) — never deleted by a policy; no policy row may exist for them.
3. Active legal holds — block every purge and the configurable part of a deletion request in their scope.
4. The workspace's approved policy for a configurable class.
5. No policy row — ``retain`` (nothing deleted).

A missing period never means "delete everything": ``retain_days`` NULL means no time-based purge, and 0 is rejected.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.models import DataRetentionPolicy, LegalHold, TeamMember
from app.models.privacy import HOLD_REASONS
from app.services.audit import record_activity
from app.services.auth import ForbiddenError
from app.services.common import utcnow

from . import classes

RANK = {"retain": 0, "anonymise": 1, "delete": 2}
MAX_DAYS = 36500
HOLD_RELEASE_PHRASE = "RELEASE HOLD"


def take_class_lock(db: Session, workspace_id: str, data_class: str, *, wait: bool) -> bool:
    """Transaction-scoped advisory lock serializing purges, policy changes and hold placement for one class of one
    workspace, so a hold or a gentler policy committed during a purge is never overtaken by it."""
    key = func.hashtextextended(f"privacy:{workspace_id}:{data_class}", 0)
    if wait:
        db.execute(select(func.pg_advisory_xact_lock(key)))
        return True
    return bool(db.execute(select(func.pg_try_advisory_xact_lock(key))).scalar())


@dataclass(frozen=True)
class Effective:
    data_class: str
    action: str
    retain_days: int | None
    policy: DataRetentionPolicy | None


def effective(db: Session, data_class: str, *, lock: bool = False, workspace_id: str | None = None) -> Effective:
    """The workspace's policy for one configurable class (absent ⇒ retain). ``workspace_id`` is required on an unbound
    session (the deletion callbacks); on a bound one the tenant filter applies as well."""
    query = select(DataRetentionPolicy).where(DataRetentionPolicy.data_class == data_class)
    if workspace_id is not None:
        query = query.where(DataRetentionPolicy.workspace_id == workspace_id)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        return Effective(data_class, "retain", None, None)
    return Effective(data_class, row.action, row.retain_days, row)


def _more_destructive(old: Effective, action: str, days: int | None) -> bool:
    if RANK[action] != RANK[old.action]:
        return RANK[action] > RANK[old.action]
    if action == "retain":
        return False
    if days is None:
        return False  # removing a period stops time-based purges
    return old.retain_days is None or days < old.retain_days


def validate(data_class: str, action: str, retain_days: int | None) -> classes.DataClass:
    cls = classes.configurable(data_class)
    if cls is None:
        kind = classes.BY_NAME[data_class].kind if data_class in classes.BY_NAME else "unknown"
        raise UnprocessableError(f"No policy can be set for this data class ({kind}).",
                                 details={"field": "dataClass", "reason": kind})
    if action not in cls.actions:
        raise UnprocessableError("This action is not supported for this data class.", details={"field": "action", "allowed": list(cls.actions)})
    if retain_days is not None:
        if isinstance(retain_days, bool) or not isinstance(retain_days, int):
            raise UnprocessableError("The retention period must be a whole number of days.", details={"field": "retainDays"})
        if action == "retain":
            raise UnprocessableError("A retain policy has no period.", details={"field": "retainDays"})
        if not cls.purgeable:
            raise UnprocessableError("This data class is not purged by age.", details={"field": "retainDays"})
        if retain_days < 1 or retain_days > MAX_DAYS:
            raise UnprocessableError(f"The retention period must be between 1 and {MAX_DAYS} days.", details={"field": "retainDays"})
        floor = classes.RETENTION_FLOORS.get(data_class)
        if floor is not None and retain_days < floor:
            raise UnprocessableError(f"The retention period cannot be shorter than {floor} days.", details={"field": "retainDays", "floor": floor})
    return cls


def set_policy(db: Session, *, workspace_id: str, member_id: str, data_class: str, action: str, retain_days: int | None,
               approval_reference: str | None, confirm: str | None, expected_version: int | None = None) -> DataRetentionPolicy | None:
    """Owner-only (enforced by the route). A more destructive change needs the class name typed and an approval reference;
    a less destructive one takes effect at once. Returns the stored row (None when reset to the default)."""
    cls = validate(data_class, action, retain_days)
    reference = (approval_reference or "").strip()[:200] or None
    take_class_lock(db, workspace_id, data_class, wait=True)
    current = effective(db, data_class, lock=True)
    if expected_version is not None and current.policy is not None and current.policy.version != expected_version:
        raise ConflictError("The policy changed since it was loaded. Reload and try again.")
    destructive = _more_destructive(current, action, retain_days)
    if destructive:
        if (confirm or "").strip() != data_class:
            raise UnprocessableError("Type the data class name to confirm a more destructive policy.", details={"field": "confirm"})
        if not reference:
            raise UnprocessableError("A more destructive policy needs an approval reference.", details={"field": "approvalReference"})
    before = (current.action, current.retain_days)
    now = utcnow()
    row = current.policy
    if row is None:
        row = DataRetentionPolicy(id=f"pol_{secrets.token_hex(8)}", workspace_id=workspace_id, data_class=data_class, version=1)
        db.add(row)
    else:
        row.version = (row.version or 1) + 1
    row.action, row.retain_days = action, retain_days
    if destructive or reference:
        row.approval_reference = reference
    row.approved_by_member_id, row.approved_at = member_id, now
    member = db.get(TeamMember, member_id)
    days = "no period" if retain_days is None else f"{retain_days} days"
    record_activity(
        db, category="settings", kind="Privacy", kind_icon="shield", kind_tone="neutral", kind_icon_class="text-text-secondary",
        title="Retention policy changed", summary=f"{cls.label}: {action} ({days}).",
        narrative=(f"{member.name if member else 'An Owner'} set the {cls.label.lower()} policy to {action} ({days}). "
                   f"Previously {before[0]} ({'no period' if before[1] is None else f'{before[1]} days'}). "
                   + ("More destructive: confirmed with an approval reference." if destructive else "Not more destructive.")),
        target={"label": cls.label, "to": "/settings?tab=privacy", "module": "Settings"}, actor_id=member_id,
        payload={"type": "PRIVACY_POLICY_CHANGED", "data_class": data_class, "action": action, "retain_days": retain_days,
                 "previous": {"action": before[0], "retain_days": before[1]}, "more_destructive": destructive},
        diff=[{"field": "Policy", "before": f"{before[0]} ({before[1]})", "after": f"{action} ({retain_days})"}],
    )
    db.flush()
    return row


# ------------------------------------------------------------------------------------------------ legal holds
def active_holds(db: Session, data_class: str | None = None, *, workspace_id: str | None = None) -> int:
    query = select(func.count()).select_from(LegalHold).where(LegalHold.released_at.is_(None))
    if workspace_id is not None:
        query = query.where(LegalHold.workspace_id == workspace_id)
    if data_class is not None:
        query = query.where(or_(LegalHold.data_class.is_(None), LegalHold.data_class == data_class))
    return int(db.scalar(query) or 0)


def place_hold(db: Session, *, workspace_id: str, member_id: str, data_class: str | None, reason: str, note: str | None) -> LegalHold:
    if data_class is not None and classes.configurable(data_class) is None:
        raise UnprocessableError("A hold covers one configurable data class, or all of them.", details={"field": "dataClass"})
    if reason not in HOLD_REASONS:
        raise UnprocessableError("Unknown hold reason.", details={"field": "reason", "allowed": list(HOLD_REASONS)})
    for name in ([data_class] if data_class else classes.CONFIGURABLE_NAMES):
        take_class_lock(db, workspace_id, name, wait=True)  # waits for a running purge of that class to finish
    hold = LegalHold(id=f"hold_{secrets.token_hex(8)}", workspace_id=workspace_id, data_class=data_class, reason=reason,
                     note=(note or "").strip()[:500] or None, placed_by_member_id=member_id, placed_at=utcnow())
    db.add(hold)
    scope = classes.BY_NAME[data_class].label if data_class else "all configurable data"
    record_activity(
        db, category="security", kind="Privacy", kind_icon="gavel", kind_tone="neutral", kind_icon_class="text-text-secondary",
        title="Legal hold placed", summary=f"Hold on {scope.lower()} ({reason.replace('_', ' ')}).",
        narrative=f"Retention purges and configurable deletions for {scope.lower()} are blocked until the hold is released.",
        target={"label": "Legal hold", "to": "/settings?tab=privacy", "module": "Settings"}, actor_id=member_id,
        payload={"type": "LEGAL_HOLD_PLACED", "hold_id": hold.id, "data_class": data_class, "reason": reason},
    )
    db.flush()
    return hold


def release_hold(db: Session, settings: Settings, *, member_id: str, hold_id: str, confirm: str | None, note: str | None) -> LegalHold:
    if not settings.privacy_hold_release_enabled:
        raise ForbiddenError("Releasing legal holds is switched off until Eko decides who may release them.",
                             details={"reason": "hold_release_disabled"})
    hold = db.scalar(select(LegalHold).where(LegalHold.id == hold_id).with_for_update())
    if hold is None:
        raise NotFoundError("Legal hold", hold_id)
    if hold.released_at is not None:
        raise ConflictError("This hold was already released.")
    if (confirm or "").strip() != HOLD_RELEASE_PHRASE:
        raise UnprocessableError(f"Type {HOLD_RELEASE_PHRASE} to release the hold.", details={"field": "confirm"})
    if not (note or "").strip():
        raise UnprocessableError("Say why the hold is released.", details={"field": "note"})
    hold.released_at, hold.released_by_member_id, hold.release_note = utcnow(), member_id, note.strip()[:500]
    record_activity(
        db, category="security", kind="Privacy", kind_icon="gavel", kind_tone="neutral", kind_icon_class="text-text-secondary",
        title="Legal hold released", summary="A legal hold was released.",
        narrative="Retention purges and configurable deletions in its scope follow the workspace policy again.",
        target={"label": "Legal hold", "to": "/settings?tab=privacy", "module": "Settings"}, actor_id=member_id,
        payload={"type": "LEGAL_HOLD_RELEASED", "hold_id": hold.id, "data_class": hold.data_class},
    )
    db.flush()
    return hold
