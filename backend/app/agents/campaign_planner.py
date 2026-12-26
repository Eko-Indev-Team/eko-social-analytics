"""``campaign_planner`` — agent #4 of docs/AGENTS_PLAN.md. Weekly (Monday) and on Run now.

It ranks the districts with SBI coverage (Ad Studio's reference datasets: existing-CSP anchors, Punjab/Haryana tehsils
and CSP villages with PIN codes — the same data behind ``records.sbi_service_pincodes``) by **expected leads per ₹**:

* expected CPL = the district's own history (estimated spend ÷ leads: each ad's spend is shared over its targeted PIN
  codes, as the Performance report does; leads are counted by the PIN code they submitted) when it has at least
  ``minLeadsForDistrictCpl`` leads, else the state's Lead Form CPL (the Performance report's state table), else the
  account's CPL. No history at all → no proposal (no made-up numbers);
* districts with coverage but no campaign in the last ``recentDays`` days get an **exploration bonus**;
* districts already in a NADIA campaign that is draft / scheduled / active, the saturated Ad Studio districts and the
  ``excludeDistricts`` setting are left out.

It proposes 1–``maxProposals`` ``create_campaign_draft`` actions (low risk: a draft campaign + a dry-run Ad Studio
draft, nothing is published), each with the platform (the cheaper of Facebook / Instagram by at least
``platformMarginPct`` %, else both), districts, daily budget (from the weekly lead goal, inside the budget limits),
dates, lead goal and the rationale. Text is templated, no AI (``ai_rewrite`` is an unused hook).

The weekly lead target is Goal Keeper's (phase 3, one owner per job): ``targets.weeklyLeads`` of its latest succeeded
run, read with ``latest_output`` during collection. Without one, Campaign planner's old saved ``weeklyLeadGoal``, then
the default (70); ``settings.weeklyLeadGoalSource`` says which one was used ("goal_keeper", "campaign_planner_saved",
"default").
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AdsLead, AdsMetaAd, AdsStudioDraft, AdsTargetingRecord, Campaign
from app.services.ads import platform_split, records
from app.services.ads.reports import performance
from app.services.ads.studio import rules, targeting as tg
from app.services.common import IST

from . import tools_ads  # noqa: F401  (registers create_campaign_draft)
from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent

DEFAULT_SETTINGS: dict[str, Any] = {
    "weeklyLeadGoal": 70,
    "minDailyBudget": 300,
    "maxDailyBudget": 2000,
    "maxTotalDailyBudget": 5000,
    "durationDays": 14,
    "startInDays": 1,
    "maxProposals": 3,
    "districtsPerCampaign": 2,
    "explorationBonusPct": 25,
    "recentDays": 30,
    "minLeadsForDistrictCpl": 5,
    "platformMarginPct": 15,
    "excludeDistricts": [],
}
NAME_TEMPLATE = "{districts} · leads · from {start}"

LEAD_TARGET_SOURCE_LABELS = {"goal_keeper": "Goal Keeper targets.weeklyLeads (latest run)",
                             "campaign_planner_saved": "agents.settings.weeklyLeadGoal (old Campaign planner setting)",
                             "default": "default lead target (70 a week)"}
# The weekly lead target moved to Goal Keeper (phase 3): this key is no longer this agent's setting.
LEAD_TARGET_KEYS = ("weeklyLeadGoal",)
# Goal Keeper's weekly lead target is 0 once the goal is reached: no new draft campaigns then.
REACHED = "The goal is reached, so no new draft campaigns are proposed."


def lead_target(db: Session, raw: dict[str, Any] | None, *, workspace_id: str | None = None) -> dict[str, Any]:
    """The weekly lead target to plan towards: ``{"weeklyLeads", "source", "asOf", "reason"}``.

    From Goal Keeper's latest succeeded run (``targets.weeklyLeads``; 0 once the goal is reached); without one, this
    agent's old saved ``weeklyLeadGoal``, then the default. ``source`` is "goal_keeper", "campaign_planner_saved" or
    "default". ``reason`` says why there is no target to plan towards: Goal Keeper's own reason when its latest run
    published none (the goal period ended or has not started, too few leads for a cost per lead), or that the goal is
    reached (target 0); else None."""
    from .outputs import latest_output

    published, finished = latest_output(db, "goal_keeper", workspace_id=workspace_id)
    targets = published.get("targets") if isinstance(published.get("targets"), dict) else {}
    reasons = [str(r) for r in targets.get("reasons") or [] if r] if isinstance(targets.get("reasons"), list) else []
    weekly = targets.get("weeklyLeads")
    if isinstance(weekly, (int, float)) and not isinstance(weekly, bool) and weekly >= 0:
        return {"weeklyLeads": float(weekly), "source": "goal_keeper", "asOf": finished.isoformat() if finished else None,
                "reason": REACHED if weekly == 0 else None}
    reason = reasons[0] if finished is not None and reasons else None
    try:
        saved = float((raw or {})["weeklyLeadGoal"])
    except (KeyError, TypeError, ValueError):
        saved = None
    if saved is not None and saved > 0:
        return {"weeklyLeads": saved, "source": "campaign_planner_saved", "asOf": None, "reason": reason}
    return {"weeklyLeads": float(DEFAULT_SETTINGS["weeklyLeadGoal"]), "source": "default", "asOf": None, "reason": reason}


def ai_rewrite(text: str) -> str:  # optional, off: owner said no AI for now (never called)
    return text


def _norm(name: Any) -> str:
    return " ".join(str(name or "").split()).upper()


def campaign_name(template: Any, districts: str, start: str) -> str:
    """The draft's name from the knowledge-base template; the code default when the template is missing or broken."""
    try:
        return str(template or NAME_TEMPLATE).format(districts=districts, start=start)[:200]
    except (KeyError, IndexError, ValueError):
        return NAME_TEMPLATE.format(districts=districts, start=start)


def effective_settings(row: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    for key, value in (row or {}).items():
        if key == "excludeDistricts":
            items = value if isinstance(value, list) else str(value or "").split(",")
            out[key] = [" ".join(str(d).split()) for d in items if str(d).strip()]
        elif key in DEFAULT_SETTINGS:
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                pass
    return out


def _money(v: float | None) -> str:
    return "—" if v is None else f"₹{v:,.0f}"


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


class CampaignPlanner(Agent):
    key = "campaign_planner"
    title = "Campaign planner"
    description = ("Weekly: ranks districts with SBI coverage by expected leads per rupee (past cost per lead by district, state and "
                   "platform, plus a bonus for districts not tried recently) and creates draft campaigns (dry run) towards Goal Keeper's weekly lead target.")
    required_sources = ()
    optional_sources = ("meta_ads",)
    tools = ("create_campaign_draft",)
    default_schedule = "weekly mon 09:00"
    default_limits = {"max_actions_per_run": 3, "dedupe_hours": 24 * 7}
    default_settings = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULT_SETTINGS.items() if k not in LEAD_TARGET_KEYS}
    moved_settings_keys = {k: "goal_keeper" for k in LEAD_TARGET_KEYS}
    implemented = True
    trigger_label = "Weekly (Mon) + manual"
    minutes_saved_per_action = 30.0

    # ------------------------------------------------------------------------------------------------ collect
    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """How a campaign draft is named ({districts}, {start}). The ranking numbers stay in settings."""
        return [{"kind": "template", "key": "template.campaign_name", "body": {"text": NAME_TEMPLATE}}]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        from app.services.ads.studio.service import load_datasets

        db, now = ctx.db, ctx.now
        raw = ctx.agent.settings if ctx.agent is not None else None
        cfg = effective_settings(raw)
        target = lead_target(db, raw)
        cfg["weeklyLeadGoal"] = target["weeklyLeads"]
        notes: list[str] = []
        if target["source"] != "goal_keeper":
            if target["reason"]:
                notes.append(f"Goal Keeper: {target['reason']}")
            notes.append("No weekly lead target from Goal Keeper: the target comes from "
                         + ("Campaign planner's old saved setting." if target["source"] == "campaign_planner_saved" else "the default (70 leads a week)."))
        elif target["weeklyLeads"] <= 0:
            notes.append("Goal Keeper's weekly lead target is 0 (the goal is reached): no new draft campaigns are proposed.")
        datasets = load_datasets(db)
        villages = tg.load_villages(datasets)
        anchors = tg.load_anchors(datasets)
        sbi_pins = records.sbi_service_pincodes(db)
        pin_district: dict[str, str] = {v["pincode"]: v["district"] for v in villages if v.get("pincode")}
        districts: list[dict[str, Any]] = []
        if anchors or villages:
            for d in tg.districts_available(datasets):
                key = _norm(d["name"])
                pins = sorted({p for p, name in pin_district.items() if _norm(name) == key})
                districts.append({"name": d["name"], "state": d.get("state"), "anchors": d["anchor_count"], "villages": d["village_count"],
                                  "sbiPincodes": len([p for p in pins if p in sbi_pins]), "excluded": d["excluded"]})
        else:
            notes.append("No SBI coverage reference data (run import_admarketer_reference): no districts to plan for.")

        # District history: spend shared over each ad's targeted PIN codes; leads by the PIN code they submitted.
        recent_since = (now - timedelta(days=int(cfg["recentDays"]))).astimezone(IST).date().isoformat()
        hist: dict[str, dict[str, Any]] = {}
        ads = list(db.scalars(select(AdsMetaAd)))
        targeting_pins = {r.campaign_id: list(r.pincodes or []) for r in db.scalars(select(AdsTargetingRecord))}
        for a in ads:
            pins = [str(p) for p in ((a.targeting or {}).get("targeted_pincodes") or targeting_pins.get(a.campaign_id) or [])]
            spend = float((a.metrics or {}).get("spend") or 0)
            mapped = [pin_district[p] for p in pins if p in pin_district]
            for name in mapped:
                h = hist.setdefault(_norm(name), {"spend": 0.0, "leads": 0, "qualified": 0, "lastTargeted": None})
                h["spend"] += spend / len(pins) if pins else 0.0
                built = (a.created_time or "")[:10] or None
                if built and (h["lastTargeted"] is None or built > h["lastTargeted"]):
                    h["lastTargeted"] = built
        for pin, qualified in db.execute(select(AdsLead.submitted_pincode, AdsLead.qualified).where(AdsLead.submitted_pincode.is_not(None))):
            name = pin_district.get(str(pin))
            if name:
                h = hist.setdefault(_norm(name), {"spend": 0.0, "leads": 0, "qualified": 0, "lastTargeted": None})
                h["leads"] += 1
                h["qualified"] += 1 if qualified else 0
        for d in db.scalars(select(AdsStudioDraft.targeting).where(AdsStudioDraft.created_at >= now - timedelta(days=int(cfg["recentDays"])))):
            for name in (d or {}).get("districts") or []:
                h = hist.setdefault(_norm(name), {"spend": 0.0, "leads": 0, "qualified": 0, "lastTargeted": None})
                h["lastTargeted"] = max(h["lastTargeted"] or "", recent_since)
        history = {k: {**v, "spend": round(v["spend"], 2)} for k, v in hist.items()}

        planned: set[str] = set()
        current = []
        for c in db.scalars(select(Campaign).where(Campaign.status.in_(("draft", "scheduled", "active")))):
            regions = [str(r) for r in (c.target_regions or [])]
            planned.update(_norm(r) for r in regions)
            current.append({"id": c.id, "name": c.name, "status": getattr(c.status, "value", c.status), "platform": c.platform,
                            "regions": regions[:20], "leadGoal": c.lead_goal})

        states: list[dict[str, Any]] = []
        account = {"spend": 0.0, "leads": 0}
        if ads:
            report = performance.build(records.load_ad_records(db), records.load_signups(db))
            states = [{"state": s["state"], "spend": s["spend"], "leads": s["leads"], "cpl": s["cost_per_lead"]} for s in report["states"]]
            form = [a for a in ads if a.channel == "lead_form"]
            account["spend"] = round(sum(float((a.metrics or {}).get("spend") or 0) for a in form), 2)
            ids = [a.ad_id for a in form]
            account["leads"] = (db.scalar(select(func.count()).select_from(AdsLead).where(AdsLead.ad_id.in_(ids))) or 0) if ids else 0
        else:
            notes.append("No Meta ads history in NADIA: no cost per lead to plan with.")
        split = platform_split.split([(a.ad_id, a.breakdowns) for a in ads], platform_split.lead_counts(db)) if ads else {}

        name_template = str((for_agent(ctx, self).body("template.campaign_name", {}) or {}).get("text") or NAME_TEMPLATE)
        return {"observedAt": now.isoformat(), "settings": {**cfg, "weeklyLeadGoalSource": target["source"]}, "leadTarget": target,
                "nameTemplate": name_template, "districts": districts, "history": history, "states": states,
                "account": account, "platformSplit": split, "currentCampaigns": current, "plannedDistricts": sorted(planned),
                "savedExcluded": list(rules.EXCLUDED_DISTRICTS), "notes": notes}

    # --------------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        cfg = effective_settings(snapshot.get("settings"))
        if cfg["weeklyLeadGoal"] <= 0:  # Goal Keeper: the goal is reached, no more leads needed this week
            return []
        now =datetime.fromisoformat(snapshot.get("observedAt")) if snapshot.get("observedAt") else datetime.now(IST)
        today = now.astimezone(IST).date()
        history = snapshot.get("history") or {}
        planned = {_norm(d) for d in snapshot.get("plannedDistricts") or []}
        excluded = {_norm(d) for d in [*cfg["excludeDistricts"], *(snapshot.get("savedExcluded") or [])]}
        state_cpl = {_norm(s["state"]): s for s in snapshot.get("states") or [] if s.get("cpl") and (s.get("leads") or 0) >= cfg["minLeadsForDistrictCpl"]}
        account = snapshot.get("account") or {}
        account_cpl = account["spend"] / account["leads"] if account.get("leads") else None
        recent_since = (today - timedelta(days=int(cfg["recentDays"]))).isoformat()

        ranked = []
        for d in snapshot.get("districts") or []:
            key = _norm(d["name"])
            if d.get("excluded") or key in excluded or key in planned:
                continue
            h = history.get(key) or {}
            if (h.get("leads") or 0) >= cfg["minLeadsForDistrictCpl"] and h.get("spend"):
                cpl, basis = h["spend"] / h["leads"], "district history"
            elif d.get("state") and _norm(d["state"]) in state_cpl:
                cpl, basis = state_cpl[_norm(d["state"])]["cpl"], f"{d['state']} state CPL"
            elif account_cpl:
                cpl, basis = account_cpl, "account CPL"
            else:
                continue  # no cost history at all: no number to plan with
            recent = bool(h.get("lastTargeted") and h["lastTargeted"] >= recent_since)
            bonus = 0.0 if recent else cfg["explorationBonusPct"] / 100
            ranked.append({**d, "cpl": round(cpl, 2), "basis": basis, "score": (1 / cpl) * (1 + bonus), "bonus": bonus, "recent": recent,
                           "leads": h.get("leads", 0), "spend": h.get("spend", 0.0), "lastTargeted": h.get("lastTargeted")})
        if not ranked:
            return []
        ranked.sort(key=lambda r: (-r["score"], r["name"]))

        per = max(1, int(cfg["districtsPerCampaign"]))
        groups = [ranked[i:i + per] for i in range(0, len(ranked), per)][: max(1, min(3, int(cfg["maxProposals"])))]

        split = snapshot.get("platformSplit") or {}
        fb, ig = (split.get("facebook") or {}).get("cpl"), (split.get("instagram") or {}).get("cpl")
        platform, platform_why = "both", "Facebook and Instagram cost about the same per lead (or one has no leads yet)"
        if fb and ig:
            margin = cfg["platformMarginPct"] / 100
            if fb <= ig * (1 - margin):
                platform, platform_why = "facebook", f"Facebook costs {_money(fb)} per lead against {_money(ig)} on Instagram"
            elif ig <= fb * (1 - margin):
                platform, platform_why = "instagram", f"Instagram costs {_money(ig)} per lead against {_money(fb)} on Facebook"

        days = max(1, int(cfg["durationDays"]))
        start = today + timedelta(days=max(0, int(cfg["startInDays"])))
        end = start + timedelta(days=days - 1)
        leads_per_day = cfg["weeklyLeadGoal"] / 7 / len(groups)
        source_key = str((snapshot.get("settings") or {}).get("weeklyLeadGoalSource") or "default")
        lead_source = LEAD_TARGET_SOURCE_LABELS.get(source_key, LEAD_TARGET_SOURCE_LABELS["default"])
        budgets = []
        for g in groups:
            cpl = sum(r["cpl"] for r in g) / len(g)
            budgets.append(min(cfg["maxDailyBudget"], max(cfg["minDailyBudget"], leads_per_day * cpl)))
        total = sum(budgets)
        if total > cfg["maxTotalDailyBudget"] > 0:
            budgets = [b * cfg["maxTotalDailyBudget"] / total for b in budgets]
        week = today.isocalendar()

        out: list[ProposedAction] = []
        for g, daily in zip(groups, budgets):
            daily = round(daily / 50) * 50 or 50.0
            cpl = sum(r["cpl"] for r in g) / len(g)
            goal = int(daily * days / cpl) if cpl else 0
            names = [r["name"] for r in g]
            src = "ads_reference_datasets + ads_meta_ads + ads_leads"
            evidence = []
            for r in g:
                evidence.append(_ev(f"{r['name']} ({r.get('state') or 'state unknown'})",
                                    f"expected CPL {_money(r['cpl'])} ({r['basis']}); {r['leads']} leads, {_money(r['spend'])} est. spend; "
                                    f"SBI PIN codes {r.get('sbiPincodes', 0)}, CSP anchors {r.get('anchors', 0)}; "
                                    + ("exploration bonus +" + f"{r['bonus'] * 100:.0f}%" if r["bonus"] else f"last targeted {r['lastTargeted']}"), src))
            evidence += [_ev("Facebook CPL", _money(fb), "ads platform split"), _ev("Instagram CPL", _money(ig), "ads platform split"),
                         _ev("Weekly lead target", int(cfg["weeklyLeadGoal"]), lead_source),
                         _ev("Daily budget limits", f"{_money(cfg['minDailyBudget'])}–{_money(cfg['maxDailyBudget'])}, total ≤ {_money(cfg['maxTotalDailyBudget'])}",
                             "campaign_planner settings"),
                         _ev("Current campaigns (draft / scheduled / active)", len(snapshot.get("currentCampaigns") or []), "campaigns")]
            explore = [r["name"] for r in g if r["bonus"]]
            rationale = (f"{' and '.join(names)} rank highest on expected leads per rupee (about {_money(cpl)} per lead). "
                         + (f"{', '.join(explore)} {'has' if len(explore) == 1 else 'have'} SBI coverage but no campaign in the last "
                            f"{int(cfg['recentDays'])} days, so {'it gets' if len(explore) == 1 else 'they get'} an exploration bonus. " if explore else "")
                         + f"Platform: {platform} ({platform_why}). {_money(daily)} a day for {days} days aims at about {goal} leads. "
                         "This only creates drafts; nothing is published.")
            name = campaign_name(snapshot.get("nameTemplate"), " + ".join(names), start.strftime("%d %b"))
            out.append(ProposedAction(
                kind="create_campaign_draft", fingerprint=f"plan:{'+'.join(sorted(_norm(n) for n in names))}:{week[0]}-W{week[1]:02d}",
                risk="low", confidence=0.7 if all(r["basis"] == "district history" for r in g) else 0.55, rationale=rationale, evidence=evidence,
                target_type="districts", target_id=",".join(names)[:64],
                payload={"title": f"Draft campaign: {' + '.join(names)}", "name": name, "platform": platform, "districts": names,
                         "dailyBudget": daily, "startDate": start.isoformat(), "endDate": end.isoformat(), "leadGoal": goal,
                         "expectedCpl": round(cpl, 2), "angle": "general_opportunity", "captionIndex": 1},
            ))
        return out

    # -------------------------------------------------------------------------------------------- golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        base = {"observedAt": "2026-12-07T03:30:00+00:00", "settings": DEFAULT_SETTINGS, "states": [], "platformSplit": {},
                "currentCampaigns": [], "plannedDistricts": [], "savedExcluded": ["Kheri"]}
        districts = [{"name": "Testpur", "state": "Uttar Pradesh", "anchors": 2, "villages": 0, "sbiPincodes": 0, "excluded": False},
                     {"name": "Samplegarh", "state": "Haryana", "anchors": 1, "villages": 0, "sbiPincodes": 0, "excluded": False},
                     {"name": "Kheri", "state": "Uttar Pradesh", "anchors": 1, "villages": 0, "sbiPincodes": 0, "excluded": True}]
        history = {"TESTPUR": {"spend": 2000.0, "leads": 20, "qualified": 5, "lastTargeted": "2026-12-01"}}
        return [
            {"name": "no reference data raises nothing", "input": {**base, "districts": [], "history": {}, "account": {}}, "expected": {"maxActions": 0}},
            {"name": "no cost history raises nothing", "input": {**base, "districts": districts, "history": {}, "account": {"spend": 0, "leads": 0}},
             "expected": {"maxActions": 0}},
            {"name": "plans covered districts, never the saturated one",
             "input": {**base, "districts": districts, "history": history, "account": {"spend": 5000.0, "leads": 25}},
             "expected": {"kinds": ["create_campaign_draft"], "fingerprints": ["plan:SAMPLEGARH+TESTPUR:2026-W50"], "maxActions": 3}},
        ]
