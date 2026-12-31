"""``ad_launcher`` — Ad Launcher (docs/AGENTS_PLAN.md §2b, phase 3). No AI.

It publishes to Meta the campaign drafts a person approved: the Ad Studio drafts the Campaign planner created
(``create_campaign_draft`` actions that are done and were decided by a team member). Before proposing a launch it runs
its own checklist (knowledge ``rule.launch_checklist``): daily and total budget caps, targeting present, the copy passes
the blocking compliance rules (Compliance guard's check, called as a service), a tracked apply link (UTM tags on the
ad) and a picture. A draft that passes becomes one ``launch_campaign_draft`` proposal — it ALWAYS needs approval, at
every autonomy level, because it can lead to spend — and Meta creates every object PAUSED, so nothing spends until a
person activates it in the Ad Studio. A draft that fails the checklist becomes a task naming what is missing.

Without the ``ads_management`` permission (no ad account connected for publishing) the agent proposes nothing, never
calls Meta and publishes ``waitingForPermission: ["ads_management"]``; the Agents page shows "waiting for Meta
permission ads_management" and the Ops watchdog flags it weekly. The Ad Studio's own Publish button still works for
people (the same path, ``studio.publish_live``).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.models import AdsStudioDraft, AgentAction

from . import tools_ads  # noqa: F401  (registers launch_campaign_draft)
from .base import Agent, AgentContext, ProposedAction

DEFAULT_CHECKLIST: dict[str, Any] = {
    "maxDailyBudget": 2000, "maxTotalBudget": 60000, "requireTargeting": True, "requireCompliance": True,
    "requireTrackedLink": True, "requireImage": True, "trackedParams": ["utm_source", "utm_campaign"], "lookbackDays": 30,
}
PERMISSION = "ads_management"


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


def checklist_problems(draft: dict[str, Any], rules: dict[str, Any]) -> list[str]:
    """What stops one draft from launching (empty = ready). ``draft`` is the snapshot shape built in ``collect``."""
    problems: list[str] = []
    daily, days = draft.get("dailyBudget"), draft.get("days") or 1
    if not isinstance(daily, (int, float)) or daily <= 0:
        problems.append("no daily budget")
    else:
        if daily > float(rules.get("maxDailyBudget") or 0):
            problems.append(f"daily budget ₹{daily:,.0f} is above the cap ₹{float(rules['maxDailyBudget']):,.0f}")
        total = daily * days
        if total > float(rules.get("maxTotalBudget") or 0):
            problems.append(f"total budget ₹{total:,.0f} is above the cap ₹{float(rules['maxTotalBudget']):,.0f}")
    if rules.get("requireTargeting") and not draft.get("hasTargeting"):
        problems.append("no targeting (no resolved district or location)")
    if rules.get("requireCompliance") and draft.get("complianceBlocks"):
        problems.append("the copy fails compliance: " + ", ".join(draft["complianceBlocks"]))
    if rules.get("requireTrackedLink") and not draft.get("leadForm"):
        tags = str(draft.get("urlTags") or "") + "&" + str(draft.get("destinationUrl") or "")
        missing = [p for p in rules.get("trackedParams") or [] if f"{p}=" not in tags]
        if missing:
            problems.append("the apply link is not tracked (missing " + ", ".join(missing) + ")")
    if rules.get("requireImage") and not draft.get("hasImage"):
        problems.append("no picture")
    return problems


class AdLauncher(Agent):
    key = "ad_launcher"
    title = "Ad Launcher"
    description = ("Publishes the campaign drafts a person approved to Meta, all PAUSED, after its own checklist: budget caps, "
                   "targeting, compliance and a tracked apply link. Every launch needs approval. Waits for the Meta "
                   "permission ads_management when it is missing.")
    required_sources = ()
    optional_sources = ("meta_ads",)
    tools = ("launch_campaign_draft", "create_task")
    default_schedule = "daily 10:00"
    default_limits = {"max_actions_per_run": 3, "daily_action_cap": 5, "dedupe_hours": 72, "action_ttl_hours": 72}
    default_settings: dict[str, Any] = {}
    implemented = True
    trigger_label = "Daily 10:00 IST + manual"
    minutes_saved_per_action = 20.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"kind": "rule", "key": "rule.launch_checklist", "body": dict(DEFAULT_CHECKLIST),
                 "note": "What a draft needs before Ad Launcher proposes publishing it (budget caps in ₹)."}]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        from .compliance_rules import check_content, effective_rules, saved_rules
        from .tools_ads import _missing_meta

        rules = {**DEFAULT_CHECKLIST, **((ctx.knowledge.body("rule.launch_checklist", {}) if ctx.knowledge else {}) or {})}
        missing = _missing_meta(ctx)
        since = ctx.now - timedelta(days=int(rules.get("lookbackDays") or 30))
        approved = ctx.db.scalars(select(AgentAction).where(
            AgentAction.agent_key == "campaign_planner", AgentAction.kind == "create_campaign_draft", AgentAction.status == "done",
            AgentAction.decided_by.is_not(None), AgentAction.created_at >= since).order_by(AgentAction.created_at))
        compliance = effective_rules(saved_rules(ctx.db))
        drafts: list[dict[str, Any]] = []
        for action in approved:
            draft_id = (action.result or {}).get("draftId")
            draft = ctx.db.get(AdsStudioDraft, draft_id) if draft_id else None
            if draft is None or draft.mode == "live":
                continue
            targeting, payload = draft.targeting or {}, draft.payload or {}
            dest = (draft.brief or {}).get("destination") or {}
            ad = payload.get("ad") or {}
            copy = draft.copy or {}
            text = "\n".join(str(copy.get(k) or "") for k in ("headline", "primary_text", "description"))
            blocks = [f["label"] for f in check_content(text, {"channel": "ad"}, compliance) if f["severity"] == "block"]
            drafts.append({
                "draftId": draft.id, "campaignId": draft.campaign_id, "plannerActionId": action.id,
                "approvedBy": action.decided_by, "name": (action.payload or {}).get("name") or draft.id,
                "dailyBudget": targeting.get("daily_budget"), "days": targeting.get("schedule_days") or 1,
                "hasTargeting": bool(targeting.get("states") or targeting.get("districts") or targeting.get("geo_locations")
                                     or targeting.get("village_codes")),
                "leadForm": dest.get("type") == "lead_form", "destinationUrl": dest.get("url"), "urlTags": ad.get("url_tags"),
                "hasImage": draft.image_content_type is not None, "complianceBlocks": blocks, "headline": copy.get("headline"),
                "primaryText": copy.get("primary_text"),
            })
        notes = [] if not missing else [f"Waiting for Meta permission {PERMISSION}: {missing}"]
        return {"observedAt": ctx.now.isoformat(), "checklist": rules, "drafts": drafts,
                "waitingForPermission": [PERMISSION] if missing else [], "notes": notes}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        if snapshot.get("waitingForPermission"):
            return []  # never call Meta without ads_management; the Agents page and the Ops watchdog show the wait
        rules = {**DEFAULT_CHECKLIST, **(snapshot.get("checklist") or {})}
        out: list[ProposedAction] = []
        for d in snapshot.get("drafts") or []:
            problems = checklist_problems(d, rules)
            evidence = [_ev("Draft", d.get("name"), "ads_studio_drafts"), _ev("Approved by", d.get("approvedBy"), "campaign_planner action"),
                        _ev("Daily budget", d.get("dailyBudget"), "ads_studio_drafts.targeting")]
            if problems:
                out.append(ProposedAction(
                    kind="create_task", fingerprint=f"launch_blocked:{d['draftId']}:{len(problems)}", risk="low", confidence=0.8,
                    target_type="ads_studio_draft", target_id=d["draftId"],
                    rationale="The approved draft does not pass Ad Launcher's checklist, so it is not proposed for publishing: " + "; ".join(problems) + ".",
                    evidence=evidence,
                    payload={"title": f"Fix the draft before launch: {d.get('name')}", "href": f"/campaigns/new?draft={d['draftId']}",
                             "agentTitle": self.title, "category": "ads", "body": "Ad Launcher's checklist found: " + "; ".join(problems) + "."},
                ))
                continue
            out.append(ProposedAction(
                kind="launch_campaign_draft", fingerprint=f"launch:{d['draftId']}", risk="high", confidence=0.7,
                target_type="ads_studio_draft", target_id=d["draftId"], expires_in=timedelta(hours=72),
                rationale=("A person approved this Campaign planner draft and it passes the checklist (budget caps, targeting, compliance, "
                           "tracked link, picture). Approving publishes it to Meta PAUSED: nothing spends until someone activates it."),
                evidence=[*evidence, _ev("Checklist", "passed", "ad_launcher knowledge rule.launch_checklist")],
                payload={"draftId": d["draftId"], "campaignId": d.get("campaignId"), "title": f"Launch (paused): {d.get('name')}",
                         "dailyBudget": d.get("dailyBudget"), "days": d.get("days"), "headline": d.get("headline"),
                         "primaryText": d.get("primaryText"), "agentTitle": self.title},
            ))
        return out

    def golden_cases(self) -> list[dict[str, Any]]:
        ready = {"draftId": "ads_eval1", "name": "Eval draft", "dailyBudget": 500, "days": 7, "hasTargeting": True, "leadForm": False,
                 "urlTags": "utm_source=fb&utm_medium=paid&utm_campaign={{campaign.id}}&utm_term={{site_source_name}}&placement={{placement}}",
                 "hasImage": True, "complianceBlocks": []}
        return [
            {"name": "an approved draft that passes is proposed for launch",
             "input": {"drafts": [ready], "waitingForPermission": []},
             "expected": {"kinds": ["launch_campaign_draft"], "fingerprints": ["launch:ads_eval1"], "maxActions": 1}},
            {"name": "without ads_management nothing is proposed",
             "input": {"drafts": [ready], "waitingForPermission": ["ads_management"]}, "expected": {"maxActions": 0}},
            {"name": "over the budget cap becomes a task",
             "input": {"drafts": [{**ready, "dailyBudget": 9000}], "waitingForPermission": []},
             "expected": {"kinds": ["create_task"], "maxActions": 1}},
        ]
