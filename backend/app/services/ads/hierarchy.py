"""ADS-DATA-1: full Meta Ads hierarchy and daily insights, read-only (GET only).

The legacy AdMarketer pull (``meta/all_ads.py``) keeps one record per campaign for the existing reports. This
module reads, beside it and without changing it, every campaign, ad set and ad of each synced ad account (all
pages) and daily insights at account, campaign, ad set and ad level (``time_increment=1``), so any date range can
be answered from stored days.

Rules:

- **Paged**: every list follows ``paging.cursors.after`` while Meta returns ``paging.next``. A list longer than
  ``MAX_PAGES`` pages is stored as far as it was read and the account is marked ``partial`` (never silently cut).
- **Idempotent**: a re-read of a day window replaces the stored rows of that window and level.
- **Resumable**: the backfill runs oldest to newest in ``CHUNK_DAYS`` windows, at most ``MAX_CHUNKS_PER_RUN`` per
  run; ``insights_through`` records where it got to, so the next run continues. The last ``RESYNC_DAYS`` days are
  always read again (Meta revises recent numbers).
- **Honest state**: a failed level is recorded in ``problems`` and makes the account ``partial`` (some data) or
  ``failed`` (none); readers never show a missing number as 0.
- **Non-additive metrics**: ``reach`` is stored per day and never summed into a range.

Meta API usage (Marketing API, read): ``act_<id>/campaigns``, ``act_<id>/adsets``, ``act_<id>/ads`` and
``act_<id>/insights`` with ``level``, ``time_increment=1`` and ``time_range``. Mock-tested only; the live response
shape is not yet verified against real Meta.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.tenancy import active_workspace
from app.models import AdsDataSyncState, AdsEntity, AdsInsightDaily
from app.services.common import utcnow

from .meta.client import MetaApiError

logger = logging.getLogger("nadia.ads.hierarchy")

PAGE_LIMIT = 200
MAX_PAGES = 50                 # 10,000 objects per list; beyond that the account is "partial"
CHUNK_DAYS = 30
MAX_CHUNKS_PER_RUN = 4         # a 90-day backfill completes in one run; longer ones resume next run
RESYNC_DAYS = 3
DEFAULT_BACKFILL_DAYS = 90
STALE_AFTER = timedelta(hours=26)

ENTITY_FIELDS = {
    "campaign": "id,name,status,effective_status,objective,created_time,start_time,stop_time,daily_budget,lifetime_budget,"
                "buying_type",
    "adset": "id,name,status,effective_status,campaign_id,created_time,start_time,end_time,daily_budget,lifetime_budget,"
             "optimization_goal,billing_event,bid_strategy",
    "ad": "id,name,status,effective_status,campaign_id,adset_id,created_time",
}
EDGES = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}
DETAIL_KEYS = ("created_time", "start_time", "stop_time", "end_time", "daily_budget", "lifetime_budget", "buying_type",
               "optimization_goal", "billing_event", "bid_strategy")
INSIGHT_FIELDS = "date_start,account_id,campaign_id,adset_id,ad_id,impressions,reach,clicks,inline_link_clicks,spend,actions"
LEVELS = ("account", "campaign", "adset", "ad")
LEAD_ACTIONS = ("lead", "onsite_conversion.lead_grouped", "offsite_conversion.fb_pixel_lead")


class Truncated(Exception):
    """A list had more pages than ``MAX_PAGES``; what was read is kept."""


@dataclass
class AccountResult:
    account_id: str
    counts: dict[str, int] = field(default_factory=dict)
    problems: list[dict] = field(default_factory=list)
    stored_any: bool = False


# ------------------------------------------------------------------------------------------------ reads
def paged(client, path: str, params: dict[str, Any], problems: list[dict] | None = None, *, label: str = "") -> list[dict]:
    """Every row of a Graph list, following ``paging.cursors.after``. Raises :class:`Truncated` past MAX_PAGES."""
    rows: list[dict] = []
    query = {**params, "limit": PAGE_LIMIT}
    for _ in range(MAX_PAGES):
        data = client.get(path, query)
        rows.extend(r for r in data.get("data", []) if isinstance(r, dict))
        paging = data.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not paging.get("next") or not after:
            return rows
        query = {**query, "after": after}
    raise Truncated(rows)


def _digits(value: object) -> str | None:
    text = str(value or "").removeprefix("act_")
    return text if text.isascii() and text.isdigit() and len(text) <= 32 else None


def _int(value: object) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _money(value: object) -> Decimal:
    try:
        return Decimal(str(value or "0")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def actions_of(rows: object) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("action_type"):
            out[str(row["action_type"])[:80]] = out.get(str(row["action_type"])[:80], 0) + _int(row.get("value"))
    return out


def leads_of(actions: dict[str, int]) -> int:
    """Meta reports the same lead under several action types: take the first present, never their sum."""
    return next((actions[k] for k in LEAD_ACTIONS if k in actions), 0)


# ------------------------------------------------------------------------------------------- entities
def sync_entities(db: Session, client, account: str, result: AccountResult, now: datetime) -> None:
    for level in ("campaign", "adset", "ad"):
        try:
            rows, truncated = paged(client, f"act_{account}/{EDGES[level]}", {"fields": ENTITY_FIELDS[level]}), False
        except Truncated as exc:
            rows, truncated = exc.args[0], True
        except MetaApiError as exc:
            result.problems.append({"level": level, "stage": "entities", "error": _error_code(exc)})
            continue
        if truncated:
            result.problems.append({"level": level, "stage": "entities", "error": "too_many_pages"})
        values = []
        for row in rows:
            meta_id = _digits(row.get("id"))
            if not meta_id:
                continue
            values.append({
                "workspace_id": active_workspace(db), "level": level, "meta_id": meta_id, "account_id": account,
                "campaign_id": meta_id if level == "campaign" else _digits(row.get("campaign_id")),
                "adset_id": meta_id if level == "adset" else _digits(row.get("adset_id")),
                "name": str(row.get("name") or "")[:500] or None, "status": (row.get("status") or None),
                "effective_status": (row.get("effective_status") or None), "objective": row.get("objective") or None,
                "details": {k: row[k] for k in DETAIL_KEYS if row.get(k) not in (None, "")}, "last_seen_at": now,
            })
        for start in range(0, len(values), 500):
            chunk = values[start:start + 500]
            stmt = insert(AdsEntity).values(chunk)
            db.execute(stmt.on_conflict_do_update(
                index_elements=["workspace_id", "level", "meta_id"],
                set_={c: stmt.excluded[c] for c in ("account_id", "campaign_id", "adset_id", "name", "status", "effective_status",
                                                     "objective", "details", "last_seen_at")} | {"updated_at": now}))
        result.counts[f"{level}s"] = len(values)
        result.stored_any = result.stored_any or bool(values)


# ------------------------------------------------------------------------------------------- insights
def windows(state: AdsDataSyncState, today: date) -> list[tuple[date, date]]:
    """The day windows this run reads: the backfill continuing from ``insights_through`` (bounded), then the
    always-refreshed recent days. Oldest first, no overlap."""
    since = state.backfill_since or today - timedelta(days=DEFAULT_BACKFILL_DAYS)
    start = since if state.insights_through is None else max(since, state.insights_through + timedelta(days=1))
    recent = today - timedelta(days=RESYNC_DAYS - 1)
    start = min(start, recent)
    out: list[tuple[date, date]] = []
    while start <= today and len(out) < MAX_CHUNKS_PER_RUN:
        end = min(start + timedelta(days=CHUNK_DAYS - 1), today)
        out.append((start, end))
        start = end + timedelta(days=1)
    if out and out[-1][1] < recent:
        out.append((recent, today))  # the recent days are refreshed even while a long backfill is still going
    return out


def sync_insights(db: Session, client, account: str, window: tuple[date, date], result: AccountResult, now: datetime) -> bool:
    """Read one window at every level and replace the stored days. True when every level was read in full."""
    since, until = window
    complete = True
    for level in LEVELS:
        params = {"level": level, "time_increment": 1, "fields": INSIGHT_FIELDS,
                  "time_range": json.dumps({"since": since.isoformat(), "until": until.isoformat()})}
        try:
            rows = paged(client, f"act_{account}/insights", params)
        except Truncated:
            result.problems.append({"level": level, "stage": "insights", "error": "too_many_pages", "window": since.isoformat()})
            complete = False
            continue  # never replace stored days with a cut-off read
        except MetaApiError as exc:
            result.problems.append({"level": level, "stage": "insights", "error": _error_code(exc), "window": since.isoformat()})
            complete = False
            continue
        values = []
        for row in rows:
            day = _day(row.get("date_start"))
            meta_id = account if level == "account" else _digits(row.get(f"{level}_id"))
            if day is None or meta_id is None or not since <= day <= until:
                continue
            actions = actions_of(row.get("actions"))
            reach = row.get("reach")
            values.append({
                "workspace_id": active_workspace(db), "level": level, "meta_id": meta_id, "account_id": account,
                "campaign_id": _digits(row.get("campaign_id")), "adset_id": _digits(row.get("adset_id")), "day": day,
                "impressions": _int(row.get("impressions")), "clicks": _int(row.get("clicks")),
                "link_clicks": _int(row.get("inline_link_clicks")), "leads": leads_of(actions), "spend": _money(row.get("spend")),
                "reach": _int(reach) if reach not in (None, "") else None, "actions": actions, "synced_at": now,
            })
        db.execute(delete(AdsInsightDaily).where(AdsInsightDaily.account_id == account, AdsInsightDaily.level == level,
                                                 AdsInsightDaily.day >= since, AdsInsightDaily.day <= until))
        for start in range(0, len(values), 500):
            db.execute(insert(AdsInsightDaily).values(values[start:start + 500]))
        result.counts[f"{level}_days"] = result.counts.get(f"{level}_days", 0) + len(values)
        result.stored_any = result.stored_any or bool(values)
    return complete


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _error_code(exc: MetaApiError) -> str:
    if exc.rate_limited:
        return "rate_limited"
    return f"meta_{exc.code}" if exc.code is not None else "meta_error"


# ------------------------------------------------------------------------------------------- driver
def accounts_for(settings, client) -> list[str]:
    ids = [a for a in (_digits(x) for x in settings.meta_ads_account_ids) if a]
    if ids:
        return ids
    try:
        rows = paged(client, "me/adaccounts", {"fields": "id,account_id"})
    except Truncated as exc:
        rows = exc.args[0]
    return [a for a in (_digits(r.get("account_id") or r.get("id")) for r in rows) if a]


def state_for(db: Session, account: str) -> AdsDataSyncState:
    row = db.scalar(select(AdsDataSyncState).where(AdsDataSyncState.account_id == account))
    if row is None:
        row = AdsDataSyncState(workspace_id=active_workspace(db), account_id=account, state="never", counts={}, problems=[])
        db.add(row)
        db.flush()
    return row


def sync_account(db: Session, client, account: str, *, today: date | None = None, now: datetime | None = None) -> AccountResult:
    now = now or utcnow()
    today = today or now.astimezone(timezone.utc).date()
    state = state_for(db, account)
    if state.backfill_since is None:
        state.backfill_since = today - timedelta(days=DEFAULT_BACKFILL_DAYS)
    result = AccountResult(account)
    state.attempted_at = now
    try:
        currency = str(client.get(f"act_{account}", {"fields": "currency"}).get("currency") or "")[:8]
        state.currency = currency.upper() if currency.isalpha() else state.currency
    except MetaApiError as exc:
        result.problems.append({"level": "account", "stage": "entities", "error": _error_code(exc)})
    sync_entities(db, client, account, result, now)
    reached = state.insights_through
    for window in windows(state, today):
        ok = sync_insights(db, client, account, window, result, now)
        contiguous = reached is None or window[0] <= reached + timedelta(days=1)
        if ok and contiguous:
            if state.insights_from is None or window[0] < state.insights_from:
                state.insights_from = window[0]
            reached = max(reached or window[1], window[1])
        elif not ok and contiguous:
            break  # resume from this window next run (never skip a gap)
        # a recent-days refresh beyond an unfinished backfill is stored but does not move ``insights_through``
    state.insights_through = reached
    backfilled = reached is not None and reached >= today
    state.problems = result.problems[:50]
    state.counts = result.counts
    if not result.problems and backfilled:
        state.state, state.completed_at = "complete", now
    elif result.stored_any or state.completed_at is not None:
        state.state = "partial"
    else:
        state.state = "failed"
    return result


def run(db: Session, settings, client, workspace_id: str, *, today: date | None = None) -> dict[str, Any]:
    """Sync every ad account the workspace's credential covers. Never raises for a Meta error: the per-account
    state records it. Called inside a SAVEPOINT by ``sync.execute_run`` after the legacy pull."""
    if active_workspace(db) != workspace_id:
        raise RuntimeError("the session must be bound to the syncing workspace")
    out: dict[str, Any] = {}
    try:
        accounts = accounts_for(settings, client)
    except MetaApiError as exc:
        return {"error": _error_code(exc)}
    for account in accounts:
        result = sync_account(db, client, account, today=today)
        out[account] = {"state": state_for(db, account).state, **result.counts, "problems": len(result.problems)}
    return out


# ------------------------------------------------------------------------------------------- reads (API)
MAX_RANGE_DAYS = 400
ADDITIVE = ("impressions", "clicks", "link_clicks", "leads", "spend")


def freshness(state: AdsDataSyncState | None, now: datetime | None = None) -> str:
    """never / complete / partial / failed / stale — what a reader may claim about the stored numbers."""
    if state is None or state.state == "never":
        return "never"
    if state.state == "complete" and state.completed_at is not None and (now or utcnow()) - state.completed_at > STALE_AFTER:
        return "stale"
    return state.state


def coverage(state: AdsDataSyncState | None, since: date, until: date) -> str:
    """``full`` when every level was read for every day of the range, ``partial`` when only some, else ``none``."""
    if state is None or state.insights_from is None or state.insights_through is None:
        return "none"
    if state.insights_from <= since and state.insights_through >= until:
        return "full"
    if state.insights_through < since or state.insights_from > until:
        return "none"
    return "partial"


def derived(m: dict[str, Any]) -> dict[str, Any]:
    imp, clicks, leads, spend = m["impressions"], m["clicks"], m["leads"], Decimal(m["spend"])
    m["ctr"] = round(clicks * 100 / imp, 2) if imp else None
    m["cpc"] = float(round(spend / clicks, 2)) if clicks else None
    m["cpm"] = float(round(spend * 1000 / imp, 2)) if imp else None
    m["cpl"] = float(round(spend / leads, 2)) if leads else None
    m["spend"] = float(spend)
    return m


def range_metrics(db: Session, level: str, ids: list[str] | None, since: date, until: date, account: str | None = None) -> dict[str, dict]:
    """Per Meta object: additive sums over the range, ratios from the sums, and reach only for a one-day range
    (``reachStatus`` = ``not_additive`` otherwise: summing daily unique people overcounts)."""
    from sqlalchemy import func as f

    cols = [f.coalesce(f.sum(getattr(AdsInsightDaily, c)), 0).label(c) for c in ADDITIVE]
    stmt = (select(AdsInsightDaily.meta_id, f.count().label("days"), f.max(AdsInsightDaily.reach).label("reach"), *cols)
            .where(AdsInsightDaily.level == level, AdsInsightDaily.day >= since, AdsInsightDaily.day <= until)
            .group_by(AdsInsightDaily.meta_id))
    if ids is not None:
        stmt = stmt.where(AdsInsightDaily.meta_id.in_(ids))
    if account is not None:
        stmt = stmt.where(AdsInsightDaily.account_id == account)
    out: dict[str, dict] = {}
    one_day = since == until
    for row in db.execute(stmt):
        m = derived({c: getattr(row, c) for c in ADDITIVE})
        m["daysWithData"] = row.days
        m["reach"] = row.reach if one_day else None
        m["reachStatus"] = ("reported" if row.reach is not None else "unavailable") if one_day else "not_additive"
        out[row.meta_id] = m
    return out


def daily_series(db: Session, level: str, meta_id: str, since: date, until: date) -> list[dict[str, Any]]:
    rows = db.scalars(select(AdsInsightDaily).where(AdsInsightDaily.level == level, AdsInsightDaily.meta_id == meta_id,
                                                    AdsInsightDaily.day >= since, AdsInsightDaily.day <= until)
                      .order_by(AdsInsightDaily.day))
    return [derived({"day": r.day, **{c: getattr(r, c) for c in ADDITIVE}}) | {"reach": r.reach} for r in rows]


COVERAGE_RANK = {"full": 2, "partial": 1, "none": 0}


def period_totals(db: Session, since: date, until: date, now: datetime | None = None) -> dict[str, Any]:
    """M-9 (Ads screens): workspace totals over ``since``..``until`` (inclusive calendar days as Meta reports them, in
    each ad account's own timezone) from the stored account-level daily rows. Amounts are grouped by the account's
    currency and never added across currencies. Reach counts unique people: reported only for one account and one day,
    otherwise ``not_additive`` (null). Each group states the weakest coverage of its accounts, so a range the sync has
    not fully read is never shown as complete; an account with no stored day in the range adds nothing (not zero)."""
    states = list(db.scalars(select(AdsDataSyncState).order_by(AdsDataSyncState.account_id)))
    per_account = range_metrics(db, "account", [st.account_id for st in states], since, until) if states else {}
    groups: dict[str | None, dict[str, Any]] = {}
    for st in states:
        g = groups.setdefault(st.currency, {"currency": st.currency, "account_ids": [], "coverage": "full", "sums": None,
                                            "days_with_data": 0, "reach": None})
        g["account_ids"].append(st.account_id)
        cov = coverage(st, since, until)
        if COVERAGE_RANK[cov] < COVERAGE_RANK[g["coverage"]]:
            g["coverage"] = cov
        m = per_account.get(st.account_id)
        if m is None:
            continue
        sums = g["sums"] or {c: (Decimal(0) if c == "spend" else 0) for c in ADDITIVE}
        for c in ADDITIVE:
            sums[c] += Decimal(str(m[c])) if c == "spend" else m[c]
        g["sums"] = sums
        g["days_with_data"] = max(g["days_with_data"], m["daysWithData"])
        g["reach"] = m.get("reach")
    out = []
    for g in groups.values():
        metrics = None
        if g["sums"] is not None:
            metrics = derived(dict(g["sums"]))
            one = len(g["account_ids"]) == 1 and since == until
            metrics["reach"] = g["reach"] if one else None
            metrics["reachStatus"] = ("reported" if g["reach"] is not None else "unavailable") if one else "not_additive"
            metrics["daysWithData"] = g["days_with_data"]
        out.append({"currency": g["currency"], "account_ids": g["account_ids"], "coverage": g["coverage"], "metrics": metrics})
    out.sort(key=lambda g: (g["currency"] is None, g["currency"] or ""))
    return {"groups": out, "states": states,
            "complete": bool(states) and all(g["coverage"] == "full" for g in out)
            and all(freshness(st, now) == "complete" for st in states)}

