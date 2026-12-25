"""Follow-through watchdog (added 2026-12-24): makes sure no approval runs out unseen.

Once a day at 10:00 it looks for proposals in the inbox that expire within the next N hours (default 12) and sends ONE
digest that names the agent each one belongs to, so the team knows whose proposal is waiting.

Since 2026-12-25 (one owner per job, docs/AGENTS_PLAN.md §2b ⑤) it watches only these deadlines. Unanswered comments
are the Engagement responder's job, and an agent switched off while its data is waiting is the Ops watchdog's alert.

It only notifies (in-app, plus email to Owners/Admins when SMTP is set); it never decides an approval by itself.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.models import AgentAction
from app.services.common import IST

from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent

DEFAULT_SETTINGS: dict[str, Any] = {"expiringWithinHours": 12}
DIGEST_LINE = "• {count} approval(s) in the inbox expire within {within} h (the first in about {first} h)."
DIGEST_RATIONALE = "Proposals in the inbox will expire unseen unless someone decides them; one digest instead of many alerts."


def _fill(template: str, values: dict[str, Any]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


class FollowThrough(Agent):
    key = "follow_through"
    title = "Follow-through watchdog"
    description = ("Once a day at 10:00 checks that no approval runs out unseen: proposals that expire soon, with the agent "
                   "each one belongs to. Sends one short digest to the team.")
    required_sources = ()
    optional_sources = ()
    tools = ("notify",)
    default_schedule = "daily 10:00"
    default_limits = {"max_actions_per_run": 1, "daily_action_cap": 3, "dedupe_hours": 20, "action_ttl_hours": 24}
    default_settings = DEFAULT_SETTINGS
    implemented = True
    trigger_label = "Daily 10:00"
    minutes_saved_per_action = 10.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """The digest's wording: its first line ({count}, {within}, {first}) and why one digest is sent."""
        return [{"kind": "template", "key": "template.digest_line", "body": {"text": DIGEST_LINE}},
                {"kind": "playbook", "key": "playbook.why_digest", "body": {"text": DIGEST_RATIONALE}}]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = {**DEFAULT_SETTINGS, **(getattr(ctx.agent, "settings", None) or {})}
        within = timedelta(hours=float(cfg["expiringWithinHours"]))
        expiring = [{"id": a.id, "agentKey": a.agent_key, "kind": a.kind, "expiresAt": a.expires_at.isoformat()}
                    for a in db.scalars(select(AgentAction).where(AgentAction.status == "proposed", AgentAction.expires_at.is_not(None),
                                                                  AgentAction.expires_at > now, AgentAction.expires_at <= now + within))]
        pending = db.scalar(select(func.count()).select_from(AgentAction).where(AgentAction.status == "proposed")) or 0
        kb = for_agent(ctx, self)
        wording = {"digestLine": (kb.body("template.digest_line", {}) or {}).get("text"), "why": (kb.body("playbook.why_digest", {}) or {}).get("text")}
        return {"observedAt": now.isoformat(), "settings": cfg, "expiring": expiring, "pendingTotal": int(pending), "wording": wording}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        cfg = {**DEFAULT_SETTINGS, **(snapshot.get("settings") or {})}
        expiring = snapshot.get("expiring") or []
        if not expiring:
            return []

        from .registry import AGENTS

        by_agent: dict[str, int] = {}
        for a in expiring:
            title = AGENTS[a["agentKey"]].title if a.get("agentKey") in AGENTS else (a.get("agentKey") or "unknown agent")
            by_agent[title] = by_agent.get(title, 0) + 1
        soonest = min(_dt(a["expiresAt"]) for a in expiring)
        hours = max(1, round((soonest - now).total_seconds() / 3600))
        wording = snapshot.get("wording") or {}
        lines = [_fill(str(wording.get("digestLine") or DIGEST_LINE), {"count": len(expiring), "within": int(cfg["expiringWithinHours"]), "first": hours})]
        lines += [f"• {title}: {n}" for title, n in sorted(by_agent.items(), key=lambda kv: (-kv[1], kv[0]))]
        meta = [{"label": "Expiring approvals", "value": str(len(expiring))}]
        evidence = [_ev("Approvals expiring soon", len(expiring), "agent_actions"),
                    _ev("Responsible agents", ", ".join(f"{t} ({n})" for t, n in sorted(by_agent.items())), "agent_actions.agent_key")]
        severity = "high"
        href = "/agents/inbox"
        day = now.astimezone(IST).date().isoformat()
        return [ProposedAction(
            kind="notify", fingerprint=f"follow_through:{day}", risk="low", confidence=0.9,
            rationale=str(wording.get("why") or DIGEST_RATIONALE),
            evidence=[*evidence, _ev("Pending approvals (all)", snapshot.get("pendingTotal", 0), "agent_actions")],
            payload={"title": "Follow-through: " + ", ".join(m["value"] + " " + m["label"].lower() for m in meta), "body": "\n".join(lines),
                     "severity": severity, "category": "account", "href": href, "fixLabel": "Open", "meta": meta, "agentTitle": self.title},
        )]

    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-24T04:30:00+00:00"
        return [
            {"name": "nothing waiting → no digest", "input": {"observedAt": now}, "expected": {"maxActions": 0}},
            {"name": "expiring approval → digest", "input": {"observedAt": now, "expiring": [{"id": "a", "agentKey": "x", "kind": "notify",
                                                                                               "expiresAt": "2026-12-24T10:00:00+00:00"}]},
             "expected": {"fingerprints": ["follow_through:2026-12-24"], "kinds": ["notify"]}},
        ]
