"""Grant status and disconnect decisions, scoped to the authenticated workspace."""
from fastapi import APIRouter, Request

from app.api.deps import DB, Ctx, commit, require
from app.models import TeamMember
from app.schemas import credentials as s
from app.services.credentials import revocation as service
from app.services.demo_policy import ensure_provider_writes_allowed

router = APIRouter(prefix="/revocations", tags=["credentials"], dependencies=[require("accounts:manage")])


def prepare(request, db, ctx, kind, row, grant, revoke, acknowledge_ads):
    settings = request.app.state.settings
    if revoke:
        ensure_provider_writes_allowed(db, ctx.workspace_id, "facebook.revoke_grant")
    plan, _ = service.decide(db, settings, kind, row, workspace_id=ctx.workspace_id, locked_grant=grant,
                             revoke=revoke, acknowledge_ads=acknowledge_ads)
    return service.record(db, settings, plan, requested=revoke, member_id=ctx.member_id)


def finish(request, db, journal):
    db.commit()
    result = service.run_after_commit(db, request.app.state.settings, journal, transport=getattr(request.app.state, "revocation_transport", None))
    return s.RevocationOut.model_validate(service.revocation_out(result))


@router.get("/preview/{kind}/{connection_id}", response_model=s.DisconnectPreviewOut)
def preview(request: Request, db: DB, ctx: Ctx, kind: str, connection_id: str):
    if kind == "facebook_business":
        connection_id = ctx.workspace_id
    return service.preview(db, request.app.state.settings, kind, connection_id, workspace_id=ctx.workspace_id)


@router.get("", response_model=list[s.RevocationOut])
def history(db: DB):
    return [service.revocation_out(row) for row in service.list_revocations(db)]


@router.post("/{rid}/check", response_model=s.RevocationOut)
def check(request: Request, db: DB, rid: str):
    return commit(db, service.revocation_out(service.check(db, request.app.state.settings, rid, transport=getattr(request.app.state, "revocation_transport", None))))


@router.post("/{rid}/resolve", response_model=s.RevocationOut)
def resolve(db: DB, ctx: Ctx, rid: str, body: s.RevocationResolveIn):
    member = db.get(TeamMember, ctx.member_id)
    row = service.resolve_manually(db, rid, member_id=ctx.member_id, member_name=member.name,
                                   statement=body.statement, confirm=body.confirm)
    return commit(db, service.revocation_out(row))


@router.post("/{rid}/retry", response_model=s.RevocationOut)
def retry(request: Request, db: DB, ctx: Ctx, rid: str, body: s.RevocationRetryIn):
    row = service.retry(db, request.app.state.settings, rid, member_id=ctx.member_id, confirm=body.confirm,
                        transport=getattr(request.app.state, "revocation_transport", None))
    return service.revocation_out(row)
