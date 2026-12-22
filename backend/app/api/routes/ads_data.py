"""ADS-DATA-1: the full Meta Ads hierarchy with date-range metrics, read-only (every role with ``read``).

``GET /ads/data`` lists one level (campaigns of the workspace, or the ad sets / ads under ``parentId``) with metrics
summed over ``since``..``until`` from the stored daily rows; ``GET /ads/data/{level}/{id}`` adds the daily series;
``GET /ads/data/totals`` gives workspace totals over the range per currency (M-9, the Ads dashboard's period block).
Each answer carries the per-account sync state (never / complete / partial / failed / stale) and whether the stored
days cover the requested range, so the UI never presents a missing number as zero.

Mounted before ``routes/ads.py`` (whose ``/ads/{adId}`` would shadow ``/ads/data``).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Path, Query
from sqlalchemy import func, select

from app.api.deps import DB, Ctx
from app.core.errors import NotFoundError, UnprocessableError
from app.models import AdsDataSyncState, AdsEntity
from app.schemas import ads_data as s
from app.services.ads import hierarchy
from app.services.common import utcnow

router = APIRouter(prefix="/ads/data", tags=["ads data"])

Level = Literal["campaign", "adset", "ad"]
CHILD = {"campaign": "adset", "adset": "ad"}
PARENT_COLUMN = {"adset": AdsEntity.campaign_id, "ad": AdsEntity.adset_id}


def _range(since: date | None, until: date | None) -> tuple[date, date]:
    until = until or utcnow().date()
    since = since or until - timedelta(days=29)
    if since > until:
        raise UnprocessableError("The start date is after the end date.", details={"field": "since"})
    if (until - since).days >= hierarchy.MAX_RANGE_DAYS:
        raise UnprocessableError(f"Choose a range of at most {hierarchy.MAX_RANGE_DAYS} days.", details={"field": "since"})
    return since, until


def _account_out(db, state: AdsDataSyncState, since: date, until: date, with_metrics: bool = True) -> s.AdsDataAccountOut:
    metrics = hierarchy.range_metrics(db, "account", [state.account_id], since, until).get(state.account_id) if with_metrics else None
    return s.AdsDataAccountOut(
        account_id=state.account_id, currency=state.currency, state=hierarchy.freshness(state),
        coverage=hierarchy.coverage(state, since, until), insights_from=state.insights_from, insights_through=state.insights_through,
        attempted_at=state.attempted_at, completed_at=state.completed_at,
        counts={k: int(v) for k, v in (state.counts or {}).items() if isinstance(v, int)},
        problems=[s.AdsDataProblemOut(level=str(p.get("level")), stage=str(p.get("stage")), error=str(p.get("error")))
                  for p in (state.problems or []) if isinstance(p, dict)],
        metrics=s.RangeMetricsOut(**metrics) if metrics else None)


def _entity_out(row: AdsEntity, metrics: dict | None, children: int) -> s.AdsDataEntityOut:
    return s.AdsDataEntityOut(
        level=row.level, id=row.meta_id, account_id=row.account_id, campaign_id=row.campaign_id, adset_id=row.adset_id, name=row.name,
        status=row.status, effective_status=row.effective_status, objective=row.objective,
        details={k: str(v) for k, v in (row.details or {}).items()}, last_seen_at=row.last_seen_at, children=children,
        metrics=s.RangeMetricsOut(**metrics) if metrics else None)


def _children(db, level: str, ids: list[str]) -> dict[str, int]:
    child = CHILD.get(level)
    if not child or not ids:
        return {}
    col = PARENT_COLUMN[child]
    return dict(db.execute(select(col, func.count()).where(AdsEntity.level == child, col.in_(ids)).group_by(col)).all())


@router.get("", response_model=s.AdsDataListOut, summary="Campaigns, ad sets or ads with metrics over a date range")
def list_level(db: DB, ctx: Ctx, level: Level = "campaign", parent_id: str | None = Query(None, alias="parentId", pattern=r"^[0-9]{1,32}$"),
               account_id: str | None = Query(None, alias="accountId", pattern=r"^[0-9]{1,32}$"),
               since: date | None = None, until: date | None = None,
               limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    since, until = _range(since, until)
    if level != "campaign" and parent_id is None:
        raise UnprocessableError("Choose the campaign or ad set to open.", details={"field": "parentId"})
    stmt = select(AdsEntity).where(AdsEntity.level == level)
    if parent_id is not None and level != "campaign":
        stmt = stmt.where(PARENT_COLUMN[level] == parent_id)
    if account_id is not None:
        stmt = stmt.where(AdsEntity.account_id == account_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(AdsEntity.effective_status.desc().nulls_last(), AdsEntity.name, AdsEntity.meta_id)
                           .limit(limit).offset(offset)))
    ids = [r.meta_id for r in rows]
    metrics = hierarchy.range_metrics(db, level, ids, since, until)
    children = _children(db, level, ids)
    states = db.scalars(select(AdsDataSyncState).order_by(AdsDataSyncState.account_id))
    return s.AdsDataListOut(
        since=since, until=until, total=total,
        accounts=[_account_out(db, st, since, until) for st in states if account_id is None or st.account_id == account_id],
        items=[_entity_out(r, metrics.get(r.meta_id), children.get(r.meta_id, 0)) for r in rows])


@router.get("/totals", response_model=s.AdsPeriodTotalsOut,
            summary="Ads totals over a date range, per currency, with coverage (M-9); default: last 30 complete days")
def period_totals(db: DB, ctx: Ctx, since: date | None = None, until: date | None = None):
    from app.services.dashboard_live import period as workspace_period

    default = since is None and until is None
    p = workspace_period(db, 30)
    if default:
        since, until = p.date_from, p.date_to
    else:
        since, until = _range(since, until)
    data = hierarchy.period_totals(db, since, until)
    return s.AdsPeriodTotalsOut(
        since=since, until=until, default_range=default, timezone=p.tz.key, complete=data["complete"],
        groups=[s.AdsPeriodGroupOut(currency=g["currency"], account_ids=g["account_ids"], coverage=g["coverage"],
                                    metrics=s.RangeMetricsOut(**g["metrics"]) if g["metrics"] else None) for g in data["groups"]],
        accounts=[_account_out(db, st, since, until, with_metrics=False) for st in data["states"]])


@router.get("/{level}/{meta_id}", response_model=s.AdsDataDetailOut, summary="One campaign, ad set or ad with its daily series")
def detail(db: DB, ctx: Ctx, level: Level, meta_id: str = Path(pattern=r"^[0-9]{1,32}$"),
           since: date | None = None, until: date | None = None):
    since, until = _range(since, until)
    row = db.scalar(select(AdsEntity).where(AdsEntity.level == level, AdsEntity.meta_id == meta_id))
    if row is None:
        raise NotFoundError(level, meta_id)
    state = db.scalar(select(AdsDataSyncState).where(AdsDataSyncState.account_id == row.account_id))
    metrics = hierarchy.range_metrics(db, level, [meta_id], since, until).get(meta_id)
    days = hierarchy.daily_series(db, level, meta_id, since, until)
    account = _account_out(db, state, since, until, with_metrics=False) if state else s.AdsDataAccountOut(
        account_id=row.account_id, state="never", coverage="none")
    return s.AdsDataDetailOut(since=since, until=until, entity=_entity_out(row, metrics, _children(db, level, [meta_id]).get(meta_id, 0)),
                              account=account, days=[s.AdsDataDayOut(**d) for d in days])
