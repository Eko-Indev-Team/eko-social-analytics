"""``funnel_roi`` — agent #9 of docs/AGENTS_PLAN.md (Team A, Phase 1). No AI; every number is a deterministic join.

It joins NADIA leads to what happened next — Kiosk application → onboarded CSP — and computes the cost per application
and per onboarded CSP by campaign, platform and district, plus progress against the goal (``settings.goalAmount``,
₹1 crore by default). Once a week it checks the pace: when progress is behind the share of the goal period
(``goalStart``–``goalEnd``) that has passed, by more than ``offTrackMarginPct`` points of that share, it proposes ONE
``notify`` alert with the numbers and the evidence. On track → no message. Since 2026-12-25 it sends no weekly report:
the Reporter alone sends reports and quotes this agent's latest numbers (one owner per job, docs/AGENTS_PLAN.md §2b ④).

Outcome sources:

* **(a) CSV upload** (``POST /agents/funnel_roi/outcomes/upload``, Admins): phone or lead id, application_date,
  onboarded_date, csp_id, district. Rows are matched on the normalised phone (last 10 digits) or the lead id. The phone
  itself is **not stored**: only a keyed hash (to re-match later leads) and the matched lead key. Stored as one JSON
  document in ``workspace_documents`` (key ``agent.funnel_roi.outcomes``) — no migration.
* **(b) Kiosk KAI** (``kiosk_kai.py``; ``KIOSK_KAI_TOKEN``): Kai returns aggregates only (no names or numbers), so it
  cannot be joined lead by lead. The agent reads ``ekokiosk.lead_funnel`` by source, campaign and district and joins
  **only** what lines up: Kai ``utm_campaign`` values equal (case-insensitively) to a NADIA / Meta campaign name. Everything
  else is reported as "not joinable" with Kai's own caveats. Onboarded CSPs from TARA are not attributed to leads by Kai,
  so onboarded counts come from the CSV only.

The goal (amount, basis, period) belongs to the Goal Keeper agent since 2026-12-25 (phase 3, docs/AGENTS_PLAN.md §2b):
this agent reads it from Goal Keeper's latest published run (``goal`` and ``targets``) and keeps only its own
``offTrackMarginPct``. While Goal Keeper has not run yet, the goal falls back to this agent's old saved settings, then to
the default (₹1 crore, 1 Oct–31 Dec 2026); ``settings.goalSource`` says which one was used.

Spend is Meta's lifetime spend per ad (``ads_meta_ads.metrics.spend``); the publisher-platform breakdown splits it into
Facebook / Instagram. There is no spend by district, so district rows have counts and no cost.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import re
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AdsLead, AdsMetaAd, AgentRun, Campaign, Lead, WorkspaceDocument
from app.services.ads import platform_split
from app.services.common import IST

from .base import Agent, AgentContext, ProposedAction
from .kiosk_kai import KaiError, KioskKaiClient, kai_configured

STORE_KEY = "agent.funnel_roi.outcomes"
MAX_CSV_BYTES = 2_000_000
MAX_ROWS = 20_000
KAI_TRANSPORT = None  # tests set an httpx.MockTransport (a fake Kai); never the real server
# Kai's own tool name. MCP clients such as Claude Code display it as ekokiosk_lead_funnel; the server knows only this one.
KAI_FUNNEL_TOOL = "ekokiosk.lead_funnel"
DEFAULT_SETTINGS: dict[str, Any] = {
    "goalAmount": 10_000_000,     # ₹1 crore
    "goalBasis": "spend",         # "spend" (Meta spend so far) | "csp_value" (onboarded CSPs × valuePerCsp)
    "valuePerCsp": None,          # ₹ per onboarded CSP, needed for goalBasis "csp_value"
    "goalStart": "2026-10-01",    # the goal period (IST dates, inclusive); the pace is the share of it that has passed
    "goalEnd": "2026-12-31",
    "offTrackMarginPct": 10,      # alert when progress is more than this % behind the expected pace
    "kaiDays": 90,                # Kiosk KAI window (1–365)
    "kaiMetaSources": ["fb", "ig", "facebook", "instagram", "an", "meta"],  # utm_source values that mean Meta ads
}
COLUMN_ALIASES = {
    "phone": ("phone", "mobile", "phone_number", "mobile_number", "msisdn"),
    "lead_id": ("lead_id", "leadid", "lead", "nadia_lead_id"),
    "application_date": ("application_date", "applied_on", "application", "applied_date"),
    "onboarded_date": ("onboarded_date", "onboarded_on", "onboarding_date", "onboarded"),
    "csp_id": ("csp_id", "csp_code", "csp"),
    "district": ("district",),
}


GOAL_SOURCE_LABELS = {"goal_keeper": "Goal Keeper goal.revenue (latest run)", "funnel_roi_saved": "agents.settings.goalAmount (old Funnel ROI setting)",
                      "default": "default goal (₹1 crore)"}
# The goal moved to Goal Keeper (phase 3): these keys are no longer this agent's settings.
GOAL_KEYS = ("goalAmount", "goalBasis", "valuePerCsp", "goalStart", "goalEnd")


def merged_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULT_SETTINGS, **(raw or {})}


def goal_settings(db: Session, raw: dict[str, Any] | None, *, workspace_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """(settings with the goal filled in, Goal Keeper's published targets or None).

    The goal comes from Goal Keeper's latest succeeded run; without one, from this agent's old saved goal settings, then
    the default. ``goalSource`` is "goal_keeper", "funnel_roi_saved" or "default"."""
    from .outputs import latest_output

    settings = merged_settings(raw)
    published, _ = latest_output(db, "goal_keeper", workspace_id=workspace_id)
    goal = published.get("goal") if isinstance(published.get("goal"), dict) else None
    if goal and goal.get("amount"):
        settings.update({"goalAmount": goal.get("amount"), "goalBasis": goal.get("basis") or "spend", "valuePerCsp": goal.get("valuePerCsp"),
                         "goalStart": goal.get("start") or settings["goalStart"], "goalEnd": goal.get("end") or settings["goalEnd"],
                         "goalSource": "goal_keeper"})
        targets = published.get("targets") if isinstance(published.get("targets"), dict) else None
        return settings, targets
    settings["goalSource"] = "funnel_roi_saved" if any(k in (raw or {}) for k in GOAL_KEYS) else "default"
    return settings, None


def ai_rewrite(text: str) -> str:  # optional, off: owner said no AI for now (never called)
    return text


# ----------------------------------------------------------------------------------------------- helpers
def normalise_phone(value: Any) -> str | None:
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) > 10:
        digits = digits[-10:]
    return digits if len(digits) == 10 and digits[0] in "6789" else None


def phone_hash(settings: Settings, phone: str) -> str:
    key = settings.secret_key.get_secret_value() if getattr(settings, "secret_key", None) else "nadia-funnel-roi"
    return hmac.new(key.encode(), f"phone:{phone}".encode(), hashlib.sha256).hexdigest()[:32]


def parse_date(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(text[:11].strip(), fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def _money(value: float | None) -> str:
    return "—" if value is None else f"₹{value:,.0f}"


def _ratio(num: float | None, den: int) -> float | None:
    return round(num / den, 2) if num is not None and den else None


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


# ------------------------------------------------------------------------------------------- lead index
def lead_index(db: Session, settings: Settings) -> dict[str, Any]:
    """Every NADIA lead the funnel can join to: ad leads (phone hash, meta lead id, ad) and Instagram leads (id only)."""
    ads = {a.ad_id: a for a in db.scalars(select(AdsMetaAd))}
    campaigns = {c.id: c.name for c in db.scalars(select(Campaign))}
    leads: dict[str, dict[str, Any]] = {}
    by_phone: dict[str, str] = {}
    for lead in db.scalars(select(AdsLead)):
        key = f"ad:{lead.meta_lead_id}"
        ad = ads.get(lead.ad_id or "")
        leads[key] = {"platform": lead.platform or "facebook", "adId": lead.ad_id if ad else None,
                      "campaign": (ad.campaign_name or ad.campaign_id) if ad else None, "kind": "ad"}
        phone = normalise_phone(lead.phone)
        if phone:
            by_phone.setdefault(phone_hash(settings, phone), key)
    for lead in db.scalars(select(Lead)):
        leads[f"ig:{lead.id}"] = {"platform": "instagram_organic", "adId": None, "campaign": campaigns.get(lead.campaign_id), "kind": "ig"}
    ad_rows = []
    for a in ads.values():
        split = platform_split.empty_totals()
        platform_split.add_breakdown(split, (a.breakdowns or {}).get("platform"))
        try:
            spend = float((a.metrics or {}).get("spend") or 0)
        except (TypeError, ValueError):
            spend = 0.0
        ad_rows.append({"adId": a.ad_id, "campaign": a.campaign_name or a.campaign_id, "spend": round(spend, 2),
                        "spendFacebook": round(split["facebook"]["spend"], 2), "spendInstagram": round(split["instagram"]["spend"], 2)})
    return {"leads": leads, "byPhone": by_phone, "ads": ad_rows}


def match_row(row: dict[str, Any], index: dict[str, Any]) -> str | None:
    leads = index["leads"]
    if row.get("leadKey") and row["leadKey"] in leads:
        return row["leadKey"]
    raw = str(row.get("leadId") or "").strip()
    if raw:
        for candidate in (raw, f"ad:{raw}", f"ig:{raw}"):
            if candidate in leads:
                return candidate
    if row.get("phoneHash"):
        return index["byPhone"].get(row["phoneHash"])
    return None


# ---------------------------------------------------------------------------------------------- CSV store
def load_store(db: Session) -> dict[str, Any]:
    doc = db.scalar(select(WorkspaceDocument).where(WorkspaceDocument.key == STORE_KEY))
    return dict(doc.document) if doc is not None and isinstance(doc.document, dict) else {"rows": []}


def save_store(db: Session, workspace_id: str, document: dict[str, Any]) -> None:
    db.execute(pg_insert(WorkspaceDocument).values(workspace_id=workspace_id, key=STORE_KEY, document=document)
               .on_conflict_do_update(index_elements=["workspace_id", "key"], set_={"document": document}))
    db.flush()


def column_aliases(db: Session, workspace_id: str) -> dict[str, tuple[str, ...]]:
    """The CSV header names each field accepts, from this agent's OWN knowledge base (code default per missing field)."""
    from .knowledge import Knowledge, ensure_seeded
    from .runner import ensure_agents

    agent = FunnelRoi()
    row = ensure_agents(db, workspace_id)[agent.key]
    ensure_seeded(db, workspace_id, agent, row.settings)
    saved = Knowledge.load(db, workspace_id, agent).body("rule.column_aliases", {}) or {}
    out = {}
    for field, default in COLUMN_ALIASES.items():
        names = saved.get(field)
        cleaned = tuple(re.sub(r"[\s\-]+", "_", str(n).strip().lower()) for n in names if str(n).strip()) if isinstance(names, list) else ()
        out[field] = cleaned or default
    return out


def parse_csv(text: str, settings: Settings, aliases: dict[str, tuple[str, ...]] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """CSV text → (clean rows, rejected rows with a reason). Phones are hashed here and never kept in clear."""
    if len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("The file is larger than 2 MB.")
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames:
        raise ValueError("The file has no header row.")
    header = {name: re.sub(r"[\s\-]+", "_", (name or "").strip().lower()) for name in reader.fieldnames}
    column = {}
    for field, names in (aliases or COLUMN_ALIASES).items():
        column[field] = next((orig for orig, norm in header.items() if norm in names), None)
    if not column["phone"] and not column["lead_id"]:
        raise ValueError("The file needs a phone or a lead_id column.")
    rows: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for n, raw in enumerate(reader, start=2):
        if n - 1 > MAX_ROWS:
            raise ValueError(f"The file has more than {MAX_ROWS} rows.")

        def get(field: str) -> str:
            return str(raw.get(column[field]) or "").strip() if column[field] else ""

        phone = normalise_phone(get("phone"))
        lead_id = get("lead_id")[:120]
        applied, onboarded = parse_date(get("application_date")), parse_date(get("onboarded_date"))
        csp = get("csp_id")[:40]
        if not phone and not lead_id:
            rejected.append({"line": n, "reason": "no valid phone or lead id"})
            continue
        if get("application_date") and not applied or get("onboarded_date") and not onboarded:
            rejected.append({"line": n, "reason": "date not understood (use YYYY-MM-DD or DD-MM-YYYY)"})
            continue
        if not (applied or onboarded or csp):
            rejected.append({"line": n, "reason": "no application date, onboarded date or CSP id"})
            continue
        rows.append({"line": n, "phoneHash": phone_hash(settings, phone) if phone else None, "leadId": lead_id or None,
                     "applicationDate": applied, "onboardedDate": onboarded, "cspId": csp or None,
                     "district": get("district")[:80].title() or None})
    return rows, rejected


def import_outcomes(db: Session, settings: Settings, workspace_id: str, text: str, *, mode: str = "replace",
                    member_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    rows, rejected = parse_csv(text, settings, column_aliases(db, workspace_id))
    index = lead_index(db, settings)
    for row in rows:
        row["leadKey"] = match_row(row, index)
    existing = (load_store(db).get("rows") or []) if mode == "append" else []
    seen = {(r.get("phoneHash"), r.get("leadId"), r.get("applicationDate"), r.get("onboardedDate"), r.get("cspId")) for r in existing}
    merged = list(existing)
    for row in rows:
        ident = (row.get("phoneHash"), row.get("leadId"), row.get("applicationDate"), row.get("onboardedDate"), row.get("cspId"))
        if ident not in seen:
            seen.add(ident)
            merged.append({k: v for k, v in row.items() if k != "line"})
    now = now or datetime.now(IST)
    save_store(db, workspace_id, {"uploadedAt": now.isoformat(), "uploadedBy": member_id, "mode": mode, "rows": merged})
    matched = [r for r in rows if r["leadKey"]]
    return {"rows": len(rows), "matched": len(matched), "unmatched": len(rows) - len(matched), "rejected": len(rejected),
            "rejectedRows": rejected[:50], "unmatchedLines": [r["line"] for r in rows if not r["leadKey"]][:50],
            "stored": len(merged), "mode": mode, "uploadedAt": now.isoformat()}


# ------------------------------------------------------------------------------------------------ compute
def compute(index: dict[str, Any], outcome_rows: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, Any]:
    """Deterministic funnel numbers from the lead index and the outcome rows (no I/O)."""
    leads = index["leads"]
    ads = index["ads"]
    spend_total = round(sum(a["spend"] for a in ads), 2) if ads else None
    camp_spend: dict[str, float] = defaultdict(float)
    for a in ads:
        camp_spend[a["campaign"] or "(no campaign)"] += a["spend"]
    platform_spend = {"facebook": round(sum(a["spendFacebook"] for a in ads), 2) if ads else None,
                      "instagram": round(sum(a["spendInstagram"] for a in ads), 2) if ads else None, "instagram_organic": None}

    def bucket() -> dict[str, Any]:
        return {"leads": 0, "applications": 0, "onboarded": 0}

    by_campaign: dict[str, dict[str, Any]] = defaultdict(bucket)
    by_platform: dict[str, dict[str, Any]] = defaultdict(bucket)
    by_district: dict[str, dict[str, Any]] = defaultdict(bucket)
    for info in leads.values():
        if info["kind"] == "ad" and not info["adId"]:
            continue
        by_campaign[info["campaign"] or "(no campaign)"]["leads"] += 1
        by_platform[info["platform"]]["leads"] += 1

    matched = unmatched = 0
    applications = onboarded = 0
    seen_leads: set[str] = set()
    for row in outcome_rows:
        key = match_row(row, index)
        is_onboarded = bool(row.get("onboardedDate") or row.get("cspId"))
        is_application = bool(row.get("applicationDate")) or is_onboarded
        district = row.get("district") or "(not given)"
        by_district[district]["applications"] += int(is_application)
        by_district[district]["onboarded"] += int(is_onboarded)
        if not key:
            unmatched += 1
            continue
        matched += 1
        if key in seen_leads:  # one lead, several rows (e.g. an application row and an onboarding row) counts once
            continue
        seen_leads.add(key)
        info = leads[key]
        applications += int(is_application)
        onboarded += int(is_onboarded)
        for group, name in ((by_campaign, info["campaign"] or "(no campaign)"), (by_platform, info["platform"])):
            group[name]["applications"] += int(is_application)
            group[name]["onboarded"] += int(is_onboarded)

    def rows(groups: dict[str, dict[str, Any]], spend_of) -> list[dict[str, Any]]:
        out = []
        for name, g in groups.items():
            spend = spend_of(name)
            out.append({"name": name, **g, "spend": spend, "costPerApplication": _ratio(spend, g["applications"]),
                        "costPerOnboarded": _ratio(spend, g["onboarded"])})
        return sorted(out, key=lambda r: (-r["onboarded"], -r["applications"], -(r["leads"]), r["name"]))

    ad_spend_by_campaign = {k: round(v, 2) for k, v in camp_spend.items()}
    goal_amount = float(settings.get("goalAmount") or 0)
    basis = settings.get("goalBasis") if settings.get("goalBasis") in ("spend", "csp_value") else "spend"
    value_per = settings.get("valuePerCsp")
    if basis == "spend":
        achieved = spend_total
    else:
        achieved = round(onboarded * float(value_per), 2) if isinstance(value_per, (int, float)) and value_per > 0 else None
    return {
        "totals": {"spend": spend_total, "leads": sum(1 for i in leads.values() if i["kind"] == "ig" or i["adId"]),
                   "outcomeRows": len(outcome_rows), "matchedRows": matched, "unmatchedRows": unmatched,
                   "applications": applications, "onboarded": onboarded,
                   "costPerApplication": _ratio(spend_total, applications), "costPerOnboarded": _ratio(spend_total, onboarded)},
        "byCampaign": rows(by_campaign, lambda n: ad_spend_by_campaign.get(n)),
        "byPlatform": rows(by_platform, lambda n: platform_spend.get(n)),
        "byDistrict": rows(by_district, lambda n: None),
        "goal": {"amount": goal_amount, "basis": basis, "valuePerCsp": value_per, "achieved": achieved,
                 "progressPct": round(100 * achieved / goal_amount, 2) if achieved is not None and goal_amount else None},
    }


# ----------------------------------------------------------------------------------------------- Kiosk KAI
def kai_section(app_settings: Settings, agent_settings: dict[str, Any], campaign_names: list[str], ad_spend: dict[str, float],
                *, transport=None) -> dict[str, Any]:
    if not kai_configured(app_settings):
        return {"status": "not_configured", "detail": "KIOSK_KAI_TOKEN is not set"}
    days = max(1, min(365, int(agent_settings.get("kaiDays") or 90)))
    meta_sources = {str(s).lower() for s in agent_settings.get("kaiMetaSources") or []}
    try:
        with KioskKaiClient(app_settings, transport=transport) as kai:
            by_source = kai.call_tool(KAI_FUNNEL_TOOL, {"by": "source", "days": days, "skill": "nadia-funnel-roi"})
            by_campaign = kai.call_tool(KAI_FUNNEL_TOOL, {"by": "campaign", "days": days, "skill": "nadia-funnel-roi"})
            by_district = kai.call_tool(KAI_FUNNEL_TOOL, {"by": "district", "days": days, "skill": "nadia-funnel-roi"})
    except KaiError as exc:
        return {"status": "error", "detail": str(exc)}

    def data(result: dict[str, Any]) -> dict[str, Any]:
        return result.get("data") if isinstance(result.get("data"), dict) else {}

    def groups(result: dict[str, Any]) -> list[dict[str, Any]]:
        return [g for g in data(result).get("groups") or [] if isinstance(g, dict)]

    def num(g: dict[str, Any], field: str) -> int:
        value = g.get(field)
        return int(value) if isinstance(value, (int, float)) else 0

    names = {n.strip().lower(): n for n in campaign_names if n}
    campaigns = []
    for g in groups(by_campaign):
        value = str(g.get("value") or "")
        nadia = names.get(value.strip().lower())
        spend = ad_spend.get(nadia) if nadia else None
        campaigns.append({"utmCampaign": value, "nadiaCampaign": nadia, "joined": nadia is not None, "applications": num(g, "leads"),
                          "submitted": num(g, "submitted"), "qualified": num(g, "qualified"), "spend": spend,
                          "costPerSubmitted": _ratio(spend, num(g, "submitted")) if nadia else None})
    sources = [{"utmSource": str(g.get("value") or ""), "applications": num(g, "leads"), "submitted": num(g, "submitted"),
                "meta": str(g.get("value") or "").lower() in meta_sources} for g in groups(by_source)]
    total = data(by_source).get("total") or {}
    caveats = []
    for result in (by_source, by_campaign, by_district):
        caveats.extend(str(c) for c in result.get("caveats") or [] if c)
    caveats.append("Kai gives totals only (no names or numbers), so its applications cannot be joined lead by lead; "
                   "only utm_campaign values equal to a NADIA/Meta campaign name are joined.")
    caveats.append("Onboarded CSPs (TARA) are not attributed to applicants by Kai; onboarded counts come from the CSV upload only.")
    caveats.append(f"Kai counts cover the last {days} days; NADIA's Meta spend is lifetime spend per ad.")
    return {
        "status": "ok", "asOf": by_source.get("as_of"), "windowDays": days,
        "total": {"applications": num(total, "leads"), "submitted": num(total, "submitted"), "qualified": num(total, "qualified")},
        "metaSubmitted": sum(s["submitted"] for s in sources if s["meta"]), "bySource": sources, "byCampaign": campaigns,
        "byDistrict": [{"district": str(g.get("value") or ""), "applications": num(g, "leads"), "submitted": num(g, "submitted")}
                       for g in groups(by_district)],
        "joinedCampaigns": sum(1 for c in campaigns if c["joined"]), "unjoinedCampaigns": sum(1 for c in campaigns if not c["joined"]),
        "caveats": list(dict.fromkeys(caveats))[:12],
    }


def summary(db: Session, app_settings: Settings, agent_settings: dict[str, Any] | None) -> dict[str, Any]:
    """``GET /agents/funnel_roi/summary``: live CSV numbers + the Kai section of the latest successful run."""
    settings, targets = goal_settings(db, agent_settings)
    index = lead_index(db, app_settings)
    store = load_store(db)
    out = compute(index, store.get("rows") or [], settings)
    out["goal"]["source"] = settings["goalSource"]
    out["goal"].update({"start": settings["goalStart"], "end": settings["goalEnd"]})
    out["targets"] = targets
    last = db.scalar(select(AgentRun).where(AgentRun.agent_key == FunnelRoi.key, AgentRun.status == "succeeded")
                     .order_by(AgentRun.finished_at.desc()).limit(1))
    kai = (last.context_snapshot or {}).get("kai") if last else None
    if not kai_configured(app_settings):
        kai = {"status": "not_configured", "detail": "KIOSK_KAI_TOKEN is not set"}
    out["kai"] = kai or {"status": "not_run", "detail": "Run the agent to read Kiosk KAI."}
    out["upload"] = {"uploadedAt": store.get("uploadedAt"), "rows": len(store.get("rows") or [])}
    out["lastRunAt"] = last.finished_at.isoformat() if last and last.finished_at else None
    return out


# ------------------------------------------------------------------------------------------------- agent
class FunnelRoi(Agent):
    key = "funnel_roi"
    title = "Funnel ROI"
    description = ("Joins NADIA leads with what happened next (Kiosk application, onboarded CSP): cost per application and per CSP by "
                   "campaign, platform and district, and progress against the ₹1 crore goal. Alerts only when the goal is off "
                   "track; the Reporter's weekly email carries the numbers.")
    required_sources = ()
    optional_sources = ("meta_ads", "kiosk_kai", "smtp")
    tools = ("notify",)
    default_schedule = "weekly mon 09:00"
    default_limits = {"max_actions_per_run": 2, "daily_action_cap": 5, "dedupe_hours": 168, "action_ttl_hours": 120}
    default_settings = {k: v for k, v in DEFAULT_SETTINGS.items() if k not in GOAL_KEYS}
    moved_settings_keys = {k: "goal_keeper" for k in GOAL_KEYS}
    implemented = True
    trigger_label = "Weekly (Mon 09:00 IST) + manual"
    minutes_saved_per_action = 45.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """The outcome CSV's accepted column names per field. The off-track margin stays in settings; the goal is Goal Keeper's."""
        return [{"kind": "rule", "key": "rule.column_aliases", "body": {k: list(v) for k, v in COLUMN_ALIASES.items()}}]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        settings, targets = goal_settings(ctx.db, ctx.agent.settings if ctx.agent is not None else None)
        index = lead_index(ctx.db, ctx.settings)
        store = load_store(ctx.db)
        numbers = compute(index, store.get("rows") or [], settings)
        ad_spend = {r["name"]: r["spend"] for r in numbers["byCampaign"] if r["spend"] is not None}
        kai = kai_section(ctx.settings, settings, list(ad_spend), ad_spend, transport=KAI_TRANSPORT)
        notes = []
        if not index["ads"]:
            notes.append("No Meta ads data in NADIA: costs cannot be computed (counts only).")
        if not store.get("rows"):
            notes.append("No outcome CSV uploaded yet: applications and onboarded CSPs from the CSV are 0.")
        if kai["status"] != "ok":
            notes.append(f"Kiosk KAI: {kai['status']} ({kai.get('detail')}).")
        if settings["goalSource"] != "goal_keeper":
            notes.append("Goal Keeper has not run yet: the goal comes from "
                         + ("Funnel ROI's old saved settings." if settings["goalSource"] == "funnel_roi_saved" else "the default (₹1 crore, 1 Oct–31 Dec 2026)."))
        return {"observedAt": ctx.now.isoformat(), "settings": {k: settings.get(k) for k in ("goalAmount", "goalBasis", "valuePerCsp", "kaiDays", "goalStart", "goalEnd",
                                                                              "offTrackMarginPct", "goalSource")},
                "targets": targets,
                "upload": {"uploadedAt": store.get("uploadedAt"), "rows": len(store.get("rows") or [])},
                **numbers, "kai": kai, "notes": notes}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        totals = snapshot.get("totals") or {}
        kai = snapshot.get("kai") or {}
        if not totals.get("outcomeRows") and kai.get("status") != "ok":
            return []  # nothing real to report
        observed = datetime.fromisoformat(snapshot["observedAt"]) if snapshot.get("observedAt") else datetime.now(IST)
        year, week, _ = observed.astimezone(IST).isocalendar()
        goal = snapshot.get("goal") or {}
        pace = goal_pace(goal, {**DEFAULT_SETTINGS, **(snapshot.get("settings") or {})}, observed)
        if pace is None or not pace["offTrack"]:
            return []  # on track, or the pace cannot be computed: no message (the Reporter carries the numbers)
        src_csv, src_meta = "workspace_documents (outcome CSV) + ads_leads/leads", "ads_meta_ads (lifetime spend)"
        lines = [
            f"Meta spend: {_money(totals.get('spend'))}. Outcome rows: {totals.get('outcomeRows', 0)} "
            f"({totals.get('matchedRows', 0)} matched to NADIA leads, {totals.get('unmatchedRows', 0)} not matched).",
            f"Applications: {totals.get('applications', 0)} · onboarded CSPs: {totals.get('onboarded', 0)}.",
            f"Cost per application: {_money(totals.get('costPerApplication'))} · cost per onboarded CSP: {_money(totals.get('costPerOnboarded'))}.",
        ]
        lines.insert(0, f"Off track: {pace['progressPct']}% of the goal reached, but {pace['expectedPct']}% of the goal period "
                        f"({pace['start']} to {pace['end']}) has passed.")
        if goal.get("amount"):
            lines.append(f"Goal {_money(goal.get('amount'))} ({'Meta spend' if goal.get('basis') == 'spend' else 'onboarded CSP value'}): "
                         + (f"{_money(goal.get('achieved'))} so far ({goal.get('progressPct')}%)." if goal.get("achieved") is not None
                            else "not computable yet (set the value per CSP)."))
        top = [c for c in snapshot.get("byCampaign") or [] if c.get("applications")][:3]
        if top:
            lines.append("Top campaigns: " + "; ".join(
                f"{c['name']}: {c['applications']} applications, {c['onboarded']} CSPs, {_money(c.get('costPerOnboarded'))}/CSP" for c in top) + ".")
        if kai.get("status") == "ok":
            lines.append(f"Kiosk KAI (last {kai.get('windowDays')} days): {kai['total']['submitted']} submitted applications, "
                         f"{kai.get('metaSubmitted', 0)} from Meta sources; {kai.get('joinedCampaigns', 0)} Kai campaign(s) joined to NADIA, "
                         f"{kai.get('unjoinedCampaigns', 0)} not joinable.")
        else:
            lines.append(f"Kiosk KAI: {kai.get('status', 'not_configured')}.")
        evidence = [
            _ev("Meta spend (lifetime)", totals.get("spend"), src_meta), _ev("Outcome rows", totals.get("outcomeRows"), src_csv),
            _ev("Matched / not matched", f"{totals.get('matchedRows', 0)} / {totals.get('unmatchedRows', 0)}", src_csv),
            _ev("Applications", totals.get("applications"), src_csv), _ev("Onboarded CSPs", totals.get("onboarded"), src_csv),
            _ev("Cost per application", totals.get("costPerApplication"), "spend ÷ matched applications"),
            _ev("Cost per onboarded CSP", totals.get("costPerOnboarded"), "spend ÷ matched onboarded"),
            _ev("Goal progress %", goal.get("progressPct"), f"{GOAL_SOURCE_LABELS.get(str((snapshot.get('settings') or {}).get('goalSource')), GOAL_SOURCE_LABELS['default'])} ({goal.get('basis')})"),
            _ev("Expected by now %", pace["expectedPct"], f"share of {pace['start']} to {pace['end']} passed"),
        ]
        if kai.get("status") == "ok":
            evidence += [_ev("Kai submitted applications", kai["total"]["submitted"], f"Kiosk KAI {KAI_FUNNEL_TOOL} (as of {kai.get('asOf')})"),
                         _ev("Kai from Meta sources", kai.get("metaSubmitted"), "Kiosk KAI by utm_source")]
        return [ProposedAction(
            kind="notify", fingerprint=f"funnel_off_track:{year}-W{week:02d}", risk="low", confidence=0.85,
            rationale=(f"The goal is behind pace: {pace['progressPct']}% reached against {pace['expectedPct']}% expected by now "
                       f"(margin {pace['marginPct']:g}%). Only matched rows count; Kai figures that cannot be joined are shown separately."),
            evidence=evidence,
            payload={"title": f"Goal off track: {pace['progressPct']}% reached, {pace['expectedPct']}% expected", "body": "\n".join(lines),
                     "severity": "high", "category": "reports",
                     "href": "/agents?agent=funnel_roi", "fixLabel": "Open funnel summary", "agentTitle": self.title,
                     "meta": [{"label": "Applications", "value": str(totals.get("applications", 0))},
                              {"label": "Onboarded CSPs", "value": str(totals.get("onboarded", 0))},
                              {"label": "Cost per CSP", "value": _money(totals.get("costPerOnboarded"))}]},
        )]

    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-07T04:00:00+00:00"
        empty = {"observedAt": now, "totals": {"outcomeRows": 0}, "kai": {"status": "not_configured"}, "goal": {}}
        data = {"observedAt": now, "kai": {"status": "not_configured"}, "goal": {"amount": 10_000_000, "basis": "spend", "achieved": 50000, "progressPct": 0.5},
                "totals": {"spend": 50000, "outcomeRows": 4, "matchedRows": 3, "unmatchedRows": 1, "applications": 3, "onboarded": 1,
                           "costPerApplication": 16666.67, "costPerOnboarded": 50000}, "byCampaign": []}
        return [
            {"name": "no outcomes and no Kai: nothing to report", "input": empty, "expected": {"maxActions": 0}},
            {"name": "goal behind pace raises one alert", "input": data,
             "expected": {"fingerprints": ["funnel_off_track:2026-W50"], "kinds": ["notify"]}},
            {"name": "goal on pace: no message", "input": {**data, "goal": {**data["goal"], "achieved": 7_500_000, "progressPct": 75.0}},
             "expected": {"maxActions": 0}},
        ]


def goal_pace(goal: dict[str, Any], settings: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """Progress against the share of the goal period that has passed. None when it cannot be computed."""
    from datetime import date

    if not goal.get("amount") or goal.get("progressPct") is None:
        return None
    try:
        start, end = date.fromisoformat(str(settings.get("goalStart"))), date.fromisoformat(str(settings.get("goalEnd")))
    except ValueError:
        return None
    today = now.astimezone(IST).date()
    total = (end - start).days + 1
    if total <= 0 or today < start:
        return None
    expected = round(100 * min(1.0, ((today - start).days + 1) / total), 2)
    margin = float(settings.get("offTrackMarginPct") or 0)
    progress = float(goal["progressPct"])
    return {"start": start.isoformat(), "end": end.isoformat(), "expectedPct": expected, "progressPct": progress, "marginPct": margin,
            "offTrack": progress < expected * (1 - margin / 100)}
