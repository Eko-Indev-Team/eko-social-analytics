"""Retention planner (dry run) and bounded purge executor (P0-6). See docs/PRIVACY.md §6.

* ``plan`` is read-only: per configurable class of the bound workspace it counts the rows strictly older than the cutoff,
  the rows a legal hold keeps, and returns a digest of the exact row set. It never writes, never calls a provider and
  returns counts and dates only (no record content).
* ``execute`` re-checks everything inside one transaction — global switch, live workspace, single-flight lock, the
  locked policy row, legal holds, the cap — re-plans with the same code, and only then deletes or anonymises exactly the
  planned rows in small batches. A changed digest (rows or policy changed since the preview) refuses the run.
* ``run_scheduled`` does the same for every live workspace with an approved period, only when the switch is on.

Protected classes (advertising journal, revocation evidence, audit, receipts, staff accounts) have no targets here, so
no plan can include them; ``protected_counts`` only reports what stays, for the preview.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, UnprocessableError
from app.core.tenancy import active_workspace, bind_workspace, workspace_is_demo
from app.models import AdsOperation, Base, CommentClassification, CredentialRevocation, DataRetentionPolicy, Workspace
from app.services.audit import record_activity
from app.services.auth import ForbiddenError
from app.services.common import utcnow

from . import classes, policies

logger = logging.getLogger("nadia.privacy")
BATCH = 200
UNRESOLVED_OPERATION_STATES = ("unknown", "reconciliation_required")
OPEN_REVOCATION_STATES = ("pending", "in_progress", "unknown")


def _model(table: str):
    for mapper in Base.registry.mappers:
        if mapper.local_table.name == table:
            return mapper.class_
    raise LookupError(table)


def _age(model, target: classes.Target):
    cols = [getattr(model, c) for c in target.age_columns]
    return cols[0] if len(cols) == 1 else func.coalesce(*cols)


def _replacement(model, value):
    # "anon-" + 24 hex characters of md5(row id): 29 characters, fits every column it is used for, unique per row.
    return func.concat("anon-", func.left(func.md5(model.id), 24)) if value == classes.ROW_TOKEN else value


def _pii_present(model, target: classes.Target):
    terms = []
    for col, value in target.anonymise.items():
        column = getattr(model, col)
        terms.append(column.is_not(None) if value is None else column.is_distinct_from(_replacement(model, value)))
    return or_(*terms)


@dataclass
class TablePlan:
    table: str
    eligible: int
    oldest: str | None
    newest: str | None
    ids: list = field(default_factory=list, repr=False)


@dataclass
class ClassPlan:
    data_class: str
    label: str
    action: str
    retain_days: int | None
    status: str  # retain | no_period | held | ready | nothing_due | demo_excluded
    cutoff: str | None
    eligible: int
    held: int
    active_holds: int
    cap: int
    over_cap: bool
    digest: str | None
    policy_version: int | None
    tables: list[TablePlan]

    def public(self) -> dict:
        data = asdict(self)
        for table in data["tables"]:
            table.pop("ids", None)
        return data


def _eligible_ids(db: Session, workspace_id: str, target: classes.Target, cutoff: datetime, action: str) -> tuple[list, str | None, str | None]:
    model = _model(target.table)
    age = _age(model, target)
    conditions = [model.workspace_id == workspace_id, age < cutoff]
    if target.live_only:
        conditions.append(model.is_demo.is_(False))
    if action == "anonymise":
        if not target.anonymise:
            return [], None, None
        conditions.append(_pii_present(model, target))
    rows = db.execute(select(model.id, age).where(*conditions).order_by(model.id)).all()
    if not rows:
        return [], None, None
    ages = [r[1] for r in rows if r[1] is not None]
    return [r[0] for r in rows], (min(ages).isoformat() if ages else None), (max(ages).isoformat() if ages else None)


def _derived_ids(db: Session, workspace_id: str, table: str, column: str, parent_ids: list) -> list:
    model = _model(table)
    found: list = []
    for start in range(0, len(parent_ids), BATCH):
        chunk = parent_ids[start:start + BATCH]
        found += db.scalars(select(model.id).where(model.workspace_id == workspace_id, getattr(model, column).in_(chunk))).all()
    return sorted(found)


def plan(db: Session, settings: Settings, data_class: str, *, now: datetime | None = None, cutoff: datetime | None = None,
         lock_policy: bool = False) -> ClassPlan:
    """Dry run for one configurable class of the bound workspace (read-only)."""
    workspace_id = active_workspace(db)
    if workspace_id is None:
        raise RuntimeError("privacy.plan needs a session bound to a workspace")
    cls = classes.configurable(data_class)
    if cls is None:
        raise UnprocessableError("Unknown or non-configurable data class.", details={"field": "dataClass"})
    eff = policies.effective(db, data_class, lock=lock_policy)
    holds = policies.active_holds(db, data_class)
    base = dict(data_class=data_class, label=cls.label, action=eff.action, retain_days=eff.retain_days, cutoff=None,
                eligible=0, held=0, active_holds=holds, cap=settings.privacy_purge_max_rows, over_cap=False, digest=None,
                policy_version=eff.policy.version if eff.policy else None, tables=[])
    if workspace_is_demo(db):
        return ClassPlan(status="demo_excluded", **base)
    if eff.action == "retain":
        return ClassPlan(status="retain", **base)
    if eff.retain_days is None or not cls.purgeable:
        return ClassPlan(status="no_period", **base)
    now = now or utcnow()
    policy_cutoff = now - timedelta(days=eff.retain_days)
    if cutoff is None or cutoff > policy_cutoff:
        cutoff = policy_cutoff  # a supplied (preview) cutoff may only be older, never newer, than the policy allows
    tables, digest = [], hashlib.sha256(f"{workspace_id}|{data_class}|{eff.action}|{eff.retain_days}|{cutoff.isoformat()}".encode())
    for target in cls.targets:
        ids, oldest, newest = _eligible_ids(db, workspace_id, target, cutoff, eff.action)
        tables.append(TablePlan(target.table, len(ids), oldest, newest, ids))
        digest.update(f"|{target.table}:".encode() + ",".join(map(str, ids)).encode())
        for table, column in target.derived:
            derived = _derived_ids(db, workspace_id, table, column, ids)
            tables.append(TablePlan(table, len(derived), None, None, derived))
            digest.update(f"|{table}:".encode() + ",".join(map(str, derived)).encode())
    total = sum(t.eligible for t in tables)
    base.update(cutoff=cutoff.isoformat(), tables=tables, digest=digest.hexdigest())
    if holds:
        base.update(held=total)
        return ClassPlan(status="held", **base)
    base.update(eligible=total, over_cap=total > settings.privacy_purge_max_rows)
    return ClassPlan(status="ready" if total else "nothing_due", **base)


def protected_counts(db: Session) -> dict[str, int]:
    """What no policy can remove in the bound workspace (reported by the preview)."""
    return {
        "unresolved_advertising_operations": int(db.scalar(select(func.count()).select_from(AdsOperation).where(
            AdsOperation.state.in_(UNRESOLVED_OPERATION_STATES))) or 0),
        "open_or_unknown_revocations": int(db.scalar(select(func.count()).select_from(CredentialRevocation).where(
            CredentialRevocation.state.in_(OPEN_REVOCATION_STATES))) or 0),
    }


def preview(db: Session, settings: Settings) -> dict:
    now = utcnow()
    return {
        "generatedAt": now.isoformat(),
        "purgeEnabled": settings.privacy_purge_enabled,
        "classes": [plan(db, settings, name, now=now).public() for name in classes.CONFIGURABLE_NAMES],
        "protected": protected_counts(db),
        "note": "A preview is not a guarantee: a run re-checks policy, holds and eligibility and refuses if anything changed.",
    }


@dataclass
class RunResult:
    data_class: str
    status: str  # purged | nothing_due | cap_exceeded | held | busy | not_configured
    action: str
    counts: dict[str, int]
    cutoff: str | None


def _apply(db: Session, workspace_id: str, cls: classes.DataClass, the_plan: ClassPlan) -> dict[str, int]:
    counts: dict[str, int] = {}
    by_table = {t.table: t for t in the_plan.tables}
    for target in cls.targets:
        for table, _column in target.derived:  # first, so a delete never relies on the database cascade
            derived, derived_model = by_table[table].ids, _model(table)
            counts[table] = 0
            for start in range(0, len(derived), BATCH):
                counts[table] += db.execute(delete(derived_model).where(
                    derived_model.workspace_id == workspace_id, derived_model.id.in_(derived[start:start + BATCH]))).rowcount or 0
        ids = by_table[target.table].ids
        model = _model(target.table)
        done = 0
        for start in range(0, len(ids), BATCH):
            chunk = ids[start:start + BATCH]
            scope = (model.workspace_id == workspace_id, model.id.in_(chunk))
            if the_plan.action == "anonymise":
                values = {col: _replacement(model, value) for col, value in target.anonymise.items()}
                done += db.execute(update(model).where(*scope).values(**values)).rowcount or 0
            else:
                if target.classification_source:  # the AI classification of a deleted comment goes with it
                    db.execute(delete(CommentClassification).where(
                        CommentClassification.workspace_id == workspace_id,
                        CommentClassification.source == target.classification_source, CommentClassification.comment_id.in_(chunk)))
                done += db.execute(delete(model).where(*scope)).rowcount or 0
        counts[target.table] = done
    return counts


def execute(db: Session, settings: Settings, data_class: str, *, member_id: str | None, trigger: str,
            expected_digest: str | None = None, cutoff: datetime | None = None, now: datetime | None = None) -> RunResult:
    """Run one purge for the bound workspace. The caller commits; any exception rolls everything back."""
    workspace_id = active_workspace(db)
    if workspace_id is None:
        raise RuntimeError("privacy.execute needs a session bound to a workspace")
    if not settings.privacy_purge_enabled:
        raise ForbiddenError("Retention purges are switched off (PRIVACY_PURGE_ENABLED=false). Only previews are available.",
                             details={"reason": "purge_disabled"})
    if workspace_is_demo(db):
        raise ForbiddenError("Demo workspaces are never purged.", details={"reason": "demo_workspace"})
    cls = classes.configurable(data_class)
    if cls is None or not cls.purgeable:
        raise UnprocessableError("This data class is not purged by age.", details={"field": "dataClass"})
    if not policies.take_class_lock(db, workspace_id, data_class, wait=False):
        raise ConflictError("A purge or policy change for this data class is already running.", details={"reason": "busy"})
    the_plan = plan(db, settings, data_class, now=now, cutoff=cutoff, lock_policy=True)
    if the_plan.status in ("retain", "no_period"):
        raise ForbiddenError("No approved retention period: nothing can be purged.", details={"reason": "not_configured"})
    if expected_digest is not None and expected_digest != the_plan.digest:
        raise ConflictError("The data or the policy changed since the preview. Preview again.", details={"reason": "plan_changed"})
    result = RunResult(data_class, the_plan.status, the_plan.action, {}, the_plan.cutoff)
    if the_plan.status == "held":
        _audit(db, cls, the_plan, result, member_id, trigger, outcome="warning")
        return result
    if the_plan.status == "nothing_due":
        return result
    if the_plan.over_cap:
        result.status = "cap_exceeded"
        _audit(db, cls, the_plan, result, member_id, trigger, outcome="warning")
        _notify_cap(db, cls, the_plan)
        return result
    result.counts = _apply(db, workspace_id, cls, the_plan)
    result.status = "purged"
    _audit(db, cls, the_plan, result, member_id, trigger, outcome="success")
    return result


SYSTEM_ACTOR = "system-privacy"


def _actor(db: Session, member_id: str | None) -> str:
    if member_id:
        return member_id
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models import ActivityActor

    db.execute(pg_insert(ActivityActor).values(id=SYSTEM_ACTOR, kind="system", name="Privacy retention", short_label="Privacy",
                                               icon="shield", position=56).on_conflict_do_nothing(index_elements=["id"]))
    return SYSTEM_ACTOR


def _audit(db: Session, cls: classes.DataClass, the_plan: ClassPlan, result: RunResult, member_id: str | None, trigger: str,
           *, outcome: str) -> None:
    total = sum(result.counts.values())
    summary = {
        "purged": f"{total} rows {'anonymised' if result.action == 'anonymise' else 'deleted'} (older than {the_plan.retain_days} days).",
        "cap_exceeded": f"Not run: {the_plan.eligible} rows exceed the per-run limit of {the_plan.cap}.",
        "held": f"Not run: a legal hold keeps {the_plan.held} rows.",
    }[result.status]
    record_activity(
        db, category="settings", kind="Privacy", kind_icon="delete_sweep", kind_tone="neutral", kind_icon_class="text-text-secondary",
        title="Retention purge", summary=f"{cls.label}: {summary}", outcome=outcome,
        narrative=f"Retention purge ({trigger}) for {cls.label.lower()}: {summary} Cutoff {the_plan.cutoff}.",
        target={"label": cls.label, "to": "/settings?tab=privacy", "module": "Settings"}, actor_id=_actor(db, member_id),
        payload={"type": "PRIVACY_PURGE", "data_class": cls.name, "status": result.status, "action": result.action,
                 "counts": result.counts, "eligible": the_plan.eligible, "held": the_plan.held, "cutoff": the_plan.cutoff,
                 "retain_days": the_plan.retain_days, "policy_version": the_plan.policy_version, "trigger": trigger},
    )


def _notify_cap(db: Session, cls: classes.DataClass, the_plan: ClassPlan) -> None:
    from app.services.notifications import Event, notify

    notify(db, Event(
        event_type="privacy.purge_cap_exceeded", key=f"privacy-cap:{cls.name}:{(the_plan.cutoff or '')[:10]}", category="system",
        severity="high", title="Retention purge not run",
        body=(f"The {cls.label.lower()} purge found {the_plan.eligible} rows, more than the per-run limit of {the_plan.cap}. "
              "Nothing was deleted. Review the preview in Settings, Privacy."),
        href="/settings?tab=privacy", action_label="Open privacy settings", entity_type="privacy_class", entity_id=cls.name,
        icon="warning", meta=(("Data class", cls.label), ("Rows", str(the_plan.eligible))),
    ), permission="admins:manage")


def run_scheduled(session_factory, settings: Settings) -> dict:
    """Hourly: purge every live workspace's approved classes. A no-op while the global switch is off."""
    if not settings.privacy_purge_enabled:
        return {"skipped": "disabled"}
    with session_factory() as db:
        targets = db.execute(select(DataRetentionPolicy.workspace_id, DataRetentionPolicy.data_class)
                             .join(Workspace, Workspace.id == DataRetentionPolicy.workspace_id)
                             .where(Workspace.is_demo.is_(False), DataRetentionPolicy.action != "retain",
                                    DataRetentionPolicy.retain_days.is_not(None))).all()
    summary: dict[str, int] = {}
    for workspace_id, data_class in targets:
        if classes.configurable(data_class) is None or not classes.BY_NAME[data_class].purgeable:
            continue
        with session_factory() as db:
            try:
                bind_workspace(db, workspace_id)
                result = execute(db, settings, data_class, member_id=None, trigger="schedule")
                db.commit()
                summary[result.status] = summary.get(result.status, 0) + 1
            except ConflictError:
                db.rollback()
                summary["busy"] = summary.get("busy", 0) + 1
            except Exception as exc:  # noqa: BLE001 — one workspace's failure never stops the others
                db.rollback()
                logger.warning("privacy purge failed (class %s): %s", data_class, exc.__class__.__name__)
                summary["failed"] = summary.get("failed", 0) + 1
    return summary
