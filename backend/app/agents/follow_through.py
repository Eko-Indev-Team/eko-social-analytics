"""Follow-through watchdog (added 2026-12-24): makes sure nothing the agents found is silently dropped.

Twice a day it looks for three things and sends ONE digest to the team when any of them needs attention:

1. **Approvals about to expire** — proposals in the inbox that expire within the next N hours (default 12).
2. **Unanswered comments** — Instagram / Facebook comments older than N hours (default 24) with no reply from the
   account and no open agent action, i.e. nobody is on them.
3. **Idle agents with data waiting** — a data source is connected but the agent that uses it is switched off (for
   example the ads are synced but the Ads watchdog is off), so that data is never acted on.

It only notifies (in-app, plus email to Owners/Admins when SMTP is set); it never decides an approval by itself.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.models import Agent as AgentRow, AgentAction, FacebookComment, FacebookPage, InstagramComment, InstagramConnection
from app.models.enums import IgConnectionStatus
from app.services.common import IST

from .base import Agent, AgentContext, ProposedAction
from .sources import check_sources

OPEN_STATUSES = ("proposed", "approved", "modified", "executing")
DEFAULT_SETTINGS: dict[str, Any] = {"expiringWithinHours": 12, "unansweredAfterHours": 24, "lookbackDays": 7}
# data source → agents that act on it (only the ones that need nothing else to be useful)
SOURCE_AGENTS: dict[str, tuple[str, ...]] = {
    "meta_ads": ("ads_watchdog",),
    "instagram": ("engagement_responder", "content_scheduler", "lead_catcher"),
    "facebook_page": ("engagement_responder", "content_scheduler"),
}
SOURCE_NAMES = {"meta_ads": "Meta ads", "instagram": "Instagram", "facebook_page": "the Facebook Page"}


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
    description = ("Twice a day checks that nothing is dropped: approvals about to expire, comments nobody has answered, and "
                   "agents switched off while their data is waiting. Sends one short digest to the team.")
    required_sources = ()
    optional_sources = ("instagram", "facebook_page", "meta_ads")
    tools = ("notify",)
    default_schedule = "daily 10:00"
    default_limits = {"max_actions_per_run": 1, "daily_action_cap": 3, "dedupe_hours": 20, "action_ttl_hours": 24}
    default_settings = DEFAULT_SETTINGS
    implemented = True
    trigger_label = "Daily 10:00"
    minutes_saved_per_action = 10.0

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = {**DEFAULT_SETTINGS, **(getattr(ctx.agent, "settings", None) or {})}
        within = timedelta(hours=float(cfg["expiringWithinHours"]))
        expiring = [{"id": a.id, "agentKey": a.agent_key, "kind": a.kind, "expiresAt": a.expires_at.isoformat()}
                    for a in db.scalars(select(AgentAction).where(AgentAction.status == "proposed", AgentAction.expires_at.is_not(None),
                                                                  AgentAction.expires_at > now, AgentAction.expires_at <= now + within))]
        pending = db.scalar(select(func.count()).select_from(AgentAction).where(AgentAction.status == "proposed")) or 0

        since, older = now - timedelta(days=float(cfg["lookbackDays"])), now - timedelta(hours=float(cfg["unansweredAfterHours"]))
        covered = {tid for (tid,) in db.execute(select(AgentAction.target_id).where(AgentAction.status.in_((*OPEN_STATUSES, "done")),
                                                                                     AgentAction.target_id.is_not(None)))}
        unanswered: list[dict[str, Any]] = []
        conns = {c.id: c for c in db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected))}
        if conns:
            from .tools_engagement import ig_already_replied

            for r in db.scalars(select(InstagramComment).where(
                    InstagramComment.connection_id.in_(list(conns)), InstagramComment.parent_ig_comment_id.is_(None), InstagramComment.hidden.isnot(True),
                    func.coalesce(InstagramComment.commented_at, InstagramComment.first_seen_at).between(since, older)).limit(300)):
                conn = conns[r.connection_id]
                if (r.username or "").lower() == (conn.username or "").lower() or r.id in covered or ig_already_replied(db, r, conn):
                    continue
                unanswered.append({"platform": "instagram", "id": r.id})
        page_ids = list(db.scalars(select(FacebookPage.id).where(FacebookPage.status.in_(("connected", "action_required")))))
        if page_ids:
            for (cid,) in db.execute(select(FacebookComment.id).where(
                    FacebookComment.page_id.in_(page_ids), FacebookComment.from_page.is_(False), FacebookComment.parent_id.is_(None),
                    FacebookComment.replied_by_page.is_(False), FacebookComment.is_hidden.is_(False),
                    func.coalesce(FacebookComment.created_time, FacebookComment.created_at).between(since, older)).limit(300)):
                if cid not in covered:
                    unanswered.append({"platform": "facebook", "id": cid})

        sources = ctx.sources or check_sources(db, ctx.settings, tuple(SOURCE_AGENTS))
        agents = {a.key: {"enabled": bool(a.enabled), "paused": bool(a.paused_reason)} for a in db.scalars(select(AgentRow))}
        return {"observedAt": now.isoformat(), "settings": cfg, "expiring": expiring, "pendingTotal": int(pending), "unanswered": unanswered,
                "sources": {k: {"ok": bool(v.get("ok"))} for k, v in sources.items() if k in SOURCE_AGENTS}, "agents": agents}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        cfg = {**DEFAULT_SETTINGS, **(snapshot.get("settings") or {})}
        expiring = snapshot.get("expiring") or []
        unanswered = snapshot.get("unanswered") or []
        agents = snapshot.get("agents") or {}
        idle: list[tuple[str, str]] = []
        for source, keys in SOURCE_AGENTS.items():
            if not (snapshot.get("sources") or {}).get(source, {}).get("ok"):
                continue
            for key in keys:
                state = agents.get(key)
                if state is not None and not state.get("enabled"):
                    idle.append((source, key))
        if not expiring and not unanswered and not idle:
            return []

        from .registry import AGENTS

        lines, meta, evidence = [], [], []
        if expiring:
            soonest = min(_dt(a["expiresAt"]) for a in expiring)
            hours = max(1, round((soonest - now).total_seconds() / 3600))
            lines.append(f"• {len(expiring)} approval(s) in the inbox expire within {int(cfg['expiringWithinHours'])} h (the first in about {hours} h).")
            meta.append({"label": "Expiring approvals", "value": str(len(expiring))})
            evidence.append(_ev("Approvals expiring soon", len(expiring), "agent_actions"))
        if unanswered:
            ig = sum(u["platform"] == "instagram" for u in unanswered)
            lines.append(f"• {len(unanswered)} comment(s) older than {int(cfg['unansweredAfterHours'])} h have no reply and no agent on them "
                         f"({ig} on Instagram, {len(unanswered) - ig} on Facebook).")
            meta.append({"label": "Unanswered comments", "value": str(len(unanswered))})
            evidence.append(_ev("Unanswered comments", len(unanswered), "instagram_comments + facebook_comments"))
        if idle:
            names = sorted({AGENTS[k].title if k in AGENTS else k for _s, k in idle})
            srcs = sorted({SOURCE_NAMES[s] for s, _k in idle})
            lines.append(f"• Data from {', '.join(srcs)} is connected but {', '.join(names)} {'is' if len(names) == 1 else 'are'} switched off.")
            meta.append({"label": "Idle agents", "value": str(len(names))})
            evidence.append(_ev("Agents off with data waiting", ", ".join(names), "agents + sources"))
        severity = "high" if expiring or len(unanswered) >= 5 else "standard"
        href = "/agents/inbox" if expiring else ("/agents" if idle and not unanswered else "/comments")
        day = now.astimezone(IST).date().isoformat()
        return [ProposedAction(
            kind="notify", fingerprint=f"follow_through:{day}", risk="low", confidence=0.9,
            rationale="Things the team or the agents found are waiting with nobody on them; one digest instead of many alerts.",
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
            {"name": "ads synced but watchdog off → digest", "input": {"observedAt": now, "sources": {"meta_ads": {"ok": True}},
                                                                      "agents": {"ads_watchdog": {"enabled": False}}},
             "expected": {"fingerprints": ["follow_through:2026-12-24"]}},
        ]
