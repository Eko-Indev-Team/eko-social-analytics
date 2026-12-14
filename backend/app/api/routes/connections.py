"""Live connections of the active workspace as one surface (X-9)."""

from fastapi import APIRouter, Request

from app.api.deps import DB, Ctx, require
from app.schemas.base import JsonDoc
from app.services.connections_sync import connections_status, sync_all

router = APIRouter(prefix="/connections", tags=["connections"])


@router.get("", response_model=JsonDoc, summary="Live Instagram accounts and Facebook Pages of this workspace, with their last sync")
def list_connections(db: DB):
    return connections_status(db)


@router.post("/sync-all", response_model=JsonDoc, status_code=202,
             summary="Queue a sync of every live Instagram account and Facebook Page (sample accounts are never included)")
def sync_all_connections(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    dispatcher = getattr(request.app.state, "job_dispatcher", None)
    # Facebook Pages also need the permission of their own sync route (facebook:publish): sync-all never widens access.
    return sync_all(db, request.app.state.settings, member_id=ctx.member_id, dispatcher=dispatcher,
                    can_sync_facebook=ctx.can("facebook:publish")).out()
