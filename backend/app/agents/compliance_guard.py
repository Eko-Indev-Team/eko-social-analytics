"""``compliance_guard`` (agent #6 in docs/AGENTS_PLAN.md). Two parts:

* **Inline** (always on, whether or not this agent is enabled): the runner runs ``compliance_rules.compliance_gate``
  before executing any action whose tool declares ``content_fields`` — a ``block`` finding fails the action with the
  findings, warnings are attached to its evidence. ``POST /agents/compliance/check`` exposes the same check to the New
  campaign flow and the post composers.
* **Nightly sweep** (this agent, ``daily 02:00`` IST): scans Ad Studio drafts, scheduled Instagram and Facebook posts and
  other agents' pending actions, and proposes ``flag_content`` (an in-app notification with the findings) per item with
  a finding, plus ``block_action`` for a pending agent action with a blocking finding.

The rules are deterministic (``compliance_rules.py``) and editable in this agent's settings (``rules``). AI (exception
only, ``ai`` setting) is asked for a second opinion on *uncertain* sweep items — text with warnings but no block, i.e.
neither a clean pass nor a clear block. Its opinion is shown as a warning on the flag; it never removes a finding and
can never un-block a rule's block (items with a block are never sent to AI).
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select

from app.models import AdsStudioDraft, AgentAction, FacebookPage, FacebookPost, InstagramConnection, InstagramPublication

from .base import Agent, AgentContext, ProposedAction
from .compliance_rules import check_content, effective_rules, payload_text
from .knowledge import for_agent
from .tools import Tool, ToolError, get_tool, has_tool, notify_run, notify_undo, register

SWEEP_LIMIT = 200
LANGUAGE_AUDIENCE = {"hindi": "hi", "english": "en", "hinglish": "hinglish"}


def _strings(value: Any, out: list[str] | None = None) -> list[str]:
    out = [] if out is None else out
    if isinstance(value, str):
        if value.strip():
            out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            _strings(v, out)
    elif isinstance(value, list):
        for v in value:
            _strings(v, out)
    return out


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# ------------------------------------------------------------------------------------------------ tools
def _flag_payload(payload: dict[str, Any]) -> dict[str, Any]:
    findings = [f for f in payload.get("findings") or [] if isinstance(f, dict)]
    blocked = any(f.get("severity") == "block" for f in findings)
    return {**payload, "severity": "high" if blocked else "standard", "category": "content",
            "meta": [{"label": f.get("label", ""), "value": f.get("match", "")} for f in findings[:6]]}


def flag_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    if not payload.get("title") or not payload.get("body"):
        raise ToolError("A flag needs a title and a message.")
    return {"inApp": True, "title": payload["title"], "findings": len(payload.get("findings") or [])}


def flag_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    return notify_run(ctx, _flag_payload(payload))


def _pending_action(ctx: AgentContext, payload: dict[str, Any]) -> AgentAction:
    action = ctx.db.get(AgentAction, str(payload.get("actionId") or ""))
    if action is None:
        raise ToolError("The agent action no longer exists.")
    return action


def block_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    action = _pending_action(ctx, payload)
    return {"actionId": action.id, "status": action.status, "wouldBlock": action.status == "proposed"}


def block_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    action = _pending_action(ctx, payload)
    if action.status != "proposed":
        raise ToolError(f"The action is already {action.status}; nothing to block.")
    action.status, action.decided_at = "rejected", ctx.now
    action.result = {"reason": "Blocked by the compliance guard", "compliance": payload.get("findings") or []}
    ctx.db.flush()
    return {"actionId": action.id, "blocked": True, "undo": {"actionId": action.id}}


def block_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    action = _pending_action(ctx, undo or payload)
    if action.status == "rejected" and (action.result or {}).get("reason") == "Blocked by the compliance guard":
        action.status, action.decided_at, action.result = "proposed", None, None
        ctx.db.flush()
        return {"restored": True}
    return {"restored": False, "note": f"The action is {action.status} now; left as it is."}


register(Tool(
    name="flag_content", risk="low", permission="write", requires_approval=False,
    description="Flags content that breaks a compliance rule: an in-app notification (and email to Owners/Admins when SMTP is set) with the findings.",
    run=flag_run, dry_run=flag_dry_run, undo=notify_undo, editable_fields=("title", "body"),
))
register(Tool(
    name="block_action", risk="low", permission="write", requires_approval=False,
    description="Rejects another agent's pending action that breaks a blocking compliance rule. Undo puts it back in the inbox.",
    run=block_run, dry_run=block_dry_run, undo=block_undo,
))


# ------------------------------------------------------------------------------------------------ agent
class ComplianceGuard(Agent):
    key = "compliance_guard"
    title = "Compliance guard"
    description = ("Before anything is published: banned claims, SBI/ESAF brand rules, Meta policy words, PII in public replies, all caps "
                   "and language mismatches. Blocks or warns inline on every agent action; a nightly sweep flags drafts and scheduled posts.")
    required_sources = ()
    tools = ("flag_content", "block_action")
    default_schedule = "daily 02:00"
    default_limits = {"max_actions_per_run": 50, "dedupe_hours": 24 * 7, "action_ttl_hours": 72}
    default_settings = {"ai": True}
    knowledge_settings_keys = ("rules",)
    implemented = True
    ai_capable = True
    trigger_label = "Inline + nightly sweep"
    minutes_saved_per_action = 4.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """One ``rule.<id>`` entry per rule: the built-in rules with the workspace's saved edits, then its custom rules."""
        saved = saved_settings.get("rules")
        return [{"kind": "rule", "key": f"rule.{r['id']}", "body": r} for r in effective_rules(saved if isinstance(saved, list) else None)]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db = ctx.db
        items: list[dict[str, Any]] = []
        for d in db.scalars(select(AdsStudioDraft).where(AdsStudioDraft.status.in_(("draft", "built"))).order_by(AdsStudioDraft.created_at.desc()).limit(SWEEP_LIMIT)):
            text = "\n".join(_strings(d.copy or {}))
            language = str((d.brief or {}).get("language") or "").lower()
            items.append({"type": "ad_draft", "id": d.id, "label": f"Ad Studio draft {d.id}", "channel": "ad", "text": text,
                          "audienceLanguage": LANGUAGE_AUDIENCE.get(language), "href": "/ads/studio"})
        handles = {c.id: c.username for c in db.scalars(select(InstagramConnection))}
        for p in db.scalars(select(InstagramPublication).where(InstagramPublication.status.in_(("scheduled", "queued"))).limit(SWEEP_LIMIT)):
            items.append({"type": "instagram_post", "id": p.id, "label": f"Scheduled Instagram post (@{handles.get(p.connection_id, '?')})", "channel": "post",
                          "text": p.caption or "", "audienceLanguage": None, "href": "/publish"})
        pages = {p.id: p.name for p in db.scalars(select(FacebookPage))}
        for p in db.scalars(select(FacebookPost).where(FacebookPost.status == "scheduled").limit(SWEEP_LIMIT)):
            items.append({"type": "facebook_post", "id": p.id, "label": f"Scheduled Facebook post ({pages.get(p.page_id, 'Page')})", "channel": "post",
                          "text": p.message or "", "audienceLanguage": None, "href": "/facebook"})
        for a in db.scalars(select(AgentAction).where(AgentAction.status == "proposed", AgentAction.agent_key != self.key).limit(SWEEP_LIMIT)):
            if not has_tool(a.kind):
                continue
            tool = get_tool(a.kind)
            if not tool.content_fields:
                continue
            payload = a.final_payload if a.final_payload is not None else a.payload
            items.append({"type": "agent_action", "id": a.id, "label": f"Pending {a.kind} from {a.agent_key}", "channel": tool.content_channel,
                          "text": payload_text(tool, payload), "audienceLanguage": (payload or {}).get("audienceLanguage"), "href": "/agents/inbox"})
        rules = [e["body"] for e in for_agent(ctx, self).entries(kind="rule")]
        notes = [] if items else ["Nothing to check: no Ad Studio drafts, scheduled posts or pending agent messages."]
        return {"observedAt": ctx.now.isoformat(), "items": [i for i in items if i["text"].strip()], "rules": rules if isinstance(rules, list) else [],
                "notes": notes}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        rules = effective_rules(snapshot.get("rules"))
        out: list[ProposedAction] = []
        for item in snapshot.get("items") or []:
            findings = check_content(item["text"], {"channel": item.get("channel"), "audienceLanguage": item.get("audienceLanguage")}, rules)
            if not findings:
                continue
            blocks = [f for f in findings if f["severity"] == "block"]
            digest = _digest(item["text"])
            evidence = [{"label": f"{'BLOCK' if f['severity'] == 'block' else 'Warning'}: {f['label']}", "value": f"{f['message']} (found: {f['match']})",
                         "source": f"compliance_rules · {f['ruleId']}"} for f in findings]
            evidence.insert(0, {"label": "Content", "value": item["text"][:400], "source": item["type"]})
            summary = "; ".join(f"{f['label']} ({f['match']})" for f in findings[:4])
            out.append(ProposedAction(
                kind="flag_content", fingerprint=f"flag:{item['type']}:{item['id']}:{digest}", risk="low", confidence=0.9 if blocks else 0.7,
                target_type=item["type"], target_id=item["id"], evidence=evidence,
                rationale=f"{item['label']} breaks {len(blocks)} blocking and {len(findings) - len(blocks)} warning rule(s): {summary}.",
                payload={"title": f"Compliance: {item['label']} needs a fix" if blocks else f"Compliance warning: {item['label']}",
                         "body": f"{item['label']} — {summary}. Edit the text before it is published.", "href": item.get("href"),
                         "fixLabel": "Open", "findings": findings, "agentTitle": self.title}))
            if not blocks:  # uncertain: warnings only — AI may give a second opinion (never for a block)
                out[-1].ai_request = {"reason": "uncertain: warnings only", "text": item["text"][:1500], "channel": item.get("channel"),
                                      "warnings": [f["label"] for f in findings]}
            if blocks and item["type"] == "agent_action":
                out.append(ProposedAction(
                    kind="block_action", fingerprint=f"block:{item['id']}:{digest}", risk="low", confidence=0.9, target_type="agent_action",
                    target_id=item["id"], evidence=evidence,
                    rationale=f"The pending action breaks a blocking rule ({blocks[0]['label']}); it would fail at execution anyway.",
                    payload={"title": f"Block {item['label']}", "actionId": item["id"], "findings": findings}))
        return out

    def ai_assist(self, ai: Any, p: ProposedAction, snapshot: dict[str, Any]) -> None:
        from app.ai.prompts import AGENT_SYSTEMS
        from app.ai.schemas import ComplianceOpinion

        req = p.ai_request or {}
        out, model = ai.ask(system=AGENT_SYSTEMS["compliance"], schema=ComplianceOpinion,
                            payload={"text": req["text"], "channel": req.get("channel"), "ruleWarnings": req.get("warnings")})
        if out is None:
            return
        p.ai_model = model
        p.evidence = [*(p.evidence or []), {
            "label": f"Warning: AI second opinion ({model})", "value": f"{out.verdict} ({out.confidence:.0%}): {out.reason}",
            "source": "agent ai", "severity": "warn"}]
        p.payload = {**p.payload, "aiOpinion": {"verdict": out.verdict, "reason": out.reason, "confidence": out.confidence, "model": model}}

    def golden_cases(self) -> list[dict[str, Any]]:
        def item(text: str, **extra: Any) -> dict[str, Any]:
            return {"type": "facebook_post", "id": "fbpo_eval", "label": "Scheduled Facebook post", "channel": "post", "text": text, **extra}

        clean = "Become an SBI CSP with Eko and earn a commission on each transaction."
        bad = "Guaranteed income! Government job with no risk"
        return [
            {"name": "clean content is not flagged", "input": {"items": [item(clean)], "rules": []}, "expected": {"maxActions": 0}},
            {"name": "banned claims are flagged", "input": {"items": [item(bad)], "rules": []},
             "expected": {"fingerprints": [f"flag:facebook_post:fbpo_eval:{_digest(bad)}"], "kinds": ["flag_content"]}},
            {"name": "a disabled rule is not applied", "input": {"items": [item("ESAF Bank account")], "rules": [{"id": "brand_esaf_name", "enabled": False}]},
             "expected": {"maxActions": 0}},
        ]
