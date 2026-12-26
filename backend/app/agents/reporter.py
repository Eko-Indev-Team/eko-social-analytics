"""``reporter`` — the daily end-of-day and weekly report (agent #8 in docs/AGENTS_PLAN.md). L2 by default: it only
sends to the team.

Meta insights are stored as lifetime totals only, so the spend *in a period* is the difference between two spend
readings. Since 2026-12-25 the ``ads_watchdog`` alone records those readings (``spendObservation`` in its runs; one
owner for ad spend, docs/AGENTS_PLAN.md §2b ③); this agent reads them, plus the ones it recorded itself before. With
the Ads watchdog off, period spend is not shown and the report says so. Every 30 minutes it checks whether a report is
due. When a report slot has passed and that report was not sent yet (daily at ``dailyAt``, default 19:00 IST;
weekly on ``weeklyDay`` at ``weeklyAt``, default Fri 17:00 IST) it builds the report from NADIA's own data only:

* leads by platform (Facebook / Instagram) and by origin (lead form, comment, DM, …) — ``ads_leads`` + real ``leads``;
* qualified leads (SBI strong / ESAF strong, ``app.services.qualification``; the rules are not changed here);
* Total spent with the Facebook / Instagram split, and cost per ad lead per platform (period and lifetime);
* top ads (by leads in the period) and top posts (Instagram media + Facebook Page posts by interactions, last 7 days);
* agent actions approved, done automatically, rejected and pending; issues raised by ``ops_watchdog``;
* Facebook Page growth when a Page is connected;
* weekly only: the funnel and goal numbers of the latest ``funnel_roi`` run, quoted as they are (since 2026-12-25 the
  Reporter alone sends reports; Funnel ROI only alerts when the goal is off track);
* weekly only: this week's targets (spend, leads, applications, CSPs) published by the latest ``goal_keeper`` run.

The text comes from editable templates (``template`` with ``{sections}``, ``subjectTemplate``, ``fridayWinTemplate``);
no AI (owner decision). It proposes ``send_email_report`` (low risk, internal recipients only) and, when a Google Sheets
service account and a sheet id are configured, ``update_tracker_sheet`` (always needs approval).
``GET /agents/reporter/preview?kind=daily|weekly`` renders the same report without sending it.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import (
    AdsLead, AdsMetaAd, AdsSyncRun, AgentAction, AgentRun, FacebookPage, FacebookPageDaily, FacebookPost, InstagramConnection,
    InstagramMedia, InstagramMediaInsight, Lead, TeamMember,
)
from app.models.enums import IgConnectionStatus
from app.services.ads import platform_split
from app.services.common import IST
from app.services.qualification import QUALIFIED_STATUSES
from app.services.unified import AD_SOURCE_LABELS, IG_SOURCE_LABELS, _parse_meta_time

from . import tools_reporting
from .base import Agent, AgentContext, ProposedAction
from .knowledge import Knowledge, ensure_seeded, for_agent

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
KINDS = ("daily", "weekly")
SECTION_KEYS = ("leads", "qualified", "spend", "topAds", "topPosts", "agentActions", "issues", "facebookPage", "funnel", "targets")
SECTION_TITLES = {"leads": "Leads", "qualified": "Qualified leads", "spend": "Spend and cost per lead", "topAds": "Top ads",
                  "topPosts": "Top posts (last 7 days)", "agentActions": "Agent actions", "issues": "Issues (Ops watchdog)",
                  "facebookPage": "Facebook Page growth", "funnel": "Funnel and goal (from Funnel ROI)",
                  "targets": "This week's targets (from Goal Keeper)"}
SHEET_HEADER = ["Key", "Report", "Period", "Generated (IST)", "Leads", "Facebook leads", "Instagram leads", "Qualified", "SBI strong",
                "ESAF strong", "Spent in period (INR)", "Total spent, lifetime (INR)", "CPL Facebook (INR)", "CPL Instagram (INR)",
                "Agent actions approved", "Agent actions pending", "Ops issues"]
OBSERVATION_TOLERANCE = timedelta(hours=12)

DEFAULT_SETTINGS: dict[str, Any] = {
    "recipients": [],                       # empty = active Owners and Admins
    "dailyEnabled": True, "dailyAt": "19:00",
    "weeklyEnabled": True, "weeklyDay": "fri", "weeklyAt": "17:00",
    "sections": {k: True for k in SECTION_KEYS},
    "subjectTemplate": "NADIA {report} report: {period}",
    "template": ("Hello team,\n\nHere is the NADIA {report} report for {period}.\n\n{sections}\n\n{friday_win}\n\n"
                 "All numbers come from NADIA's own data. Meta ads last synced: {meta_synced}.\nSent by the NADIA Reporter agent."),
    "fridayWinTemplate": "Friday win: {leads} leads this week ({leads_delta} vs last week), {qualified} qualified. Best ad: {top_ad}.",
    "fridayWinTemplateHi": "शुक्रवार की जीत: इस हफ़्ते {leads} लीड ({leads_delta} पिछले हफ़्ते के मुकाबले), {qualified} योग्य। सबसे अच्छा विज्ञापन: {top_ad}।",
    "language": "en",                      # en | hi | both (the Friday win line)
    "sheetId": "",
    "sheetTab": "NADIA tracker",
}


# ============================================================================================ helpers
def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _hhmm(text: Any, default: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(text or ""))
    if not m or not (0 <= int(m.group(1)) < 24 and 0 <= int(m.group(2)) < 60):
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", default)
    return int(m.group(1)), int(m.group(2))  # type: ignore[union-attr]


def _fill(template: str, values: dict[str, Any]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def money(value: float | None) -> str:
    return "—" if value is None else f"₹{value:,.2f}"


def _num(value: Any) -> str:
    return "—" if value is None else f"{value:,}" if isinstance(value, int) else str(value)


def _delta(now: int | float | None, before: int | float | None, *, is_money: bool = False) -> str:
    if now is None or before is None:
        return "n/a"
    d = now - before
    sign = "+" if d > 0 else "−" if d < 0 else "±"
    return f"{sign}{money(abs(d)) if is_money else _num(abs(int(d)) if float(d).is_integer() else round(abs(d), 2))}"


def _ratio(spend: float | None, leads: int | None) -> float | None:
    return round(spend / leads, 2) if spend is not None and leads else None


def settings_of(agent_row: Any) -> dict[str, Any]:
    stored = dict(getattr(agent_row, "settings", None) or {})
    merged = {**DEFAULT_SETTINGS, **stored}
    merged["sections"] = {**DEFAULT_SETTINGS["sections"], **(stored.get("sections") or {})}
    return merged


# The report wording lives in the reporter's OWN knowledge base (settings key → entry key, body {"text"}).
KNOWLEDGE_KEYS = {"subjectTemplate": "template.subject", "template": "template.body", "fridayWinTemplate": "template.friday_win",
                  "fridayWinTemplateHi": "template.friday_win_hi"}


def with_knowledge(cfg: dict[str, Any], kb: Knowledge) -> dict[str, Any]:
    """``cfg`` with the wording read from the knowledge base (the code default when an entry is missing)."""
    out = dict(cfg)
    for setting, key in KNOWLEDGE_KEYS.items():
        out[setting] = str((kb.body(key, {}) or {}).get("text") or DEFAULT_SETTINGS[setting])
    return out


def period_of(kind: str, now: datetime, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Daily = today (IST) so far; weekly = the 7 IST days ending today, plus the 7 days before for week-over-week."""
    local = now.astimezone(IST)
    today = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if kind == "weekly":
        start = today - timedelta(days=6)
        iso = local.isocalendar()
        return {"kind": kind, "start": start.isoformat(), "end": now.isoformat(), "previousStart": (start - timedelta(days=7)).isoformat(),
                "label": f"{start:%d %b} – {local:%d %b %Y}", "key": f"weekly:{iso[0]}-W{iso[1]:02d}"}
    return {"kind": "daily", "start": today.isoformat(), "end": now.isoformat(), "previousStart": None,
            "label": f"{local:%a %d %b %Y}", "key": f"daily:{local:%Y-%m-%d}"}


# ====================================================================================== the numbers
def _lead_rows(db: Session) -> list[tuple[datetime | None, str, str, str | None]]:
    """(created_at, platform, origin label, qualification status) for real Instagram leads and Meta lead-form leads."""
    rows: list[tuple[datetime | None, str, str, str | None]] = []
    for created, source, qualification in db.execute(select(Lead.created_at, Lead.source, Lead.qualification_status).where(Lead.is_demo.is_(False))):
        rows.append((created, "instagram", IG_SOURCE_LABELS.get(str(getattr(source, "value", source)), "Instagram"), qualification))
    for created, platform, qualification in db.execute(select(AdsLead.created_time, AdsLead.platform, AdsLead.qualification_status)):
        rows.append((_parse_meta_time(created), platform or "unknown", AD_SOURCE_LABELS.get(platform, AD_SOURCE_LABELS[None]), qualification))
    return rows


def _lead_summary(rows, start: datetime, end: datetime) -> dict[str, Any]:
    picked = [r for r in rows if r[0] is not None and start <= r[0] <= end]
    by_platform = {"facebook": 0, "instagram": 0, "unknown": 0}
    by_origin: dict[str, int] = {}
    ad_leads = {"facebook": 0, "instagram": 0, "unknown": 0}
    for _at, platform, origin, _q in picked:
        by_platform[platform if platform in by_platform else "unknown"] += 1
        by_origin[origin] = by_origin.get(origin, 0) + 1
        if "lead form" in origin:
            ad_leads[platform if platform in ad_leads else "unknown"] += 1
    sbi = sum(1 for r in picked if r[3] == "sbi_strong")
    esaf = sum(1 for r in picked if r[3] == "esaf_strong")
    qualified = sum(1 for r in picked if r[3] in QUALIFIED_STATUSES)  # = sbi_strong + esaf_strong (app.services.qualification)
    return {"total": len(picked), "byPlatform": by_platform, "byOrigin": dict(sorted(by_origin.items(), key=lambda kv: (-kv[1], kv[0]))),
            "adLeads": ad_leads, "qualified": {"total": qualified, "sbiStrong": sbi, "esafStrong": esaf}}


def spend_observation(db: Session, now: datetime) -> dict[str, Any] | None:
    ads = list(db.execute(select(AdsMetaAd.metrics, AdsMetaAd.breakdowns)))
    if not ads:
        return None
    split = platform_split.empty_totals()
    total = 0.0
    for metrics, breakdowns in ads:
        try:
            total += float((metrics or {}).get("spend") or 0)
        except (TypeError, ValueError):
            pass
        platform_split.add_breakdown(split, (breakdowns or {}).get("platform"))
    return {"at": now.isoformat(), "total": round(total, 2), "facebook": round(split["facebook"]["spend"], 2),
            "instagram": round(split["instagram"]["spend"], 2)}


# Spend readings: recorded by the ads_watchdog since 2026-12-25; the reporter's own from before are still read.
SPEND_RECORDERS = ("ads_watchdog", "reporter")


def observations(db: Session, keys: tuple[str, ...] = SPEND_RECORDERS, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    rows = db.execute(select(AgentRun.started_at, AgentRun.context_snapshot["spendObservation"]).where(
        AgentRun.agent_key.in_(keys), AgentRun.status == "succeeded", AgentRun.started_at >= now - timedelta(days=16)).order_by(AgentRun.started_at))
    out = [obs for _at, obs in rows if isinstance(obs, dict) and obs.get("total") is not None]
    return sorted(out, key=lambda o: str(o.get("at") or ""))


def _baseline(history: list[dict[str, Any]], at: datetime) -> dict[str, Any] | None:
    """The last observation at or before ``at`` and not older than 12 h before it."""
    best = None
    for obs in history:
        when = _dt(obs.get("at"))
        if when is not None and at - OBSERVATION_TOLERANCE <= when <= at:
            best = obs
    return best


def _diff(now_obs: dict[str, Any] | None, base: dict[str, Any] | None) -> dict[str, float] | None:
    if not now_obs or not base:
        return None
    return {k: round(max(0.0, float(now_obs.get(k) or 0) - float(base.get(k) or 0)), 2) for k in ("total", "facebook", "instagram")}


def build_report(db: Session, settings: Settings, kind: str, now: datetime, history: list[dict[str, Any]],
                 current: dict[str, Any] | None) -> dict[str, Any]:
    """Deterministic numbers for one report. Everything is read through the workspace-bound session."""
    period = period_of(kind, now)
    start, end = _dt(period["start"]), now
    assert start is not None
    notes: list[str] = []
    rows = _lead_rows(db)
    leads = _lead_summary(rows, start, end)
    previous = _lead_summary(rows, start - timedelta(days=7), start - timedelta(microseconds=1)) if kind == "weekly" else None

    # Spend: lifetime split + spend in the period from the ads_watchdog's spend readings.
    meta_synced = db.scalar(select(func.max(AdsSyncRun.finished_at)).where(AdsSyncRun.kind == "meta", AdsSyncRun.status == "succeeded"))
    lifetime_leads = {"facebook": 0, "instagram": 0}
    for platform, count in db.execute(select(AdsLead.platform, func.count()).where(AdsLead.platform.in_(("facebook", "instagram")))
                                      .group_by(AdsLead.platform)):
        lifetime_leads[platform] = int(count)
    spend: dict[str, Any] = {"available": current is not None, "metaSyncedAt": _iso(meta_synced), "lifetime": current,
                             "lifetimeLeads": lifetime_leads, "period": None, "previousPeriod": None, "baselineAt": None}
    if current is None:
        notes.append("No Meta ads data in NADIA: spend and cost per lead are not shown.")
    else:
        spend["lifetimeCpl"] = {p: _ratio(current[p], lifetime_leads[p]) for p in ("facebook", "instagram")}
        base = _baseline(history, start)
        spend["period"] = _diff(current, base)
        spend["baselineAt"] = base.get("at") if base else None
        if spend["period"] is None:
            notes.append("Spend for this period needs a spend reading from the Ads watchdog at the period start (Meta gives lifetime "
                         "totals only; switch the Ads watchdog on if it is off); lifetime totals are shown instead.")
        else:
            spend["periodCpl"] = {p: _ratio(spend["period"][p], leads["adLeads"][p]) for p in ("facebook", "instagram")}
        if kind == "weekly":
            spend["previousPeriod"] = _diff(base, _baseline(history, start - timedelta(days=7)))

    # Top ads by leads in the period.
    ads = {a.ad_id: a for a in db.scalars(select(AdsMetaAd))}
    per_ad: dict[str, int] = {}
    lifetime_per_ad: dict[str, int] = dict(db.execute(select(AdsLead.ad_id, func.count()).where(AdsLead.ad_id.is_not(None)).group_by(AdsLead.ad_id)).all())
    for ad_id, created in db.execute(select(AdsLead.ad_id, AdsLead.created_time).where(AdsLead.ad_id.is_not(None))):
        at = _parse_meta_time(created)
        if at is not None and start <= at <= end:
            per_ad[ad_id] = per_ad.get(ad_id, 0) + 1
    top_ads = []
    for ad_id, count in sorted(per_ad.items(), key=lambda kv: (-kv[1], kv[0]))[:5]:
        ad = ads.get(ad_id)
        try:
            ad_spend = round(float(((ad.metrics or {}) if ad else {}).get("spend") or 0), 2) if ad else None
        except (TypeError, ValueError):
            ad_spend = None
        top_ads.append({"adId": ad_id, "name": (ad.ad_name or ad.campaign_name) if ad else ad_id, "leads": count, "lifetimeSpend": ad_spend,
                        "lifetimeCpl": _ratio(ad_spend, lifetime_per_ad.get(ad_id))})

    # Top posts (last 7 days): Instagram media + Facebook Page posts by interactions.
    week_ago = now - timedelta(days=7)
    posts: list[dict[str, Any]] = []
    conns = [c.id for c in db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected))]
    media = list(db.scalars(select(InstagramMedia).where(InstagramMedia.connection_id.in_(conns), InstagramMedia.removed_at.is_(None),
                                                         InstagramMedia.posted_at >= week_ago))) if conns else []
    latest: dict[str, int] = {}
    if media:
        for row in db.scalars(select(InstagramMediaInsight).where(InstagramMediaInsight.media_id.in_([m.id for m in media]),
                                                                  InstagramMediaInsight.metric == "total_interactions",
                                                                  InstagramMediaInsight.status == "ok").order_by(InstagramMediaInsight.captured_at)):
            latest[row.media_id] = int(row.value or 0)
    for m in media:
        interactions = latest.get(m.id)
        if interactions is None and (m.like_count is not None or m.comments_count is not None):
            interactions = (m.like_count or 0) + (m.comments_count or 0)
        if interactions is not None:
            posts.append({"platform": "instagram", "id": m.id, "caption": (m.caption or "").strip()[:80], "permalink": m.permalink,
                          "interactions": interactions, "postedAt": _iso(m.posted_at)})
    pages = [p for p in db.scalars(select(FacebookPage).where(FacebookPage.status.in_(("connected", "action_required"))))]
    if pages:
        for post in db.scalars(select(FacebookPost).where(FacebookPost.page_id.in_([p.id for p in pages]), FacebookPost.status == "published",
                                                          FacebookPost.created_time >= week_ago)):
            parts = [post.likes, post.comments, post.shares]
            if any(v is not None for v in parts):
                posts.append({"platform": "facebook", "id": post.id, "caption": (post.message or "").strip()[:80], "permalink": post.permalink,
                              "interactions": sum(v or 0 for v in parts), "postedAt": _iso(post.created_time)})
    posts.sort(key=lambda p: (-p["interactions"], p["id"]))

    # Agent actions and Ops watchdog issues.
    acted = list(db.scalars(select(AgentAction).where((AgentAction.decided_at >= start) | (AgentAction.executed_at >= start))))
    in_period = lambda value: value is not None and start <= value <= end  # noqa: E731
    actions = {
        "approved": sum(1 for a in acted if a.decided_by and in_period(a.decided_at)
                        and a.status in ("approved", "modified", "executing", "done", "failed", "undone")),
        "autoDone": sum(1 for a in acted if not a.decided_by and a.status == "done" and in_period(a.executed_at)),
        "rejected": sum(1 for a in acted if a.status == "rejected" and in_period(a.decided_at)),
        "pending": db.scalar(select(func.count()).select_from(AgentAction).where(
            AgentAction.status == "proposed", (AgentAction.expires_at.is_(None)) | (AgentAction.expires_at > now))) or 0,
    }
    issues = [{"title": (a.payload or {}).get("title") or a.kind, "severity": (a.payload or {}).get("severity") or "standard", "status": a.status,
               "createdAt": _iso(a.created_at)}
              for a in db.scalars(select(AgentAction).where(AgentAction.agent_key == "ops_watchdog", AgentAction.created_at >= start,
                                                            AgentAction.created_at <= end).order_by(AgentAction.created_at.desc()).limit(10))]

    # Facebook Page growth.
    facebook_page = None
    if pages:
        facebook_page = []
        for p in sorted(pages, key=lambda x: x.id):
            days = list(db.scalars(select(FacebookPageDaily).where(FacebookPageDaily.page_id == p.id, FacebookPageDaily.date >= start.date(),
                                                                   FacebookPageDaily.date <= end.astimezone(IST).date()).order_by(FacebookPageDaily.date)))
            known = [d.followers for d in days if d.followers is not None]
            new = [d.new_followers for d in days if d.new_followers is not None]
            lost = [d.unfollows for d in days if d.unfollows is not None]
            facebook_page.append({"page": p.name, "followers": p.followers_count, "change": (known[-1] - known[0]) if len(known) >= 2 else None,
                                  "newFollowers": sum(new) if new else None, "unfollows": sum(lost) if lost else None})
    else:
        notes.append("No Facebook Page connected: Page growth is not shown.")

    # Funnel and goal: quoted from the latest funnel_roi run (weekly report only; Funnel ROI owns these numbers).
    funnel = None
    if kind == "weekly":
        last = db.execute(select(AgentRun.finished_at, AgentRun.context_snapshot["totals"], AgentRun.context_snapshot["goal"]).where(
            AgentRun.agent_key == "funnel_roi", AgentRun.status == "succeeded").order_by(AgentRun.finished_at.desc().nulls_last()).limit(1)).first()
        if last is not None and isinstance(last[1], dict):
            funnel = {"at": _iso(last[0]), "totals": last[1], "goal": last[2] if isinstance(last[2], dict) else {}}
        else:
            notes.append("Funnel ROI has not run yet: the funnel and goal section is not shown.")
    # Weekly targets: quoted from the latest goal_keeper run (Goal Keeper owns the goal and its targets).
    targets = None
    if kind == "weekly":
        from .outputs import latest_output

        published, at = latest_output(db, "goal_keeper")
        if isinstance(published.get("targets"), dict):
            targets = {**published["targets"], "at": _iso(at)}
        else:
            notes.append("Goal Keeper has not run yet: the weekly targets section is not shown.")

    return {"kind": kind, "period": period, "generatedAt": now.isoformat(), "leads": leads, "previousLeads": previous, "spend": spend,
            "funnel": funnel, "targets": targets, "topAds": top_ads, "topPosts": posts[:5], "agentActions": actions, "issues": issues, "facebookPage": facebook_page, "notes": notes}


# =========================================================================================== render
def _sections(report: dict[str, Any], enabled: dict[str, bool]) -> list[dict[str, Any]]:
    weekly = report["kind"] == "weekly"
    leads, prev = report["leads"], report.get("previousLeads")
    out: list[dict[str, Any]] = []

    def add(key: str, columns: list[str], rows: list[list[Any]], note: str | None = None) -> None:
        if enabled.get(key, True):
            out.append({"key": key, "title": SECTION_TITLES[key], "columns": columns, "rows": rows, "note": note})

    def wow(row_label: str, value: int, before: int | None) -> list[Any]:
        return [row_label, _num(value), _num(before), _delta(value, before)] if weekly else [row_label, _num(value)]

    cols = ["", "This week", "Last week", "Change"] if weekly else ["", "Today"]
    rows = [wow("Total", leads["total"], prev["total"] if prev else None),
            wow("Facebook", leads["byPlatform"]["facebook"], prev["byPlatform"]["facebook"] if prev else None),
            wow("Instagram", leads["byPlatform"]["instagram"], prev["byPlatform"]["instagram"] if prev else None)]
    if leads["byPlatform"]["unknown"]:
        rows.append(wow("Platform not reported", leads["byPlatform"]["unknown"], prev["byPlatform"]["unknown"] if prev else None))
    for origin, n in leads["byOrigin"].items():
        rows.append(wow(f"From: {origin}", n, (prev or {}).get("byOrigin", {}).get(origin, 0) if prev else None))
    add("leads", cols, rows, None if leads["total"] else "No leads in this period.")

    q, pq = leads["qualified"], (prev or {}).get("qualified")
    share = f"{round(q['total'] / leads['total'] * 100, 1)}%" if leads["total"] else "—"
    add("qualified", cols, [wow("Qualified (SBI strong + ESAF strong)", q["total"], pq["total"] if pq else None),
                            wow("SBI strong", q["sbiStrong"], pq["sbiStrong"] if pq else None),
                            wow("ESAF strong", q["esafStrong"], pq["esafStrong"] if pq else None),
                            ["Share of leads qualified", share] + (["", ""] if weekly else [])])

    s = report["spend"]
    if s["available"]:
        life, period = s["lifetime"], s.get("period")
        rows = []
        if period:
            rows += [["Spent in this period", money(period["total"]), money(period["facebook"]), money(period["instagram"])],
                     ["Ad leads in this period", _num(sum(leads["adLeads"].values())), _num(leads["adLeads"]["facebook"]), _num(leads["adLeads"]["instagram"])],
                     ["Cost per ad lead (period)", money(_ratio(period["total"], sum(leads["adLeads"].values()))),
                      money(s["periodCpl"]["facebook"]), money(s["periodCpl"]["instagram"])]]
            if weekly and s.get("previousPeriod"):
                pp = s["previousPeriod"]
                rows.append(["Spent last week", money(pp["total"]), money(pp["facebook"]), money(pp["instagram"])])
                rows.append(["Change in spend", _delta(period["total"], pp["total"], is_money=True),
                             _delta(period["facebook"], pp["facebook"], is_money=True), _delta(period["instagram"], pp["instagram"], is_money=True)])
        ll = s["lifetimeLeads"]
        rows += [["Total spent (lifetime)", money(life["total"]), money(life["facebook"]), money(life["instagram"])],
                 ["Ad leads (lifetime)", _num(ll["facebook"] + ll["instagram"]), _num(ll["facebook"]), _num(ll["instagram"])],
                 ["Cost per ad lead (lifetime)", money(_ratio(life["facebook"] + life["instagram"], ll["facebook"] + ll["instagram"])),
                  money(s["lifetimeCpl"]["facebook"]), money(s["lifetimeCpl"]["instagram"])]]
        note = None if period else "Spend for this period is not available yet (it needs a spend reading from the Ads watchdog); lifetime totals shown."
        add("spend", ["", "Total", "Facebook", "Instagram"], rows, note)
    else:
        add("spend", ["", "Total"], [], "No Meta ads data in NADIA.")

    add("topAds", ["Ad", "Leads", "Lifetime spend", "Lifetime cost per lead"],
        [[a["name"], _num(a["leads"]), money(a["lifetimeSpend"]), money(a["lifetimeCpl"])] for a in report["topAds"]],
        None if report["topAds"] else "No ad leads in this period.")
    add("topPosts", ["Platform", "Post", "Interactions", "Link"],
        [[p["platform"].capitalize(), p["caption"] or "(no caption)", _num(p["interactions"]), p.get("permalink") or "—"] for p in report["topPosts"]],
        None if report["topPosts"] else "No posts with engagement data in the last 7 days.")
    a = report["agentActions"]
    add("agentActions", ["", "Count"], [["Approved by the team", _num(a["approved"])], ["Done automatically", _num(a["autoDone"])],
                                        ["Rejected", _num(a["rejected"])], ["Waiting in the inbox now", _num(a["pending"])]])
    add("issues", ["Issue", "Severity", "Status"], [[i["title"], i["severity"], i["status"]] for i in report["issues"]],
        None if report["issues"] else "No issues raised by the Ops watchdog in this period.")
    fb = report.get("facebookPage")
    add("facebookPage", ["Page", "Followers", "Change", "New follows", "Unfollows"],
        [[p["page"], _num(p["followers"]), _num(p["change"]), _num(p["newFollowers"]), _num(p["unfollows"])] for p in fb or []],
        None if fb else "No Facebook Page connected.")
    funnel = report.get("funnel")
    if weekly and funnel:
        t, g = funnel.get("totals") or {}, funnel.get("goal") or {}
        rows = [["Applications (matched)", _num(t.get("applications"))], ["Onboarded CSPs (matched)", _num(t.get("onboarded"))],
                ["Cost per application", money(t.get("costPerApplication"))], ["Cost per onboarded CSP", money(t.get("costPerOnboarded"))]]
        if g.get("amount"):
            rows.append(["Goal progress", f"{money(g.get('achieved'))} of {money(g.get('amount'))} ({g.get('progressPct')}%)"
                         if g.get("achieved") is not None else "not computable yet"])
        add("funnel", ["", "Value"], rows, f"As computed by Funnel ROI at {funnel.get('at') or 'its last run'}.")
    targets = report.get("targets")
    if weekly and targets:
        def target(value: Any, unit: str = "") -> str:
            return "not known yet" if value is None else (money(value) if unit == "money" else _num(value))

        rows = [["Spend this week", target(targets.get("weeklySpend"), "money")], ["Leads this week", target(targets.get("weeklyLeads"))],
                ["Applications this week", target(targets.get("weeklyApplications"))], ["Onboarded CSPs this week", target(targets.get("weeklyCsps"))],
                ["Leads in the last 7 days", target(targets.get("leadsLast7Days"))], ["Weeks left", target(targets.get("weeksLeft"))]]
        reasons = [str(r) for r in targets.get("reasons") or []][:2]
        add("targets", ["Target", "Value"], rows,
            " ".join([f"Set by Goal Keeper at {targets.get('at') or 'its last run'} for the goal ending {targets.get('end')}.", *reasons]))
    return out


def _sections_text(sections: list[dict[str, Any]]) -> str:
    blocks = []
    for sec in sections:
        lines = [sec["title"].upper()]
        if sec["rows"] and sec["columns"] and sec["columns"][0] == "":
            heads = sec["columns"][1:]
            for row in sec["rows"]:
                values = ", ".join(f"{h}: {v}" for h, v in zip(heads, row[1:]) if v != "") if len(heads) > 1 else str(row[1])
                lines.append(f"- {row[0]}: {values}")
        else:
            for row in sec["rows"]:
                lines.append("- " + " | ".join(str(v) for v in row))
        if sec.get("note"):
            lines.append(sec["note"])
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _sections_html(sections: list[dict[str, Any]]) -> str:
    e = html.escape
    parts = []
    for sec in sections:
        parts.append(f'<h3 style="font-size:15px;margin:18px 0 6px;color:#0f172a">{e(sec["title"])}</h3>')
        if sec["rows"]:
            head = "".join(f'<th style="text-align:left;padding:6px 8px;background:#e0f2fe;color:#075985;font-size:12px">{e(str(c))}</th>'
                           for c in sec["columns"])
            body = "".join("<tr>" + "".join(f'<td style="padding:6px 8px;border-top:1px solid #e2e8f0;font-size:13px">{e(str(v))}</td>' for v in row)
                           + "</tr>" for row in sec["rows"])
            parts.append(f'<table style="border-collapse:collapse;width:100%;max-width:680px"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>')
        if sec.get("note"):
            parts.append(f'<p style="font-size:12px;color:#64748b;margin:4px 0">{e(sec["note"])}</p>')
    return "".join(parts)


def friday_win(report: dict[str, Any], cfg: dict[str, Any]) -> str:
    if report["kind"] != "weekly":
        return ""
    leads, prev = report["leads"], report.get("previousLeads") or {}
    values = {"leads": leads["total"], "leads_delta": _delta(leads["total"], prev.get("total")), "qualified": leads["qualified"]["total"],
              "top_ad": report["topAds"][0]["name"] if report["topAds"] else "—",
              "spend": money((report["spend"].get("period") or {}).get("total")) if report["spend"].get("period") else "—"}
    lines = []
    if cfg.get("language") in ("en", "both", None):
        lines.append(_fill(str(cfg.get("fridayWinTemplate") or DEFAULT_SETTINGS["fridayWinTemplate"]), values))
    if cfg.get("language") in ("hi", "both"):
        lines.append(_fill(str(cfg.get("fridayWinTemplateHi") or DEFAULT_SETTINGS["fridayWinTemplateHi"]), values))
    return "\n".join(lines)


SECTIONS_MARK = "\x00SECTIONS\x00"


def render(report: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    sections = _sections(report, {**DEFAULT_SETTINGS["sections"], **(cfg.get("sections") or {})})
    meta_synced = _dt(report["spend"].get("metaSyncedAt"))
    values = {"report": report["kind"], "Report": report["kind"].capitalize(), "period": report["period"]["label"],
              "date": _dt(report["generatedAt"]).astimezone(IST).strftime("%d %b %Y"),  # type: ignore[union-attr]
              "friday_win": friday_win(report, cfg), "meta_synced": meta_synced.astimezone(IST).strftime("%d %b %Y, %H:%M IST") if meta_synced else "never",
              "leads": report["leads"]["total"], "qualified": report["leads"]["qualified"]["total"], "sections": SECTIONS_MARK}
    template = str(cfg.get("template") or DEFAULT_SETTINGS["template"])
    if "{sections}" not in template:
        template += "\n\n{sections}"
    filled = re.sub(r"\n{3,}", "\n\n", _fill(template, values)).strip()
    text = filled.replace(SECTIONS_MARK, _sections_text(sections))
    paragraphs = []
    for block in html.escape(filled).split("\n\n"):
        if block.strip() == SECTIONS_MARK:
            paragraphs.append(_sections_html(sections))
        elif SECTIONS_MARK in block:
            before, _, after = block.partition(SECTIONS_MARK)
            paragraphs.append(f"<p>{before.replace(chr(10), '<br>')}</p>{_sections_html(sections)}<p>{after.replace(chr(10), '<br>')}</p>")
        else:
            paragraphs.append(f"<p>{block.replace(chr(10), '<br>')}</p>")
    body = f'<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:#1f2937;max-width:720px">{"".join(paragraphs)}</div>'
    subject = _fill(str(cfg.get("subjectTemplate") or DEFAULT_SETTINGS["subjectTemplate"]), values).replace(SECTIONS_MARK, "").strip()[:250]
    return {"subject": subject, "text": text, "html": body, "sections": sections}


def sheet_row(report: dict[str, Any]) -> list[Any]:
    leads, spend, a = report["leads"], report["spend"], report["agentActions"]
    life = spend.get("lifetime") or {}
    cpl = spend.get("lifetimeCpl") or {}
    return [report["period"]["key"], report["kind"], report["period"]["label"],
            _dt(report["generatedAt"]).astimezone(IST).strftime("%Y-%m-%d %H:%M"),  # type: ignore[union-attr]
            leads["total"], leads["byPlatform"]["facebook"], leads["byPlatform"]["instagram"], leads["qualified"]["total"],
            leads["qualified"]["sbiStrong"], leads["qualified"]["esafStrong"],
            (spend.get("period") or {}).get("total", ""), life.get("total", ""), cpl.get("facebook") or "", cpl.get("instagram") or "",
            a["approved"] + a["autoDone"], a["pending"], len(report["issues"])]


def default_recipients(db: Session) -> list[str]:
    rows = db.scalars(select(TeamMember).where(TeamMember.access.in_(("Owner", "Admin")), TeamMember.status == "active"))
    return sorted({m.email for m in rows if m.email})


def recipients_for(db: Session, settings: Settings, cfg: dict[str, Any]) -> tuple[list[str], list[str]]:
    wanted = [str(e) for e in (cfg.get("recipients") or []) if str(e).strip()] or default_recipients(db)
    return tools_reporting.allowed_recipients(settings, wanted)


def opted_in_recipients(db: Session, settings: Settings, recipients: list[str]) -> tuple[list[str], list[str]]:
    """(send to, left out): only members who switched e-mail on in their own notification settings get the report."""
    from app.services.notifications import opted_in_addresses

    return opted_in_addresses(db, settings, recipients, category="reports")


def due_kinds(cfg: dict[str, Any], now: datetime, trigger: str | None, sent: set[str]) -> list[tuple[str, str]]:
    """[(kind, fingerprint)] whose slot has passed today and that were not raised yet. A manual run sends today's daily
    report now, under its own fingerprint, so the scheduled one still goes out."""
    local = now.astimezone(IST)
    out: list[tuple[str, str]] = []
    if cfg.get("dailyEnabled", True):
        h, m = _hhmm(cfg.get("dailyAt"), "19:00")
        key = period_of("daily", now)["key"]
        if trigger == "manual":
            out.append(("daily", f"report:{key}:manual:{local:%H%M}"))
        elif local >= local.replace(hour=h, minute=m, second=0, microsecond=0) and f"report:{key}" not in sent:
            out.append(("daily", f"report:{key}"))
    if cfg.get("weeklyEnabled", True) and trigger != "manual":
        day = str(cfg.get("weeklyDay") or "fri")[:3].lower()
        h, m = _hhmm(cfg.get("weeklyAt"), "17:00")
        key = period_of("weekly", now)["key"]
        if day in DAYS and local.weekday() == DAYS.index(day) and local >= local.replace(hour=h, minute=m, second=0, microsecond=0) \
                and f"report:{key}" not in sent:
            out.append(("weekly", f"report:{key}"))
    return out


def _sheet_id(settings: Settings, cfg: dict[str, Any]) -> str:
    return str(cfg.get("sheetId") or getattr(settings, "google_sheets_spreadsheet_id", None) or "").strip()


def preview(db: Session, settings: Settings, workspace_id: str, kind: str, now: datetime) -> dict[str, Any]:
    """``GET /agents/reporter/preview``: the report as it would be sent now, without sending anything."""
    from .runner import ensure_agents

    kind = kind if kind in KINDS else "daily"
    agent = Reporter()
    row = ensure_agents(db, workspace_id)[agent.key]
    ensure_seeded(db, workspace_id, agent, row.settings)
    cfg = with_knowledge(settings_of(row), Knowledge.load(db, workspace_id, agent))
    history = observations(db, now=now)
    report = build_report(db, settings, kind, now, history, spend_observation(db, now))
    rendered = render(report, cfg)
    recipients, refused = recipients_for(db, settings, cfg)
    recipients, not_opted_in = opted_in_recipients(db, settings, recipients)
    configured, why = tools_reporting.sheets_configured(settings, _sheet_id(settings, cfg))
    return {"kind": kind, "subject": rendered["subject"], "html": rendered["html"], "text": rendered["text"], "sections": rendered["sections"],
            "recipients": recipients, "refusedRecipients": refused, "notOptedIn": not_opted_in, "smtpConfigured": settings.smtp_configured,
            "emailEnabled": settings.notification_email_available,
            "sheet": {"configured": configured, "detail": why}, "notes": report["notes"], "period": report["period"], "generatedAt": now.isoformat()}


class Reporter(Agent):
    key = "reporter"
    title = "Reporter"
    description = ("Daily end-of-day and weekly report by email from NADIA's own numbers: leads by platform and origin, qualified "
                   "leads, Total spent and cost per lead per platform, top ads and posts, agent actions and issues, Facebook Page "
                   "growth. Updates the tracker Google Sheet when configured. Friday win line.")
    required_sources = ("smtp",)
    optional_sources = ()
    tools = ("send_email_report", "update_tracker_sheet")
    default_schedule = "every 30m"
    default_autonomy = 2
    default_limits = {"max_actions_per_run": 4, "daily_action_cap": 12, "dedupe_hours": 24, "action_ttl_hours": 24}
    default_settings = {k: v for k, v in DEFAULT_SETTINGS.items() if k not in KNOWLEDGE_KEYS}
    knowledge_settings_keys = tuple(KNOWLEDGE_KEYS)
    implemented = True
    trigger_label = "Daily 19:00 IST, weekly Fri 17:00 IST"
    minutes_saved_per_action = 30.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """The report wording: subject, body (with ``{sections}``) and the Friday win line in English and Hindi."""
        cfg = {**DEFAULT_SETTINGS, **saved_settings}
        return [{"kind": "template", "key": key, "body": {"text": str(cfg.get(setting) or DEFAULT_SETTINGS[setting])}}
                for setting, key in KNOWLEDGE_KEYS.items()]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = with_knowledge(settings_of(ctx.agent), for_agent(ctx, self))
        notes: list[str] = []
        current = spend_observation(db, now)
        sent = set(db.scalars(select(AgentAction.fingerprint).where(AgentAction.agent_key == self.key, AgentAction.created_at >= now - timedelta(days=8),
                                                                     AgentAction.fingerprint.is_not(None))))
        trigger = ctx.run.trigger if ctx.run else None
        due = due_kinds(cfg, now, trigger, sent)
        snapshot: dict[str, Any] = {"observedAt": now.isoformat(), "trigger": trigger,
                                    "due": [{"kind": k, "fingerprint": fp} for k, fp in due], "reports": {}, "notes": notes}
        if not due:
            notes.append("No report is due now.")
            return snapshot
        history = observations(db, now=now)
        for kind, _fp in due:
            report = build_report(db, ctx.settings, kind, now, history, current)
            snapshot["reports"][kind] = report
            notes.extend(n for n in report["notes"] if n not in notes)
        recipients, refused = recipients_for(db, ctx.settings, cfg)
        if refused:
            notes.append(f"{len(refused)} recipient(s) are outside the allowed email domain and were left out.")
        recipients, not_opted_in = opted_in_recipients(db, ctx.settings, recipients)
        if not_opted_in:
            notes.append(f"{len(not_opted_in)} recipient(s) have not switched on e-mail in their notification settings and were left out.")
        if not recipients:
            notes.append("No recipients: add team emails in the reporter settings (default: active Owners and Admins); each recipient must "
                         "switch on e-mail in their own notification settings.")
        sheet_id = _sheet_id(ctx.settings, cfg)
        configured, why = tools_reporting.sheets_configured(ctx.settings, sheet_id)
        if not configured:
            notes.append(f"Tracker sheet not updated: {why}.")
        snapshot.update({"settings": cfg, "recipients": recipients,
                         "sheet": {"configured": configured, "spreadsheetId": sheet_id if configured else None, "tab": cfg.get("sheetTab") or "NADIA tracker"}})
        return snapshot

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        cfg = {**DEFAULT_SETTINGS, **(snapshot.get("settings") or {})}
        out: list[ProposedAction] = []
        recipients = snapshot.get("recipients") or []
        for item in snapshot.get("due") or []:
            report = (snapshot.get("reports") or {}).get(item["kind"])
            if not report:
                continue
            rendered = render(report, cfg)
            leads, spend = report["leads"], report["spend"]
            src = "ads_leads + leads"
            evidence = [{"label": "Period", "value": report["period"]["label"], "source": "reporter"},
                        {"label": "Leads", "value": leads["total"], "source": src},
                        {"label": "Facebook / Instagram", "value": f"{leads['byPlatform']['facebook']} / {leads['byPlatform']['instagram']}", "source": src},
                        {"label": "Qualified (SBI + ESAF strong)", "value": leads["qualified"]["total"], "source": src}]
            if spend.get("available"):
                evidence.append({"label": "Total spent (lifetime)", "value": money(spend["lifetime"]["total"]), "source": "ads_meta_ads"})
                if spend.get("period"):
                    evidence.append({"label": "Spent in this period", "value": money(spend["period"]["total"]), "source": "ads_meta_ads (ads_watchdog spend readings)"})
            evidence.append({"label": "Open Ops issues in period", "value": len(report["issues"]), "source": "agent_actions (ops_watchdog)"})
            if recipients:
                out.append(ProposedAction(
                    kind="send_email_report", fingerprint=item["fingerprint"], risk="low", confidence=0.95, target_type="report",
                    target_id=report["period"]["key"],
                    rationale=(f"The {report['kind']} report for {report['period']['label']} is due. It goes only to {len(recipients)} internal "
                               "team address(es) in the allowed email domain; every number is read from NADIA's own tables."),
                    evidence=[*evidence, {"label": "Recipients", "value": ", ".join(recipients), "source": "reporter settings"}],
                    payload={"title": rendered["subject"], "kind": report["kind"], "periodKey": report["period"]["key"], "subject": rendered["subject"],
                             "note": "", "recipients": recipients, "text": rendered["text"], "html": rendered["html"], "agentTitle": self.title},
                ))
            sheet = snapshot.get("sheet") or {}
            if sheet.get("configured"):
                out.append(ProposedAction(
                    kind="update_tracker_sheet", fingerprint=f"sheet:{item['fingerprint']}", risk="low", confidence=0.9,
                    target_type="google_sheet", target_id=sheet.get("spreadsheetId"),
                    rationale=f"Add or update the {report['kind']} row ({report['period']['key']}) in the team's tracker sheet.",
                    evidence=evidence,
                    payload={"title": f"Tracker sheet: {report['period']['key']}", "spreadsheetId": sheet.get("spreadsheetId"), "tab": sheet.get("tab"),
                             "key": report["period"]["key"], "header": SHEET_HEADER, "row": sheet_row(report), "agentTitle": self.title},
                ))
        return out

    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-04T13:40:00+00:00"  # Fri 19:10 IST

        def report(kind: str) -> dict[str, Any]:
            leads = {"total": 12, "byPlatform": {"facebook": 7, "instagram": 5, "unknown": 0}, "byOrigin": {"Facebook lead form": 7, "Instagram lead form": 5},
                     "adLeads": {"facebook": 7, "instagram": 5, "unknown": 0}, "qualified": {"total": 4, "sbiStrong": 3, "esafStrong": 1}}
            return {"kind": kind, "period": period_of(kind, _dt(now)), "generatedAt": now, "leads": leads,  # type: ignore[arg-type]
                    "previousLeads": leads if kind == "weekly" else None,
                    "spend": {"available": True, "metaSyncedAt": now, "lifetime": {"total": 5000.0, "facebook": 3000.0, "instagram": 2000.0},
                              "lifetimeLeads": {"facebook": 70, "instagram": 50}, "lifetimeCpl": {"facebook": 42.86, "instagram": 40.0},
                              "period": None, "previousPeriod": None},
                    "topAds": [{"adId": "1", "name": "SBI CSP Hindi", "leads": 5, "lifetimeSpend": 900.0, "lifetimeCpl": 30.0}], "topPosts": [],
                    "agentActions": {"approved": 2, "autoDone": 3, "rejected": 0, "pending": 1}, "issues": [], "facebookPage": None, "notes": []}

        base = {"observedAt": now, "settings": DEFAULT_SETTINGS, "recipients": ["owner@eko.co.in"], "sheet": {"configured": False}}
        return [
            {"name": "nothing due sends nothing", "input": {**base, "due": [], "reports": {}}, "expected": {"maxActions": 0}},
            {"name": "daily report is emailed", "input": {**base, "due": [{"kind": "daily", "fingerprint": "report:daily:2026-12-04"}],
                                                           "reports": {"daily": report("daily")}},
             "expected": {"fingerprints": ["report:daily:2026-12-04"], "kinds": ["send_email_report"], "maxActions": 1}},
            {"name": "weekly report with the tracker sheet", "input": {
                **base, "sheet": {"configured": True, "spreadsheetId": "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789", "tab": "NADIA tracker"},
                "due": [{"kind": "weekly", "fingerprint": "report:weekly:2026-W49"}], "reports": {"weekly": report("weekly")}},
             "expected": {"fingerprints": ["report:weekly:2026-W49", "sheet:report:weekly:2026-W49"], "kinds": ["send_email_report", "update_tracker_sheet"]}},
            {"name": "no recipients means no email", "input": {**base, "recipients": [], "due": [{"kind": "daily", "fingerprint": "report:daily:2026-12-04"}],
                                                                "reports": {"daily": report("daily")}},
             "expected": {"maxActions": 0}},
        ]
