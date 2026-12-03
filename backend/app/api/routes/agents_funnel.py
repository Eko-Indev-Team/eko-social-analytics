"""``/agents/funnel_roi`` — the funnel_roi agent's outcome upload and summary (Team A, Phase 1).

POST /agents/funnel_roi/outcomes/upload (Admins, ``settings:manage``): CSV text (phone or lead_id, application_date,
     onboarded_date, csp_id, district) → matched / unmatched / rejected counts. Phones are hashed, never stored in clear.
GET  /agents/funnel_roi/summary (Members, ``read``): cost per application / per onboarded CSP by campaign, platform and
     district, goal progress, and the Kiosk KAI section of the latest run.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import Field

from app.agents import funnel_roi, runner
from app.api.deps import DB, Ctx, commit, require
from app.core.errors import UnprocessableError
from app.schemas.inputs import StrictInput

router = APIRouter(prefix="/agents/funnel_roi", tags=["agents"])


class OutcomesUploadIn(StrictInput):
    csv: str = Field(min_length=1, max_length=funnel_roi.MAX_CSV_BYTES)
    mode: Literal["replace", "append"] = "replace"


@router.post("/outcomes/upload", summary="Upload Kiosk / CSP outcomes as CSV (Admins)")
def upload_outcomes(body: OutcomesUploadIn, request: Request, db: DB, ctx: Ctx, _perm=require("settings:manage")):
    try:
        result = funnel_roi.import_outcomes(db, request.app.state.settings, ctx.workspace_id, body.csv, mode=body.mode, member_id=ctx.member_id)
    except ValueError as exc:
        raise UnprocessableError(str(exc)) from None
    runner.audit(db, ctx.workspace_id, actor_id=ctx.member_id, title="Funnel outcomes uploaded",
                 summary=f"{result['rows']} outcome row(s): {result['matched']} matched to NADIA leads, {result['unmatched']} not matched, "
                         f"{result['rejected']} rejected ({body.mode}).",
                 payload={"type": "AGENT_FUNNEL_OUTCOMES_UPLOADED", "agent": "funnel_roi", **{k: result[k] for k in ("rows", "matched", "unmatched", "rejected", "mode")}},
                 to="/agents", icon="upload_file")
    return commit(db, result)


@router.get("/summary", summary="Funnel numbers: cost per application / CSP by campaign, platform, district; goal progress")
def funnel_summary(request: Request, db: DB, ctx: Ctx, _perm=require("read")):
    row = runner.ensure_agents(db, ctx.workspace_id)["funnel_roi"]
    return commit(db, funnel_roi.summary(db, request.app.state.settings, row.settings))
