"""Privacy administration, scoped to the authenticated workspace (P0-5, P0-6; docs/PRIVACY.md).

Reading (policies, preview, holds, this workspace's part of deletion receipts): Owner and Admin (``settings:manage``).
Changing anything (policies, holds, running a purge): Owner only (``admins:manage``). Nothing here calls Meta.
"""

from datetime import datetime

from fastapi import APIRouter, Request
from sqlalchemy import select

from app.api.deps import DB, Ctx, commit, require
from app.core.errors import UnprocessableError
from app.core.tenancy import workspace_is_demo
from app.models import DataRetentionPolicy, InstagramDataDeletionRequest, LegalHold, TeamMember
from app.schemas import privacy as s
from app.services.privacy import classes, deletion, policies, retention

router = APIRouter(prefix="/privacy", tags=["privacy"], dependencies=[require("settings:manage")])
OWNER = require("admins:manage")


def _member_names(db, ids) -> dict[str, str]:
    ids = {i for i in ids if i}
    return {m.id: m.name for m in db.scalars(select(TeamMember).where(TeamMember.id.in_(ids)))} if ids else {}


def _hold_out(hold: LegalHold, names: dict[str, str]) -> dict:
    return {"id": hold.id, "dataClass": hold.data_class, "reason": hold.reason, "note": hold.note,
            "placedBy": names.get(hold.placed_by_member_id), "placedAt": hold.placed_at.isoformat(),
            "releasedAt": hold.released_at.isoformat() if hold.released_at else None,
            "releasedBy": names.get(hold.released_by_member_id), "releaseNote": hold.release_note}


@router.get("", summary="Privacy policies, legal holds and deletion requests of this workspace")
def overview(request: Request, db: DB, ctx: Ctx):
    settings = request.app.state.settings
    rows = {p.data_class: p for p in db.scalars(select(DataRetentionPolicy))}
    holds = list(db.scalars(select(LegalHold).order_by(LegalHold.placed_at.desc()).limit(50)))
    names = _member_names(db, [p.approved_by_member_id for p in rows.values()]
                          + [h.placed_by_member_id for h in holds] + [h.released_by_member_id for h in holds])
    # Receipts are global (Meta names no workspace); only those that touched this workspace, and only its own part.
    receipts = db.scalars(select(InstagramDataDeletionRequest).where(
        InstagramDataDeletionRequest.workspace_outcomes.has_key(ctx.workspace_id))
        .order_by(InstagramDataDeletionRequest.requested_at.desc()).limit(20))
    out_classes = []
    for cls in classes.CLASSES:
        row = rows.get(cls.name)
        out_classes.append({
            "name": cls.name, "kind": cls.kind, "label": cls.label, "tables": list(cls.tables), "actions": list(cls.actions),
            "purgeable": cls.purgeable, "note": cls.note, "floorDays": classes.RETENTION_FLOORS.get(cls.name),
            "activeHolds": policies.active_holds(db, cls.name) if cls.kind == classes.CONFIGURABLE else 0,
            "policy": None if row is None else {
                "action": row.action, "retainDays": row.retain_days, "approvalReference": row.approval_reference,
                "approvedBy": names.get(row.approved_by_member_id),
                "approvedAt": row.approved_at.isoformat() if row.approved_at else None, "version": row.version},
            "effectiveAction": row.action if row else ("delete_on_request" if cls.kind == classes.MANDATORY else "retain"),
        })
    return {
        "purgeEnabled": settings.privacy_purge_enabled, "holdReleaseEnabled": settings.privacy_hold_release_enabled,
        "maxRowsPerRun": settings.privacy_purge_max_rows, "demoWorkspace": workspace_is_demo(db), "canManage": ctx.can("admins:manage"),
        "classes": out_classes, "holds": [_hold_out(h, names) for h in holds],
        "deletionRequests": [deletion.workspace_view(r, ctx.workspace_id) for r in receipts],
    }


@router.put("/policies/{data_class}", summary="Set this workspace's policy for one configurable data class", dependencies=[OWNER])
def set_policy(db: DB, ctx: Ctx, data_class: str, body: s.PolicyIn):
    row = policies.set_policy(db, workspace_id=ctx.workspace_id, member_id=ctx.member_id, data_class=data_class,
                              action=body.action, retain_days=body.retain_days, approval_reference=body.approval_reference,
                              confirm=body.confirm, expected_version=body.expected_version)
    return commit(db, {"dataClass": data_class, "action": row.action, "retainDays": row.retain_days, "version": row.version})


@router.get("/retention/preview", summary="Dry run: what each policy would purge now (counts only; changes nothing)")
def preview(request: Request, db: DB):
    return retention.preview(db, request.app.state.settings)


@router.post("/retention/run", summary="Run one previewed purge (needs PRIVACY_PURGE_ENABLED and an approved period)", dependencies=[OWNER])
def run(request: Request, db: DB, ctx: Ctx, body: s.PurgeRunIn):
    if body.confirm.strip() != body.data_class:
        raise UnprocessableError("Type the data class name to confirm the purge.", details={"field": "confirm"})
    try:
        cutoff = datetime.fromisoformat(body.cutoff)
    except ValueError:
        raise UnprocessableError("Invalid cutoff.", details={"field": "cutoff"}) from None
    if cutoff.tzinfo is None:
        raise UnprocessableError("The cutoff needs a time zone.", details={"field": "cutoff"})
    result = retention.execute(db, request.app.state.settings, body.data_class, member_id=ctx.member_id, trigger="manual",
                               expected_digest=body.digest, cutoff=cutoff)
    return commit(db, {"dataClass": result.data_class, "status": result.status, "action": result.action,
                       "counts": result.counts, "cutoff": result.cutoff})


@router.post("/holds", summary="Place a legal hold", dependencies=[OWNER])
def place_hold(db: DB, ctx: Ctx, body: s.HoldIn):
    hold = policies.place_hold(db, workspace_id=ctx.workspace_id, member_id=ctx.member_id, data_class=body.data_class,
                               reason=body.reason, note=body.note)
    return commit(db, _hold_out(hold, _member_names(db, [hold.placed_by_member_id])))


@router.post("/holds/{hold_id}/release", summary="Release a legal hold (switched off until Eko decides who may)", dependencies=[OWNER])
def release_hold(request: Request, db: DB, ctx: Ctx, hold_id: str, body: s.HoldReleaseIn):
    hold = policies.release_hold(db, request.app.state.settings, member_id=ctx.member_id, hold_id=hold_id,
                                 confirm=body.confirm, note=body.note)
    return commit(db, _hold_out(hold, _member_names(db, [hold.placed_by_member_id, hold.released_by_member_id])))
