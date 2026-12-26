"""``dm_responder`` — DM Responder (docs/AGENTS_PLAN.md §2b, phase 3). No AI: answers come from its own knowledge base.

It answers Instagram and Messenger direct messages in the sender's language (English, Hinglish or Hindi, detected
from the message). Until phase 3 NADIA stored no DMs at all; now the webhook intake keeps the minimum needed — one
``direct_messages`` row per message (platform, account, the other person's scoped id, text cut to 2,000 characters,
time), ONLY for workspaces with this agent switched on, deleted after 30 days.

For each conversation whose last message is from the person and still inside Meta's 24-hour window, it proposes one
``send_dm_reply``: the FAQ answer whose keywords match (``faq.*``), else the fallback (``template.dm_fallback``: the
team will reply). Every send needs approval, at every autonomy level, and expires when the window closes.

Ownership: a conversation (``dm_thread`` target, ``"<platform>:<thread id>"``) that Lead follow-up already works (its
DM to the lead names the thread as ``threadKey``) or that Lead catcher opened with a private reply is theirs, so this
agent leaves it alone (the runner's claimed-target check). Engagement responder never handled DMs.

Without ``instagram_manage_messages`` (or ``instagram_business_manage_messages``) on the Instagram account, or
``pages_messaging`` on the Page, it proposes nothing for that account and publishes ``waitingForPermission``; the
Agents page shows "waiting for Meta permission" and the Ops watchdog flags it weekly.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.models import DirectMessage, FacebookPage, InstagramConnection
from app.models.enums import IgConnectionStatus

from . import tools_dm  # noqa: F401  (registers send_dm_reply)
from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent
from .sources import IG_DM_SCOPES
from .tools_dm import FB_DM_SCOPE, WINDOW_HOURS

APPLY_LINK = "https://kiosk.eko.in/signup?utm_source=instagram&utm_medium=dm&utm_campaign=dm_responder"
DEFAULT_FAQ: dict[str, dict[str, Any]] = {
    "application": {
        "keywords": ["apply", "join", "form", "csp", "start", "kaise", "kaise karein", "judna", "शुरू", "आवेदन"],
        "en": "Thank you for writing to Eko! To become an SBI CSP (Customer Service Point), please fill the form here: {link} Our team will get in touch with you.",
        "hinglish": "Eko ko message karne ke liye shukriya! SBI CSP (Customer Service Point) shuru karne ke liye yeh form bharein: {link} Hamari team aapse sampark karegi.",
        "hi": "Eko को संदेश भेजने के लिए धन्यवाद! SBI CSP (ग्राहक सेवा केंद्र) शुरू करने के लिए यह फॉर्म भरें: {link} हमारी टीम आपसे संपर्क करेगी।",
    },
    "eligibility": {
        "keywords": ["eligible", "eligibility", "qualification", "documents", "kaun", "yogyata", "योग्यता", "दस्तावेज"],
        "en": "Eligibility depends on your PIN code, your education and the setup investment. Please fill the form here and our team will check it for you: {link}",
        "hinglish": "Eligibility aapke PIN code, padhai aur setup investment par depend karti hai. Yeh form bharein, hamari team check karke batayegi: {link}",
        "hi": "योग्यता आपके पिन कोड, पढ़ाई और सेटअप निवेश पर निर्भर करती है। यह फॉर्म भरें, हमारी टीम जाँच करके बताएगी: {link}",
    },
    "product": {
        "keywords": ["earn", "income", "commission", "kamai", "salary", "kitna", "कमाई", "कमीशन"],
        "en": "As an SBI CSP with Eko you earn a commission on each transaction you do for customers (deposits, withdrawals, transfers and more). Earnings depend on your work. Details: {link}",
        "hinglish": "Eko ke saath SBI CSP ban kar aapko har transaction par commission milta hai (jama, nikasi, transfer aur bahut kuch). Kamai aapke kaam par depend karti hai. Details: {link}",
        "hi": "Eko के साथ SBI CSP बनकर आपको हर लेन-देन पर कमीशन मिलता है (जमा, निकासी, ट्रांसफर आदि)। कमाई आपके काम पर निर्भर करती है। जानकारी: {link}",
    },
    "location": {
        "keywords": ["pin code", "pincode", "area", "village", "district", "city", "gaon", "जगह", "गाँव", "जिला"],
        "en": "Availability depends on your PIN code. Please fill the form with your PIN code and we will tell you if your area is open: {link}",
        "hinglish": "Yeh aapke PIN code par depend karta hai. Form mein apna PIN code bharein, hum batayenge ki aapke area mein jagah hai ya nahi: {link}",
        "hi": "यह आपके पिन कोड पर निर्भर करता है। फॉर्म में अपना पिन कोड भरें, हम बताएंगे कि आपके क्षेत्र में जगह है या नहीं: {link}",
    },
}
DEFAULT_FALLBACK: dict[str, str] = {
    "en": "Thank you for your message! Our team will reply to you here soon. To apply as an SBI CSP with Eko, you can also fill the form: {link}",
    "hinglish": "Aapke message ke liye shukriya! Hamari team jaldi yahin jawab degi. Eko ke saath SBI CSP ke liye aap yeh form bhi bhar sakte hain: {link}",
    "hi": "आपके संदेश के लिए धन्यवाद! हमारी टीम जल्द ही यहीं जवाब देगी। Eko के साथ SBI CSP के लिए आप यह फॉर्म भी भर सकते हैं: {link}",
}
DEFAULT_WINDOW: dict[str, Any] = {"hours": WINDOW_HOURS, "link": APPLY_LINK}
MAX_THREADS = 50


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


def match_faq(text: str | None, faq: dict[str, dict[str, Any]]) -> tuple[str | None, list[str]]:
    """The FAQ key whose keywords match the message best (most matches, then library order), else (None, [])."""
    low = re.sub(r"\s+", " ", (text or "").lower())
    best, hits = None, []
    for key, entry in faq.items():
        found = [k for k in entry.get("keywords") or [] if isinstance(k, str) and k.strip() and k.lower() in low]
        if len(found) > len(hits):
            best, hits = key, found
    return best, hits


class DmResponder(Agent):
    key = "dm_responder"
    title = "DM Responder"
    description = ("Answers Instagram and Messenger direct messages in the sender's language from its own FAQ, inside Meta's "
                   "24-hour window. Every reply needs approval. Leaves Lead follow-up's and Lead catcher's conversations "
                   "alone. Waits for the Meta messaging permission when it is missing.")
    required_sources = ()
    optional_sources = ("instagram", "facebook_page")
    tools = ("send_dm_reply",)
    default_schedule = "every 30m"
    default_limits = {"max_actions_per_run": 20, "daily_action_cap": 100, "dedupe_hours": 24, "action_ttl_hours": 24}
    default_settings: dict[str, Any] = {}
    implemented = True
    trigger_label = "Every 30 min + on a new DM"
    minutes_saved_per_action = 3.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        out = [{"kind": "faq", "key": f"faq.{k}", "body": dict(v)} for k, v in DEFAULT_FAQ.items()]
        out.append({"kind": "template", "key": "template.dm_fallback", "body": dict(DEFAULT_FALLBACK)})
        out.append({"kind": "rule", "key": "rule.dm_window", "body": dict(DEFAULT_WINDOW),
                    "note": "Meta allows a reply within this many hours of the person's last message; {link} in answers."})
        return out

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        kb = for_agent(ctx, self)
        window = {**DEFAULT_WINDOW, **(kb.body("rule.dm_window", {}) or {})}
        hours = min(float(window.get("hours") or WINDOW_HOURS), float(WINDOW_HOURS))
        faq = kb.bodies("faq.") or DEFAULT_FAQ
        fallback = kb.body("template.dm_fallback", {}) or DEFAULT_FALLBACK

        accounts: dict[tuple[str, str], str | None] = {}  # (platform, account id) → missing permission or None
        for c in db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected)):
            accounts[("instagram", c.ig_user_id)] = None if set(c.granted_scopes or []) & set(IG_DM_SCOPES) else "instagram_manage_messages"
        for p in db.scalars(select(FacebookPage).where(FacebookPage.status == "connected")):
            accounts[("facebook", p.page_id)] = None if FB_DM_SCOPE in set(p.granted_scopes or []) else FB_DM_SCOPE
        waiting = sorted({m for m in accounts.values() if m})
        notes = [] if accounts else ["No Instagram account or Facebook Page connected: no DMs to answer."]
        if waiting:
            notes.append("Waiting for Meta permission " + " / ".join(waiting) + ": no replies are proposed for those accounts.")

        rows = list(db.scalars(select(DirectMessage).where(DirectMessage.sent_at >= now - timedelta(hours=hours))
                               .order_by(DirectMessage.sent_at)))
        threads: dict[tuple[str, str, str], list[DirectMessage]] = {}
        for r in rows:
            threads.setdefault((r.platform, r.account_id, r.thread_id), []).append(r)
        open_threads: list[dict[str, Any]] = []
        blocked = 0
        for (platform, account_id, thread_id), msgs in threads.items():
            pending: list[DirectMessage] = []
            for m in msgs:
                pending = [] if m.direction == "out" else [*pending, m]
            if not pending:
                continue
            if accounts.get((platform, account_id), "not_connected") is not None:
                blocked += 1
                continue
            last = pending[-1]
            open_threads.append({
                "platform": platform, "accountId": account_id, "threadId": thread_id, "mid": last.mid,
                "text": "\n".join(m.text for m in pending if m.text)[:2000], "messages": len(pending),
                "lastAt": last.sent_at.isoformat(), "windowEndsAt": (last.sent_at + timedelta(hours=hours)).isoformat(),
            })
        if blocked:
            notes.append(f"{blocked} conversation(s) wait for a reply on an account without the messaging permission.")
        return {"observedAt": now.isoformat(), "threads": open_threads[:MAX_THREADS], "faq": faq, "fallback": fallback,
                "link": str(window.get("link") or APPLY_LINK), "waitingForPermission": waiting, "unansweredWithoutPermission": blocked,
                "notes": notes}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        from .compliance_rules import detect_language

        faq = snapshot.get("faq") or DEFAULT_FAQ
        fallback = snapshot.get("fallback") or DEFAULT_FALLBACK
        link = snapshot.get("link") or APPLY_LINK
        now = datetime.fromisoformat(snapshot.get("observedAt") or datetime.now().astimezone().isoformat())
        out: list[ProposedAction] = []
        for t in snapshot.get("threads") or []:
            ends = datetime.fromisoformat(t["windowEndsAt"])
            if ends <= now:
                continue
            language = detect_language(t.get("text") or "") if t.get("text") else "en"
            key, hits = match_faq(t.get("text"), faq)
            source = faq.get(key) if key else fallback
            template = str(source.get(language) or source.get("en") or "")
            text = template.replace("{link}", link).strip()
            if not text:
                continue
            thread_key = f"{t['platform']}:{t['threadId']}"
            out.append(ProposedAction(
                kind="send_dm_reply", fingerprint=f"dm:{thread_key}:{t['mid']}"[:200], risk="medium", confidence=0.75 if key else 0.5,
                target_type="dm_thread", target_id=thread_key[:128], expires_in=ends - now,
                rationale=(f"A person wrote to the {t['platform'].title()} inbox ({t.get('messages', 1)} message(s) without a reply). "
                           + (f"It matches the FAQ \"{key}\" ({', '.join(hits)}), answered in {language}." if key
                              else f"No FAQ matches, so the fallback says the team will reply ({language}).")
                           + " Meta allows a reply until the 24-hour window closes; this proposal expires then."),
                evidence=[_ev("Message", (t.get("text") or "(attachment)")[:300], "direct_messages"),
                          _ev("Language", language, "detect_language"),
                          _ev("Answer", f"faq.{key}" if key else "template.dm_fallback", "dm_responder knowledge"),
                          _ev("Window closes", t["windowEndsAt"], "Meta 24-hour messaging window")],
                payload={"platform": t["platform"], "accountId": t["accountId"], "threadId": t["threadId"], "threadKey": thread_key,
                         "replyToMid": t["mid"], "text": text, "language": language, "faqKey": key, "agentTitle": self.title,
                         "title": "Reply to an Instagram DM" if t["platform"] == "instagram" else "Reply to a Messenger DM"},
            ))
        return out

    def golden_cases(self) -> list[dict[str, Any]]:
        base = {"observedAt": "2026-12-04T10:00:00+00:00", "faq": DEFAULT_FAQ, "fallback": DEFAULT_FALLBACK, "link": APPLY_LINK}
        thread = {"platform": "instagram", "accountId": "1789", "threadId": "555", "mid": "m_1", "text": "CSP kaise apply karein?",
                  "messages": 1, "lastAt": "2026-12-04T09:00:00+00:00", "windowEndsAt": "2026-12-05T09:00:00+00:00"}
        return [
            {"name": "no DMs, no replies", "input": {**base, "threads": []}, "expected": {"maxActions": 0}},
            {"name": "a DM in the window gets an FAQ answer",
             "input": {**base, "threads": [thread]},
             "expected": {"kinds": ["send_dm_reply"], "fingerprints": ["dm:instagram:555:m_1"], "maxActions": 1}},
            {"name": "outside the 24-hour window nothing is proposed",
             "input": {**base, "threads": [{**thread, "windowEndsAt": "2026-12-04T09:30:00+00:00"}]}, "expected": {"maxActions": 0}},
        ]
