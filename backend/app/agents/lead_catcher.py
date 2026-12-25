"""Comment lead catcher (added 2026-12-24).

People write "I want to open a CSP", "apply kaise karein?", "mujhe chahiye" under Eko's posts and ads. Which comments
are this agent's is decided by ``engagement_responder.comment_owner`` (keyword intent "application" on Instagram or
Facebook; docs/AGENTS_PLAN.md §2b ①): the Engagement responder leaves those alone and answers the rest in public; this
agent follows them up in private, where people actually share a PIN code:

* Instagram: proposes a **private reply** (one DM addressed by the comment id, allowed by Meta within 7 days of the
  comment, once per comment) in the commenter's language, with the apply link. ALWAYS needs approval.
* Facebook: NADIA cannot DM from a Page comment, so it proposes a team task with the draft message and the comment.

It never touches any other comment (questions, spam, complaints: the Engagement responder's) and never proposes the
same comment twice. Woken by new comments (webhook events) and every 30 minutes.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.models import AgentAction, FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection
from app.models.enums import IgConnectionStatus
from app.services.common import IST

from . import tools_content, tools_growth  # noqa: F401  (registers the tools)
from .base import Agent, AgentContext, ProposedAction
from .compliance_rules import detect_language
from .knowledge import for_agent
from .engagement_responder import APPLICANT_INTENTS, classify_keywords, comment_owner

LEAD_INTENTS = APPLICANT_INTENTS  # kept for older imports; the routing lives in comment_owner
OPEN_OR_DONE = ("proposed", "approved", "modified", "executing", "done")
PIN_RX = re.compile(r"(?<!\d)([1-8]\d{5})(?!\d)")

DEFAULT_SETTINGS: dict[str, Any] = {
    "lookbackDays": 7,
    "applyUrl": "https://kiosk.eko.in",
    "templates": {
        "en": "Hi {name}, thanks for your interest in opening an Eko SBI Customer Service Point! You can apply here: {applyUrl}. "
              "Reply with your PIN code and we will tell you if a CSP is open in your area.",
        "hi": "नमस्ते {name}, Eko SBI ग्राहक सेवा केंद्र (CSP) में रुचि के लिए धन्यवाद! आवेदन यहाँ करें: {applyUrl}। "
              "अपना PIN कोड भेजिए, हम बताएँगे कि आपके इलाके में CSP खुल सकता है या नहीं।",
        "hinglish": "Namaste {name}, Eko SBI CSP mein interest ke liye dhanyavaad! Apply yahan karein: {applyUrl}. "
                    "Apna PIN code bhejiye, hum batayenge ki aapke area mein CSP khul sakta hai ya nahi.",
    },
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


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


def settings_of(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    templates = {**DEFAULT_SETTINGS["templates"], **{k: v for k, v in (raw.get("templates") or {}).items()
                                                    if k in DEFAULT_SETTINGS["templates"] and isinstance(v, str) and v.strip()}}
    return {**DEFAULT_SETTINGS, **{k: v for k, v in raw.items() if k != "templates"}, "templates": templates}


def draft_message(cfg: dict[str, Any], language: str, name: str | None) -> str:
    template = cfg["templates"].get(language) or cfg["templates"]["en"]
    first = (name or "").strip().lstrip("@").split(" ")[0] or "there"
    return template.replace("{name}", first).replace("{applyUrl}", str(cfg.get("applyUrl") or DEFAULT_SETTINGS["applyUrl"]))


class LeadCatcher(Agent):
    key = "lead_catcher"
    title = "Comment lead catcher"
    description = ("Finds comments from people who want to open a CSP (\"I want to apply\", \"how do I join\") and "
                   "follows up in private: an Instagram private reply with the apply link in their language, or a team task for "
                   "Facebook. Every message waits for your approval.")
    required_sources = ()
    optional_sources = ("instagram", "instagram_dm", "facebook_page")
    tools = ("send_private_reply", "create_task")
    default_schedule = "every 30m"
    default_limits = {"max_actions_per_run": 20, "daily_action_cap": 60, "dedupe_hours": 24 * 30, "action_ttl_hours": 48,
                      "quiet_hours": {"start": "21:30", "end": "08:30"}}
    default_settings = {k: v for k, v in DEFAULT_SETTINGS.items() if k != "templates"}
    knowledge_settings_keys = ("templates",)
    implemented = True
    trigger_label = "New comment + every 30 min"
    minutes_saved_per_action = 4.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"kind": "template", "key": "template.private_reply", "body": settings_of(saved_settings)["templates"]}]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = settings_of(ctx.agent.settings if ctx.agent is not None else None)
        cfg["templates"] = settings_of({"templates": for_agent(ctx, self).body("template.private_reply", {})})["templates"]
        since = now - timedelta(days=max(1, min(7, int(cfg.get("lookbackDays") or 7))))
        notes: list[str] = []
        comments: list[dict[str, Any]] = []

        conns = {c.id: c for c in db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected))}
        if not conns:
            notes.append("No Instagram account connected: Instagram comments skipped.")
        for r in db.scalars(select(InstagramComment).where(
                InstagramComment.connection_id.in_(list(conns)), InstagramComment.parent_ig_comment_id.is_(None), InstagramComment.hidden.isnot(True),
                func.coalesce(InstagramComment.commented_at, InstagramComment.first_seen_at) >= since)
                .order_by(func.coalesce(InstagramComment.commented_at, InstagramComment.first_seen_at).desc()).limit(200)) if conns else []:
            conn = conns[r.connection_id]
            if (r.username or "").lower() == (conn.username or "").lower():
                continue
            can = tools_growth.can_private_reply(conn) and bool(ctx.settings.instagram_enabled)
            comments.append({"platform": "instagram", "id": r.id, "text": r.text or "", "author": r.username, "account": f"@{conn.username}",
                             "createdAt": _iso(r.commented_at or r.first_seen_at), "canDm": can,
                             "dmBlockedReason": None if can else f"@{conn.username} has no messaging permission (instagram_business_manage_messages)"})
        if conns and not any(tools_growth.can_private_reply(c) for c in conns.values()):
            notes.append("No Instagram account has the messaging permission: Instagram leads become team tasks instead of private replies.")

        pages = {p.id: p for p in db.scalars(select(FacebookPage).where(FacebookPage.status.in_(("connected", "action_required"))))}
        if not pages:
            notes.append("No Facebook Page connected: Facebook comments skipped.")
        for c, permalink in db.execute(select(FacebookComment, FacebookPost.permalink).join(FacebookPost, FacebookPost.id == FacebookComment.post_id).where(
                FacebookComment.page_id.in_(list(pages)), FacebookComment.from_page.is_(False), FacebookComment.parent_id.is_(None),
                FacebookComment.is_hidden.is_(False), func.coalesce(FacebookComment.created_time, FacebookComment.created_at) >= since)
                .order_by(func.coalesce(FacebookComment.created_time, FacebookComment.created_at).desc()).limit(200)) if pages else []:
            comments.append({"platform": "facebook", "id": c.id, "text": c.message or "", "author": c.author_name, "account": pages[c.page_id].name,
                             "createdAt": _iso(c.created_time or c.created_at), "permalink": permalink, "canDm": False,
                             "dmBlockedReason": "Facebook Page comments cannot be answered by DM from NADIA"})

        handled = sorted({tid for (tid,) in db.execute(select(AgentAction.target_id).where(
            AgentAction.agent_key == self.key, AgentAction.status.in_(OPEN_OR_DONE), AgentAction.target_id.is_not(None)))})
        return {"observedAt": now.isoformat(), "settings": cfg, "comments": comments, "handled": handled, "notes": notes}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        cfg = settings_of(snapshot.get("settings"))
        handled = set(snapshot.get("handled") or [])
        out: list[ProposedAction] = []
        for c in snapshot.get("comments") or []:
            if c.get("id") in handled:
                continue
            if comment_owner(c.get("platform"), c.get("text")) != self.key:
                continue
            intent, confidence, matched = classify_keywords(c.get("text"))
            language = detect_language(c.get("text"))
            pin = PIN_RX.search(c.get("text") or "")
            at = _dt(c.get("createdAt"))
            age_h = round((now - at).total_seconds() / 3600, 1) if at else None
            original = {"platform": c["platform"], "author": c.get("author"), "text": c.get("text"), "createdAt": c.get("createdAt"),
                        "account": c.get("account"), "permalink": c.get("permalink")}
            message = draft_message(cfg, language, c.get("author"))
            evidence = [_ev("Intent", intent, "keywords"), _ev("Matched words", ", ".join(matched[:5]), "keywords"),
                        _ev("Language", language, "comment"), _ev("Comment age (hours)", age_h, "comment")]
            if pin:
                evidence.append(_ev("PIN code in comment", pin.group(1), "comment"))
            src = "instagram_comments" if c["platform"] == "instagram" else "facebook_comments"
            dm_ok = c["platform"] == "instagram" and c.get("canDm") and (age_h is None or age_h < 24 * 7 - 2)
            if dm_ok:
                expires = (at + timedelta(days=7) - now) if at else timedelta(hours=48)
                out.append(ProposedAction(
                    kind="send_private_reply", target_type="instagram_comment", target_id=c["id"], fingerprint=f"privreply:instagram:{c['id']}",
                    risk="medium", confidence=confidence, expires_in=min(timedelta(hours=48), max(timedelta(hours=1), expires)),
                    rationale=(f"The comment reads as a {intent} question ({', '.join(matched[:3])}). A private reply in {language} with the apply "
                               f"link reaches them in their inbox; Instagram allows it once, within 7 days of the comment."),
                    evidence=[*evidence, _ev("Account", c.get("account"), src)],
                    payload={"commentId": c["id"], "platform": "instagram", "message": message, "intent": intent, "language": language,
                             "pinCode": pin.group(1) if pin else None, "originalComment": original},
                ))
            else:
                reason = c.get("dmBlockedReason") or "the comment is older than Instagram's 7-day private-reply window"
                out.append(ProposedAction(
                    kind="create_task", target_type=f"{c['platform']}_comment", target_id=c["id"], fingerprint=f"leadtask:{c['platform']}:{c['id']}",
                    risk="low", confidence=confidence,
                    rationale=f"A likely applicant ({intent}). A private reply is not possible here ({reason}), so a person should follow up.",
                    evidence=[*evidence, _ev("Account", c.get("account"), src)],
                    payload={"title": f"Possible CSP applicant on {c['platform'].title()}" + (f" (PIN {pin.group(1)})" if pin else ""),
                             "body": f"Someone asked a {intent} question under a post. Reply or message them with the apply link.",
                             "href": "/facebook" if c["platform"] == "facebook" else "/accounts", "category": "leads",
                             "draftReply": message, "originalComment": original, "agentTitle": self.title,
                             "meta": [{"label": "Intent", "value": intent}, {"label": "Language", "value": language}]},
                ))
        return out

    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-24T06:00:00+00:00"
        ig = {"platform": "instagram", "id": "igcm_eval", "author": "eval_user", "account": "@eko", "createdAt": "2026-12-23T06:00:00+00:00",
              "canDm": True, "text": "I want to apply for CSP, how to join? pincode 834001"}
        return [
            {"name": "applicant on Instagram gets a private reply", "input": {"observedAt": now, "comments": [ig]},
             "expected": {"fingerprints": ["privreply:instagram:igcm_eval"], "kinds": ["send_private_reply"]}},
            {"name": "no messaging permission → team task", "input": {"observedAt": now, "comments": [{**ig, "canDm": False}]},
             "expected": {"fingerprints": ["leadtask:instagram:igcm_eval"]}},
            {"name": "spam and praise are ignored", "input": {"observedAt": now, "comments": [
                {**ig, "id": "a", "text": "follow me for followers"}, {**ig, "id": "b", "text": "nice"}]}, "expected": {"maxActions": 0}},
            {"name": "questions are the engagement responder's", "input": {"observedAt": now, "comments": [
                {**ig, "id": "q", "text": "Is this available in my village? commission kitna milega"}]}, "expected": {"maxActions": 0}},
            {"name": "handled comments are skipped", "input": {"observedAt": now, "comments": [ig], "handled": ["igcm_eval"]},
             "expected": {"maxActions": 0}},
        ]
