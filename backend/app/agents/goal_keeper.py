"""``goal_keeper`` — Goal Keeper (docs/AGENTS_PLAN.md §2b, phase 3). No AI, no messages: it publishes numbers.

It owns the revenue goal (amount, basis, period) — until 2026-12-25 three settings of Funnel ROI — and turns it into
**weekly targets**: how much Meta spend, how many leads, applications and onboarded CSPs this week needs so the goal is
still met by its end date. The targets are recomputed every week from real progress, so a slow week raises the next
week's targets. Every rate comes from NADIA's own funnel data (Meta spend and leads in NADIA, the outcome CSV of
applications and onboarded CSPs); a rate NADIA cannot compute yet is left empty with the reason, never guessed.

Output (the run's context snapshot, read by others): ``goal`` and ``targets``. Funnel ROI reads the goal from here (it
keeps only its off-track margin), and the Reporter's weekly email shows the targets. Goal Keeper proposes nothing:
Funnel ROI alone raises the "goal off track" alert, so the two never send the same message.

Knowledge base (its own): ``goal.revenue`` {amount, basis, valuePerCsp, start, end} — seeded ONCE from Funnel ROI's
saved goal settings, so nothing the owner saved is lost — and ``rule.targets`` {minLeadsForRates}.

TARA / Kiosk targets (applications in the Kiosk form, CSPs live in TARA) come later: NADIA has no source for them yet.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AdsLead, Lead
from app.services.common import IST

from .base import Agent, AgentContext, ProposedAction

DEFAULT_GOAL: dict[str, Any] = {"amount": 10_000_000, "basis": "spend", "valuePerCsp": None, "start": "2026-10-01", "end": "2026-12-31"}
DEFAULT_TARGET_RULES: dict[str, Any] = {"minLeadsForRates": 10}
# Funnel ROI's settings keys that held the goal before phase 3 → the goal.revenue field they seed.
LEGACY_GOAL_KEYS = {"goalAmount": "amount", "goalBasis": "basis", "valuePerCsp": "valuePerCsp", "goalStart": "start", "goalEnd": "end"}
LATER = "TARA / Kiosk targets (applications in the Kiosk form, CSPs live in TARA) come later: NADIA has no source for them yet."


def clean_goal(raw: dict[str, Any] | None) -> dict[str, Any]:
    goal = {**DEFAULT_GOAL, **{k: v for k, v in (raw or {}).items() if k in DEFAULT_GOAL and (v is not None or k == "valuePerCsp")}}
    if goal.get("basis") not in ("spend", "csp_value"):
        goal["basis"] = "spend"
    try:
        goal["amount"] = float(goal["amount"])
    except (TypeError, ValueError):
        goal["amount"] = float(DEFAULT_GOAL["amount"])
    for key in ("start", "end"):
        try:
            date.fromisoformat(str(goal[key]))
        except ValueError:
            goal[key] = DEFAULT_GOAL[key]
    if not (isinstance(goal.get("valuePerCsp"), (int, float)) and goal["valuePerCsp"] > 0):
        goal["valuePerCsp"] = None
    return goal


def legacy_goal(settings: dict[str, Any] | None) -> dict[str, Any]:
    """Funnel ROI's old goal settings → a goal.revenue body (only the fields that were saved)."""
    return {new: (settings or {})[old] for old, new in LEGACY_GOAL_KEYS.items() if old in (settings or {})}


def _rate(num: float | int | None, den: float | int | None) -> float | None:
    return round(float(num) / float(den), 4) if num is not None and den else None


def weekly_targets(goal: dict[str, Any], numbers: dict[str, Any], today: date, *, leads_last_7: int | None = None,
                   min_leads: int = 10) -> dict[str, Any]:
    """The weekly targets from the goal and the funnel numbers (no I/O, deterministic)."""
    start, end = date.fromisoformat(goal["start"]), date.fromisoformat(goal["end"])
    totals = numbers.get("totals") or {}
    spend, leads = totals.get("spend"), int(totals.get("leads") or 0)
    applications, onboarded = int(totals.get("applications") or 0), int(totals.get("onboarded") or 0)
    if goal["basis"] == "spend":
        achieved = spend
    else:
        achieved = round(onboarded * goal["valuePerCsp"], 2) if goal.get("valuePerCsp") else None
    days_left = (end - max(today, start)).days + 1
    weeks_left = max(1, math.ceil(days_left / 7)) if days_left > 0 else 0
    out: dict[str, Any] = {
        "goalAmount": goal["amount"], "basis": goal["basis"], "start": goal["start"], "end": goal["end"],
        "achieved": achieved, "progressPct": round(100 * achieved / goal["amount"], 2) if achieved is not None and goal["amount"] else None,
        "remaining": round(max(0.0, goal["amount"] - achieved), 2) if achieved is not None else None,
        "weeksLeft": weeks_left, "weekOf": (today - timedelta(days=today.weekday())).isoformat(),
        "rates": {"costPerLead": _rate(spend, leads) if leads >= min_leads else None,
                  "applicationsPerLead": _rate(applications, leads) if leads >= min_leads and applications else None,
                  "cspsPerApplication": _rate(onboarded, applications) if applications else None},
        "weeklySpend": None, "weeklyLeads": None, "weeklyApplications": None, "weeklyCsps": None,
        "leadsLast7Days": leads_last_7, "reasons": [], "later": LATER,
    }
    rates, reasons = out["rates"], out["reasons"]
    if today < start:
        reasons.append(f"The goal period starts on {goal['start']}.")
        return out
    if weeks_left == 0:
        reasons.append(f"The goal period ended on {goal['end']}.")
        return out
    if out["remaining"] is None:
        reasons.append("Progress cannot be measured: set the value per onboarded CSP in the goal (basis: CSP value).")
        return out
    if out["remaining"] == 0:
        reasons.append("The goal is reached: no weekly target is needed.")
        for key in ("weeklySpend", "weeklyLeads", "weeklyApplications", "weeklyCsps"):
            out[key] = 0
        return out
    if leads < min_leads:
        reasons.append(f"Fewer than {min_leads} leads in NADIA: the cost per lead and the conversion rates are not reliable yet.")
    if goal["basis"] == "spend":
        out["weeklySpend"] = round(out["remaining"] / weeks_left, 2)
        if rates["costPerLead"]:
            out["weeklyLeads"] = math.ceil(out["weeklySpend"] / rates["costPerLead"])
        elif leads >= min_leads:
            reasons.append("No Meta spend recorded against the leads: the weekly lead target needs a cost per lead.")
        if out["weeklyLeads"] is not None and rates["applicationsPerLead"]:
            out["weeklyApplications"] = math.ceil(out["weeklyLeads"] * rates["applicationsPerLead"])
        if out["weeklyApplications"] is not None and rates["cspsPerApplication"]:
            out["weeklyCsps"] = math.ceil(out["weeklyApplications"] * rates["cspsPerApplication"])
    else:
        out["weeklyCsps"] = math.ceil(out["remaining"] / goal["valuePerCsp"] / weeks_left)
        if rates["cspsPerApplication"]:
            out["weeklyApplications"] = math.ceil(out["weeklyCsps"] / rates["cspsPerApplication"])
        else:
            reasons.append("No onboarded CSPs matched to applications yet (outcome CSV): the application target is unknown.")
        if out["weeklyApplications"] is not None and rates["applicationsPerLead"]:
            out["weeklyLeads"] = math.ceil(out["weeklyApplications"] / rates["applicationsPerLead"])
        if out["weeklyLeads"] is not None and rates["costPerLead"]:
            out["weeklySpend"] = round(out["weeklyLeads"] * rates["costPerLead"], 2)
    if not applications:
        reasons.append("No applications in the outcome CSV yet: application and CSP targets wait for it.")
    return out


def leads_since(db: Session, since: datetime) -> int:
    ads = db.scalar(select(func.count()).select_from(AdsLead).where(AdsLead.created_at >= since)) or 0
    organic = db.scalar(select(func.count()).select_from(Lead).where(Lead.created_at >= since)) or 0
    return int(ads) + int(organic)


class GoalKeeper(Agent):
    key = "goal_keeper"
    title = "Goal Keeper"
    description = ("Owns the revenue goal (₹1 crore, 1 Oct–31 Dec 2026 by default) and turns it into weekly spend, lead, application "
                   "and CSP targets, recomputed every week from real progress. Publishes the targets; Funnel ROI and the Reporter "
                   "read them. Sends nothing itself.")
    required_sources = ()
    optional_sources = ("meta_ads",)
    tools: tuple[str, ...] = ()
    default_schedule = "weekly mon 08:30"
    default_limits = {"max_actions_per_run": 1, "daily_action_cap": 2, "dedupe_hours": 168, "action_ttl_hours": 120}
    default_settings: dict[str, Any] = {}
    implemented = True
    trigger_label = "Weekly (Mon 08:30 IST, before Funnel ROI) + manual"
    minutes_saved_per_action = 30.0

    def seed_inputs(self, db: Session, workspace_id: str, saved_settings: dict[str, Any]) -> dict[str, Any]:
        """One-time copy of Funnel ROI's saved goal settings (the goal moved here on 2026-12-25)."""
        from app.models import Agent as AgentRow

        funnel = db.scalar(select(AgentRow.settings).where(AgentRow.workspace_id == workspace_id, AgentRow.key == "funnel_roi"))
        return {**saved_settings, "legacyGoal": legacy_goal(funnel if isinstance(funnel, dict) else {})}

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"kind": "rule", "key": "goal.revenue", "body": clean_goal(saved_settings.get("legacyGoal") or {}),
             "note": "The revenue goal and its period (moved from Funnel ROI's settings)."},
            {"kind": "threshold", "key": "rule.targets", "body": dict(DEFAULT_TARGET_RULES),
             "note": "Below this many leads the cost per lead and conversion rates are not used."},
        ]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        from .funnel_roi import compute, lead_index, load_store

        goal = clean_goal(ctx.knowledge.body("goal.revenue", {}) if ctx.knowledge else {})
        rules = {**DEFAULT_TARGET_RULES, **((ctx.knowledge.body("rule.targets", {}) if ctx.knowledge else {}) or {})}
        index = lead_index(ctx.db, ctx.settings)
        store = load_store(ctx.db)
        numbers = compute(index, store.get("rows") or [], {"goalAmount": goal["amount"], "goalBasis": goal["basis"],
                                                           "valuePerCsp": goal["valuePerCsp"]})
        today = ctx.now.astimezone(IST).date()
        targets = weekly_targets(goal, numbers, today, leads_last_7=leads_since(ctx.db, ctx.now - timedelta(days=7)),
                                 min_leads=int(rules.get("minLeadsForRates") or 10))
        notes = list(targets["reasons"]) + [LATER]
        return {"observedAt": ctx.now.isoformat(), "goal": {**goal, "achieved": targets["achieved"], "progressPct": targets["progressPct"]},
                "targets": targets, "totals": numbers["totals"], "notes": notes}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        return []  # output only: the targets are published in the run snapshot; Funnel ROI owns the off-track alert

    def golden_cases(self) -> list[dict[str, Any]]:
        targets = weekly_targets(clean_goal({}), {"totals": {"spend": 2_000_000, "leads": 400, "applications": 40, "onboarded": 10}},
                                 date(2026, 12, 7))
        return [
            {"name": "targets are published, never sent", "input": {"observedAt": "2026-12-07T03:00:00+00:00", "targets": targets},
             "expected": {"maxActions": 0}},
        ]
