"""Live performance report (Batch 14, P1-2; P2-3 AC-a): one period's figures, computed by the server at request time.

Nothing here is new arithmetic: every figure comes from a service whose definitions are already documented and tested
against the source tables. Organic figures and leads: ``dashboard_live.metrics`` (docs/METRICS.md §3.1). Ads:
``hierarchy.period_totals`` over the same dates (ADS-DATA-1's stored daily rows; per currency, never added across
currencies; days as each ad account reports them). The report is ``ready`` only when at least one source has synced
data; otherwise ``no_data`` and it shows no figures. Sample (demo) rows are never read: a live workspace only sees its
own synced rows.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime

from sqlalchemy.orm import Session

from app.schemas import reports_live as s
from app.schemas.ads_data import AdsPeriodGroupOut, RangeMetricsOut
from app.services import dashboard_live
from app.services.ads import hierarchy
from app.services.ads.exports import _safe_cell

NOTE = ("Computed when you open it, from the data NADIA synced. Instagram and Facebook figures are per account and never "
        "added together; ads are per currency over the same dates (each ad account's own day); a missing figure is shown "
        "as unavailable, never as 0.")


def live_report(db: Session, *, days: int, now: datetime | None = None,
                period: dashboard_live.Period | None = None) -> s.LiveReportOut:
    """``period`` (P2-3, saved live reports): explicit dates instead of the last ``days`` complete days."""
    now = now or dashboard_live._now()
    m = dashboard_live.metrics(db, days=days, now=now, p=period)
    totals = hierarchy.period_totals(db, m.period.date_from, m.period.date_to, now)
    groups = [AdsPeriodGroupOut(currency=g["currency"], account_ids=g["account_ids"], coverage=g["coverage"],
                                metrics=RangeMetricsOut(**g["metrics"]) if g["metrics"] else None) for g in totals["groups"]]
    has_data = any(src.last_synced_at for src in m.sources) or any(g.metrics for g in groups)
    return s.LiveReportOut(status="ready" if has_data else "no_data", period=m.period, generated_at=now, sources=m.sources,
                           organic=m.organic, ads=s.LiveReportAdsOut(complete=totals["complete"], groups=groups), leads=m.leads,
                           note=NOTE)


CSV_HEADER = ["section", "source", "metric", "value", "status", "currency", "period_from", "period_to"]
ORGANIC_FIELDS = ("followers", "new_followers", "reach", "views", "interactions", "engagement_rate")
ADS_FIELDS = ("impressions", "clicks", "link_clicks", "leads", "spend", "ctr", "cpc", "cpm", "cpl")
LEAD_FIELDS = ("total", "instagram_conversations", "ad_lead_submissions", "ad_lead_people", "duplicate_submissions",
               "ad_leads_facebook", "ad_leads_instagram", "ad_leads_platform_unknown", "strongly_qualified")


def _cell(value: float | int | None) -> object:
    if value is None:
        return ""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def report_rows(r: s.LiveReportOut) -> list[list[object]]:
    """The report as rows: one per figure, with its status. A missing value is an empty cell with its status, never 0."""
    p0, p1 = r.period.date_from.isoformat(), r.period.date_to.isoformat()
    rows: list[list[object]] = []
    for o in r.organic:
        for f in ORGANIC_FIELDS:
            metric = getattr(o, f)
            rows.append(["organic_" + o.platform, o.name or o.account_id, f, _cell(metric.value),
                         str(metric.status), "", p0, p1])
    for g in r.ads.groups:
        label = ", ".join(g.account_ids)
        for f in ADS_FIELDS:
            value = None if g.metrics is None else getattr(g.metrics, f)
            status = "no_data" if g.metrics is None else ("unavailable" if value is None else f"coverage_{g.coverage}")
            rows.append(["ads", label, f, _cell(value), status, g.currency or "", p0, p1])
    for f in LEAD_FIELDS:
        metric = getattr(r.leads, f)
        rows.append(["leads", "all", f, _cell(metric.value), str(metric.status), "", p0, p1])
    return rows


def report_csv(r: s.LiveReportOut) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_HEADER)
    for row in report_rows(r):
        w.writerow([_safe_cell(c) for c in row])
    return out.getvalue()
