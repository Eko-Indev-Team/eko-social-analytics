"""``engagement_responder`` — answers comments (agent #2 in docs/AGENTS_PLAN.md). No AI: replies come from an editable
FAQ template set (agent settings), intents from the stored classification or a deterministic keyword classifier.

Every 15 minutes it reads new or unreplied comments:

* Instagram comments on connected accounts (``instagram_comments``; the stored AI classification in
  ``comment_classifications`` is used when there is one);
* Facebook Page comments (``facebook_comments``);
* NADIA's Comments Intelligence rows (``comments``, ``needs_response``; their stored ``intent``) — these are not linked
  to an Instagram comment id, so they get lead conversion and tasks, never a public reply.

DMs: NADIA does not store DMs yet, so none are read (no DM syncing is added here).

Per comment it plans:

* **intent** — stored classification, else keywords (Hindi, Hinglish, English): application, eligibility,
  product/commission, location, positive feedback, complaint, spam;
* **language** — Devanagari script → Hindi; Latin with Hinglish words → Hinglish; else English;
* **reply** from the template for (intent, language) → ``reply_instagram_comment`` / ``reply_facebook_comment``
  (always approval; ``not_configured`` without the comments permission — then the draft goes into a task instead);
* spam → ``hide_comment``; applicants in Comments Intelligence → ``convert_to_lead`` (rows with a campaign) or a task;
* Instagram / Facebook applicants (keyword intent "application") are not this agent's: ``comment_owner`` hands them to
  the Comment lead catcher, which follows up in private. One agent per comment (docs/AGENTS_PLAN.md §2b ①);
* complaints, unknown intent and low confidence → ``create_task`` for a person (with the draft, never a public reply).

Never twice: a comment that already has a reply from the account/Page, or any open/done action of this agent, is skipped;
replies stop at ``daily_reply_cap`` per IST day.

AI (exception only, ``ai`` setting): when the rules cannot handle a comment — no intent found, confidence below
``min_confidence``, or a language other than Hindi / Hinglish / English — the task for a person is planned as usual and
AI drafts a reply and intent. A confident, answerable AI result becomes the reply (still approval-only, still checked by
``compliance_guard``); a low-confidence one stays a task with the AI draft. Complaints never go to AI.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.models import AgentAction, Comment, CommentClassification, FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection
from app.models.enums import IgConnectionStatus
from app.services.common import IST

from . import tools_engagement as tools  # registers the tools
from .base import Agent, AgentContext, ProposedAction
from .compliance_rules import check_content, detect_language, hinglish_markers, workspace_rules
from .knowledge import for_agent

INTENTS = ("application", "eligibility", "product", "location", "positive_feedback", "complaint", "spam")
LANGS = ("en", "hi", "hinglish")
INTENT_LABELS = {"application": "application / interest", "eligibility": "eligibility question", "product": "product / commission question",
                 "location": "location question", "positive_feedback": "positive feedback", "complaint": "complaint", "spam": "spam",
                 "unknown": "unclear"}
PLATFORM_LABELS = {"instagram": "Instagram", "facebook": "Facebook", "nadia": "Comments Intelligence"}
OPEN_STATUSES = ("proposed", "approved", "modified", "executing", "done")
MAX_ITEMS = 200

# Keyword lists (lower case). Latin keywords match whole words; Devanagari ones match as substrings.
KEYWORDS: dict[str, list[str]] = {
    "spam": ["http://", "https://", "www.", "follow me", "follow back", "check my profile", "visit my profile", "dm me for", "f4f", "l4l",
             "crypto", "bitcoin", "forex", "giveaway", "free followers", "promo code", "click the link", "telegram", "earn $", "sugar daddy",
             "investment plan dm"],
    "complaint": ["fraud", "scam", "fake", "cheat", "cheated", "complaint", "not working", "problem", "issue", "refund", "no response",
                  "not received", "worst", "pathetic", "paisa nahi mila", "paise nahi mile", "dhokha", "dhoka", "bakwas", "bekar", "jhooth",
                  "koi jawab nahi", "शिकायत", "धोखा", "फ्रॉड", "पैसा नहीं मिला", "समस्या", "बेकार", "बकवास"],
    "application": ["apply", "applied", "application", "join", "interested", "interest", "register", "registration", "sign up", "i want",
                    "want to open", "want to start", "how to start", "how to join", "chahiye", "lena hai", "kholna hai", "khulwana", "judna",
                    "jodna", "apply kaise", "kaise jude", "form", "मुझे चाहिए", "आवेदन", "अप्लाई", "जुड़ना", "खोलना है", "रजिस्टर",
                    "इंटरेस्टेड", "कैसे जुड़", "लेना है"],
    "eligibility": ["eligible", "eligibility", "qualification", "who can", "can i", "documents", "document", "age limit", "education",
                    "10th", "12th", "graduate", "padhai", "yogyata", "kya chahiye", "kaun kar sakta", "investment", "kitna paisa lagega",
                    "kitna invest", "kitne paise lagenge", "योग्यता", "दस्तावेज", "कौन कर सकता", "पढ़ाई", "उम्र", "निवेश", "कितना पैसा लगेगा"],
    "location": ["location", "my area", "my village", "my city", "district", "pincode", "pin code", "available in", "kaha", "kahan",
                 "mere gaon", "mere area", "mere shehar", "near me", "address", "branch", "गांव", "गाँव", "जिला", "पिनकोड", "कहाँ", "कहां",
                 "मेरे क्षेत्र", "शहर"],
    "product": ["commission", "income", "earning", "earnings", "earn", "kamai", "kamaai", "kitna milega", "kitni kamai", "salary", "charges",
                "fee", "fees", "cost", "what is csp", "csp kya", "services", "aeps", "money transfer", "account opening", "kiosk", "कमीशन",
                "कमाई", "कितना मिलेगा", "फीस", "सेवा", "कियोस्क"],
    "positive_feedback": ["thanks", "thank you", "thank u", "great", "nice", "good", "awesome", "helpful", "best", "dhanyavad", "dhanyawad",
                          "shukriya", "badhiya", "bahut accha", "bahut achha", "mast", "super", "👍", "❤", "🙏", "धन्यवाद", "शुक्रिया",
                          "बढ़िया", "बहुत अच्छा"],
}
# When two intents match equally often, the earlier one wins (spam and complaints first: they must reach a person).
PRIORITY = ("spam", "complaint", "application", "eligibility", "location", "product", "positive_feedback")

# Stored labels → our intents. AI classifier (comment_classifications) and Comments Intelligence (comments.intent).
AI_INTENT_MAP = {"product_inquiry": "product", "pricing_inquiry": "product", "contact_request": "application", "interest": "application",
                 "complaint_support": "complaint", "spam_irrelevant": "spam"}
COMMENT_INTENT_MAP = {"application": "application", "eligibility": "eligibility", "product": "product", "complaint": "complaint"}
AI_CONFIDENCE = {"low": 0.85, "medium": 0.65, "high": 0.45}  # by the classifier's own uncertainty

DEFAULT_TEMPLATES: dict[str, dict[str, str]] = {
    "application": {
        "en": "Thank you {name}! To become an SBI CSP (Customer Service Point) with Eko, please fill the form at the link in our bio. Our team will get in touch with you.",
        "hinglish": "Thank you {name}! Eko ke saath SBI CSP (Customer Service Point) shuru karne ke liye bio mein diye link par form bharein. Hamari team aapse sampark karegi.",
        "hi": "धन्यवाद {name}! Eko के साथ SBI CSP (ग्राहक सेवा केंद्र) शुरू करने के लिए हमारे बायो में दिए लिंक पर फॉर्म भरें। हमारी टीम आपसे संपर्क करेगी।",
    },
    "eligibility": {
        "en": "Hi {name}, eligibility depends on your PIN code, your education and the setup investment. Please fill the form at the link in our bio and our team will check it for you.",
        "hinglish": "Hi {name}, eligibility aapke PIN code, padhai aur setup investment par depend karti hai. Bio mein diye link par form bharein, hamari team check karke batayegi.",
        "hi": "नमस्ते {name}, योग्यता आपके पिन कोड, पढ़ाई और सेटअप निवेश पर निर्भर करती है। बायो में दिए लिंक पर फॉर्म भरें, हमारी टीम जाँच करके बताएगी।",
    },
    "product": {
        "en": "Hi {name}, as an SBI CSP with Eko you earn a commission on each transaction you do for customers (deposits, withdrawals, transfers and more). Earnings depend on your work. Details are in the form at the link in our bio.",
        "hinglish": "Hi {name}, Eko ke saath SBI CSP ban kar aapko har transaction par commission milta hai (jama, nikasi, transfer aur bahut kuch). Kamai aapke kaam par depend karti hai. Details ke liye bio ka link dekhein.",
        "hi": "नमस्ते {name}, Eko के साथ SBI CSP बनकर आपको हर लेन-देन पर कमीशन मिलता है (जमा, निकासी, ट्रांसफर आदि)। कमाई आपके काम पर निर्भर करती है। पूरी जानकारी बायो के लिंक में है।",
    },
    "location": {
        "en": "Thanks {name}! Availability depends on your PIN code. Please fill the form at the link in our bio with your PIN code and we will tell you if your area is open.",
        "hinglish": "Thanks {name}! Yeh aapke PIN code par depend karta hai. Bio ke link par form mein apna PIN code bharein, hum batayenge ki aapke area mein jagah hai ya nahi.",
        "hi": "धन्यवाद {name}! यह आपके पिन कोड पर निर्भर करता है। बायो के लिंक पर फॉर्म में अपना पिन कोड भरें, हम बताएंगे कि आपके क्षेत्र में जगह है या नहीं।",
    },
    "positive_feedback": {
        "en": "Thank you {name}, glad you liked it! 🙏",
        "hinglish": "Bahut shukriya {name}! 🙏",
        "hi": "बहुत धन्यवाद {name}! 🙏",
    },
    "complaint": {  # only ever a draft inside a task for a person
        "en": "Sorry to hear this, {name}. Please send us a direct message with the details so our team can look into it.",
        "hinglish": "Sorry {name}, aapko pareshani hui. Kripya details ke saath humein DM karein, hamari team dekhegi.",
        "hi": "क्षमा करें {name}, आपको परेशानी हुई। कृपया पूरी जानकारी के साथ हमें मैसेज करें, हमारी टीम देखेगी।",
    },
}
DEFAULT_SETTINGS: dict[str, Any] = {"daily_reply_cap": tools.DEFAULT_DAILY_REPLY_CAP, "min_confidence": 0.6, "lookback_days": 7,
                                    "templates": DEFAULT_TEMPLATES}


REPLYABLE = ("application", "eligibility", "product", "location", "positive_feedback")
# Letters of scripts other than Latin and Devanagari (Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada,
# Malayalam, Thai…, Arabic/Urdu, Cyrillic, CJK): the templates cannot answer those comments in their own language.
_OTHER_SCRIPT = re.compile(r"[\u0600-\u06ff\u0980-\u0dff\u0e00-\u0fff\u0400-\u04ff\u4e00-\u9fff]")
_LETTER = re.compile(r"[a-zA-Z\u0900-\u097f]")


def unsupported_language(text: str | None) -> bool:
    """True when most letters are in a script the templates do not cover (not Hindi, Hinglish or English)."""
    other = len(_OTHER_SCRIPT.findall(text or ""))
    return other > 0 and other >= len(_LETTER.findall(text or ""))


# ------------------------------------------------------------------------------------------------ helpers
def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


def _kw_regex(word: str) -> re.Pattern[str]:
    escaped = re.escape(word).replace(r"\ ", r"\s+")
    if not word.isascii() or not word[:1].isalnum():
        return re.compile(escaped)
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])")


_KW = {intent: [(w, _kw_regex(w)) for w in words] for intent, words in KEYWORDS.items()}


def classify_keywords(text: str | None) -> tuple[str, float, list[str]]:
    """(intent, confidence, matched keywords). No keyword → ("unknown", 0.3, [])."""
    low = re.sub(r"\s+", " ", (text or "").lower())
    matches = {intent: [w for w, rx in pats if rx.search(low)] for intent, pats in _KW.items()}
    best = max(PRIORITY, key=lambda i: (len(matches[i]) > 0 and (i == "spam" or i == "complaint"), len(matches[i]), -PRIORITY.index(i)))
    if not matches[best]:
        return "unknown", 0.3, []
    return best, round(min(0.9, 0.55 + 0.15 * len(matches[best])), 2), matches[best]


# Who owns a comment (docs/AGENTS_PLAN.md §2b ①). Exactly one agent acts on each comment, decided here and only from the
# keyword triage above (never from AI or a stored classification, so the answer cannot change between runs):
# an Instagram / Facebook comment whose intent is to apply goes to the Comment lead catcher (private follow-up);
# everything else (questions, praise, spam, complaints, unclear, Comments Intelligence rows) stays with this agent.
APPLICANT_INTENTS = ("application",)
LEAD_CATCHER_PLATFORMS = ("instagram", "facebook")


def comment_owner(platform: str | None, text: str | None) -> str:
    """``"lead_catcher"`` or ``"engagement_responder"`` for one comment."""
    if platform in LEAD_CATCHER_PLATFORMS and classify_keywords(text)[0] in APPLICANT_INTENTS:
        return "lead_catcher"
    return "engagement_responder"


def merged_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    out = {**DEFAULT_SETTINGS, **{k: v for k, v in raw.items() if k != "templates"}}
    templates = {intent: dict(langs) for intent, langs in DEFAULT_TEMPLATES.items()}
    for intent, langs in (raw.get("templates") or {}).items():
        if intent in templates and isinstance(langs, dict):
            for lang, text in langs.items():
                if lang in LANGS and isinstance(text, str) and text.strip():
                    templates[intent][lang] = text
    out["templates"] = templates
    return out


def render(template: str, *, name: str | None) -> str:
    return template.replace("{name}", (name or "").strip() or "there").strip()


# ---------------------------------------------------------------------------------------------- the agent
class EngagementResponder(Agent):
    key = "engagement_responder"
    title = "Engagement responder"
    description = ("Comments on Instagram and the Facebook Page: sorts each by intent, drafts a reply in the same language from the "
                   "FAQ templates, hides spam and hands complaints and unclear cases to a person. People who want to apply go to the "
                   "Comment lead catcher, which follows up in private.")
    required_sources = ()
    optional_sources = ("instagram", "facebook_page")
    tools = ("reply_instagram_comment", "reply_facebook_comment", "hide_comment", "convert_to_lead", "create_task")
    default_schedule = "every 15m"
    default_limits = {"max_actions_per_run": 30, "daily_action_cap": 200, "dedupe_hours": 24 * 30, "action_ttl_hours": 48}
    default_settings = {**{k: v for k, v in DEFAULT_SETTINGS.items() if k != "templates"}, "ai": True}
    knowledge_settings_keys = ("templates",)
    implemented = True
    ai_capable = True
    trigger_label = "New comment + every 15 min"
    minutes_saved_per_action = 3.0

    # ------------------------------------------------------------------------------------------- collect
    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """One reply template per intent ({en, hinglish, hi}). The keyword triage stays in code: ``comment_owner`` (which
        agent owns a comment) reads it too, and the boundary between two agents is the harness's, not one agent's KB."""
        templates = merged_settings(saved_settings)["templates"]
        return [{"kind": "template", "key": f"template.{intent}", "body": templates[intent]} for intent in DEFAULT_TEMPLATES]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = merged_settings(ctx.agent.settings if ctx.agent is not None else None)
        cfg["templates"] = merged_settings({"templates": for_agent(ctx, self).bodies("template.")})["templates"]
        since = now - timedelta(days=float(cfg.get("lookback_days") or 7))
        notes: list[str] = []
        items: list[dict[str, Any]] = []

        # Instagram.
        conns = {c.id: c for c in db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected))}
        if not conns:
            notes.append("No Instagram account connected: Instagram comments skipped.")
        elif not ctx.settings.instagram_enabled:
            notes.append("Instagram is not configured on this server: replies there are not possible.")
        ig_rows = list(db.scalars(select(InstagramComment).where(
            InstagramComment.connection_id.in_(list(conns)), InstagramComment.parent_ig_comment_id.is_(None),
            func.coalesce(InstagramComment.commented_at, InstagramComment.first_seen_at) >= since,
        ).order_by(func.coalesce(InstagramComment.commented_at, InstagramComment.first_seen_at).desc()).limit(MAX_ITEMS))) if conns else []
        cls_by_id = self._classifications(db, "instagram", [r.id for r in ig_rows])
        for r in ig_rows:
            conn = conns[r.connection_id]
            if (r.username or "").lower() == (conn.username or "").lower() or r.hidden:
                continue
            if tools.ig_already_replied(db, r, conn):
                continue
            can = tools.ig_can_reply(conn) and ctx.settings.instagram_enabled
            items.append({"platform": "instagram", "id": r.id, "text": r.text or "", "author": r.username, "createdAt": _iso(r.commented_at or r.first_seen_at),
                          "account": f"@{conn.username}", "canReply": can,
                          "replyBlockedReason": None if can else ("Instagram is not configured on this server" if not ctx.settings.instagram_enabled
                                                                  else f"@{conn.username} has no comments permission (instagram_business_manage_comments)"),
                          "stored": cls_by_id.get(r.id), "href": "/accounts"})

        # Facebook Page.
        pages = {p.id: p for p in db.scalars(select(FacebookPage).where(FacebookPage.status.in_(("connected", "action_required"))))}
        if not pages:
            notes.append("No Facebook Page connected: Facebook comments skipped.")
        fb_rows = list(db.execute(select(FacebookComment, FacebookPost.permalink).join(FacebookPost, FacebookPost.id == FacebookComment.post_id).where(
            FacebookComment.page_id.in_(list(pages)), FacebookComment.from_page.is_(False), FacebookComment.parent_id.is_(None),
            FacebookComment.replied_by_page.is_(False), FacebookComment.is_hidden.is_(False),
            func.coalesce(FacebookComment.created_time, FacebookComment.created_at) >= since,
        ).order_by(func.coalesce(FacebookComment.created_time, FacebookComment.created_at).desc()).limit(MAX_ITEMS))) if pages else []
        for c, permalink in fb_rows:
            page = pages[c.page_id]
            can = tools.fb_can_reply(page) and ctx.settings.facebook_configured
            items.append({"platform": "facebook", "id": c.id, "text": c.message or "", "author": c.author_name, "createdAt": _iso(c.created_time or c.created_at),
                          "account": page.name, "canReply": can, "permalink": permalink,
                          "replyBlockedReason": None if can else ("The Facebook integration is not configured on this server" if not ctx.settings.facebook_configured
                                                                  else f"\"{page.name}\" has no {tools.FB_ENGAGEMENT_SCOPE} permission"),
                          "stored": None, "href": "/facebook"})

        # Comments Intelligence (NADIA's own triage rows; demo rows are never acted on).
        ws_rows = list(db.scalars(select(Comment).where(Comment.status == "needs_response", Comment.is_demo.is_(False), Comment.lead_id.is_(None),
                                                        Comment.received_at >= since).order_by(Comment.received_at.desc()).limit(MAX_ITEMS)))
        ws_cls = self._classifications(db, "workspace", [r.id for r in ws_rows])
        for r in ws_rows:
            stored = ws_cls.get(r.id)
            mapped = COMMENT_INTENT_MAP.get(getattr(r.intent, "value", r.intent))
            if stored is None and mapped:
                stored = {"intent": mapped, "confidence": round(max(0.5, min(0.95, (r.intent_score or 0) / 100)), 2), "source": "comments.intent",
                          "label": getattr(r.intent, "value", r.intent)}
            items.append({"platform": "nadia", "id": r.id, "text": r.text or "", "author": r.handle, "createdAt": _iso(r.received_at),
                          "account": r.surface, "canReply": False, "replyBlockedReason": "Comments Intelligence rows are not linked to an Instagram comment",
                          "canConvert": bool(r.campaign_id), "stored": stored, "href": "/comments"})
        notes.append("DMs are not stored in NADIA yet, so DMs are not read.")

        # Already handled by this agent (any open or done action) → never again.
        handled = sorted({tid for (tid,) in db.execute(select(AgentAction.target_id).where(
            AgentAction.agent_key == self.key, AgentAction.status.in_(OPEN_STATUSES), AgentAction.target_id.is_not(None)))})
        day_start = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
        replies_today = db.scalar(select(func.count()).select_from(AgentAction).where(
            AgentAction.kind.in_(tools.REPLY_KINDS), AgentAction.created_at >= day_start, AgentAction.status.in_(OPEN_STATUSES))) or 0
        return {"observedAt": now.isoformat(), "items": items, "handledTargetIds": handled, "repliesToday": replies_today,
                "settings": {k: cfg[k] for k in ("daily_reply_cap", "min_confidence", "lookback_days")}, "templates": cfg["templates"], "notes": notes}

    @staticmethod
    def _classifications(db, source: str, ids: list[str]) -> dict[str, dict[str, Any]]:
        if not ids:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for c in db.scalars(select(CommentClassification).where(CommentClassification.source == source, CommentClassification.comment_id.in_(ids))
                            .order_by(CommentClassification.created_at.desc())):
            if c.comment_id in out:
                continue
            label = c.reviewed_intent or c.intent
            intent = AI_INTENT_MAP.get(label)
            sentiment = c.reviewed_sentiment or c.sentiment
            if intent is None and sentiment == "positive":
                intent = "positive_feedback"
            if intent is None:
                continue  # "other": the keyword classifier decides
            out[c.comment_id] = {"intent": intent, "confidence": 0.95 if c.review_status in ("confirmed", "corrected") else AI_CONFIDENCE.get(c.uncertainty, 0.6),
                                 "source": "comment_classifications", "label": label, "reviewed": c.review_status != "unreviewed"}
        return out

    # ---------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        cfg = snapshot.get("settings") or {}
        templates = merged_settings({"templates": snapshot.get("templates") or {}})["templates"]
        min_conf = float(cfg.get("min_confidence") if cfg.get("min_confidence") is not None else 0.6)
        cap = int(cfg.get("daily_reply_cap") if cfg.get("daily_reply_cap") is not None else tools.DEFAULT_DAILY_REPLY_CAP)
        budget = {"left": max(0, cap - int(snapshot.get("repliesToday") or 0))}  # shared with ai_assist
        handled = set(snapshot.get("handledTargetIds") or [])
        out: list[ProposedAction] = []

        for item in snapshot.get("items") or []:
            if item["id"] in handled or not (item.get("text") or "").strip():
                continue
            if comment_owner(item["platform"], item["text"]) != self.key:
                continue  # an applicant: the Comment lead catcher follows up in private (§2b ①)
            platform, text, author = item["platform"], item["text"], item.get("author") or ""
            stored = item.get("stored")
            if stored:
                intent, conf, matched, how = stored["intent"], float(stored.get("confidence") or 0.6), [], f"stored classification ({stored.get('source')}: {stored.get('label')})"
            else:
                intent, conf, matched = classify_keywords(text)
                how = "keyword classifier"
            kw_intent, _kw_conf, kw_matched = classify_keywords(text)
            if not matched and kw_intent == intent:
                matched = kw_matched
            lang = detect_language(text)
            src = {"instagram": "instagram_comments", "facebook": "facebook_comments", "nadia": "comments"}[platform]
            who = f"@{author}" if platform != "facebook" and author else (author or "someone")
            where = PLATFORM_LABELS[platform]
            original = {"platform": platform, "author": author, "text": text[:2000], "createdAt": item.get("createdAt"), "account": item.get("account"),
                        "permalink": item.get("permalink")}
            evidence = [_ev("Comment", text[:500], src), _ev("From", who, src), _ev("Where", f"{where} · {item.get('account') or '—'}", src),
                        _ev("Intent", f"{INTENT_LABELS[intent]} ({how})", "engagement_responder"),
                        _ev("Matched keywords", ", ".join(matched) if matched else "—", "engagement_responder"),
                        _ev("Language", {"hi": "Hindi (Devanagari)", "hinglish": "Hinglish", "en": "English"}[lang]
                            + (f" — markers: {', '.join(hinglish_markers(text)[:5])}" if lang == "hinglish" else ""), "engagement_responder")]
            template_key = f"{intent}/{lang}"
            draft = render(templates[intent][lang], name=author) if intent in templates else None
            target_type = {"instagram": "instagram_comment", "facebook": "facebook_comment", "nadia": "comment"}[platform]
            common = {"target_type": target_type, "target_id": item["id"]}

            def task(title: str, body: str, why: str, fp: str, confidence: float) -> None:
                out.append(ProposedAction(
                    kind="create_task", fingerprint=fp, rationale=why, confidence=confidence, risk="low",
                    evidence=[*evidence, *([_ev("Draft reply (template)", template_key, "agent settings")] if draft else [])],
                    payload={"title": title, "body": body, "href": item.get("href") or "/agents/inbox", "category": "leads", "agentTitle": self.title,
                             "originalComment": original, "draftReply": draft,
                             "meta": [{"label": "Intent", "value": INTENT_LABELS[intent]}, {"label": "Where", "value": where}]}, **common))

            # 1. Spam → hide (Instagram / Facebook only).
            if intent == "spam" and conf >= min_conf:
                if platform in ("instagram", "facebook"):
                    out.append(ProposedAction(
                        kind="hide_comment", fingerprint=f"hide:{platform}:{item['id']}", risk="medium", confidence=conf,
                        rationale=f"The comment from {who} on {where} looks like spam ({how}). Hiding keeps the post clean; it can be unhidden.",
                        evidence=evidence, payload={"title": f"Hide spam comment from {who}", "platform": platform, "commentId": item["id"],
                                                    "originalComment": original}, **common))
                continue

            # 2. Complaints, unclear, low-confidence and other-language comments → a person (AI may draft, see ai_assist).
            unsupported = unsupported_language(text)
            if intent in ("complaint", "unknown") or conf < min_conf or unsupported:
                reason = ("a complaint" if intent == "complaint" else "unclear (no stored classification or keyword matched)" if intent == "unknown"
                          else "in a language the reply templates do not cover" if unsupported
                          else f"classified as {INTENT_LABELS[intent]} with low confidence ({conf:.0%} < {min_conf:.0%})")
                body = f"{who} on {where} wrote: \"{text[:400]}\"\n\nThis is {reason}, so a person should answer."
                if draft:
                    body += f"\n\nSuggested reply ({template_key}): {draft}"
                task(f"Answer {who} on {where}", body, f"The comment is {reason}; complaints and unclear cases always go to a person, never an automatic reply.",
                     f"task:{platform}:{item['id']}", conf)
                if intent != "complaint":
                    ai_reason = ("intent unknown" if intent == "unknown" else "language not Hindi, Hinglish or English" if unsupported
                                 else f"low confidence ({conf:.0%} < {min_conf:.0%})")
                    reply_lang = lang if not unsupported else "en"
                    out[-1].ai_request = {
                        "reason": ai_reason, "text": text, "author": author, "who": who, "where": where, "platform": platform,
                        "languageHint": "other (reply in that language if you can, else simple English)" if unsupported else lang,
                        "templates": {i: templates[i][reply_lang] for i in REPLYABLE if i in templates},
                        "canReply": bool(item.get("canReply")), "canConvert": bool(item.get("canConvert")), "minConfidence": min_conf,
                        "budget": budget, "cap": cap, "original": original, "evidence": evidence, "lang": lang}
                continue

            # 3. Applicants → lead (Comments Intelligence rows with a campaign).
            if intent == "application" and platform == "nadia":
                if item.get("canConvert"):
                    out.append(ProposedAction(
                        kind="convert_to_lead", fingerprint=f"lead:{item['id']}", risk="low", confidence=conf,
                        rationale=f"{who} wants to apply ({how}). Converting the comment creates the lead with NADIA's usual conversion (no duplicate leads).",
                        evidence=evidence, payload={"title": f"Turn {who} into a lead", "commentId": item["id"], "originalComment": original}, **common))
                else:
                    task(f"Add {who} as a lead", f"{who} wants to apply: \"{text[:400]}\"\n\nThe comment is not linked to a campaign, so add the lead by hand.",
                         "The applicant's comment has no campaign, so the automatic conversion cannot be used.", f"task:{platform}:{item['id']}", conf)
                continue
            if platform == "nadia":
                continue  # no public reply possible for these rows; nothing else to do

            # 4. Reply (Instagram / Facebook) — or a task with the draft when replying is not possible.
            if not item.get("canReply") or budget["left"] <= 0:
                why = item.get("replyBlockedReason") if not item.get("canReply") else f"the daily reply cap ({cap}) is reached"
                task(f"Reply to {who} on {where}",
                     f"{who} wrote: \"{text[:400]}\"\n\nNADIA cannot reply itself ({why}). Suggested reply ({template_key}):\n{draft}",
                     f"Drafted a {INTENT_LABELS[intent]} reply, but {why}; a person can post it.", f"task:{platform}:{item['id']}", conf)
                continue
            budget["left"] -= 1
            kind = "reply_instagram_comment" if platform == "instagram" else "reply_facebook_comment"
            out.append(ProposedAction(
                kind=kind, fingerprint=f"reply:{platform}:{item['id']}", risk="medium", confidence=conf,
                rationale=(f"{who} asked a {INTENT_LABELS[intent]} on {where} ({how}). The reply is the '{template_key}' FAQ template, "
                           f"in the comment's language. Public replies always wait for approval."),
                evidence=[*evidence, _ev("Template used", template_key, "agent knowledge · template." + template_key.split("/")[0]),
                          _ev("Replies today", f"{cap - budget['left']} of {cap}", "agent_actions")],
                payload={"title": f"Reply to {who} on {where}", "message": draft, "platform": platform, "commentId": item["id"],
                         "intent": intent, "language": lang, "template": template_key, "audienceLanguage": lang, "originalComment": original},
                **common))
        return out

    # ------------------------------------------------------------------------------------------ AI fallback
    def ai_assist(self, ai: Any, p: ProposedAction, snapshot: dict[str, Any]) -> None:
        from app.ai.prompts import AGENT_SYSTEMS
        from app.ai.schemas import ReplyDraft

        req = p.ai_request or {}
        out, model = ai.ask(system=AGENT_SYSTEMS["reply"], schema=ReplyDraft,
                            payload={"comment": req["text"][:600], "languageHint": req["languageHint"], "faqTemplates": req["templates"]})
        if out is None:
            return
        reply = render(out.reply, name=req.get("author"))
        if any(f["severity"] == "block" for f in check_content(reply, {"channel": "public_reply"}, workspace_rules(ai.db))):
            ai.note("AI reply failed compliance, used template")
            return
        p.ai_model = model
        platform, who, where = req["platform"], req["who"], req["where"]
        ai_ev = [_ev("AI intent", f"{INTENT_LABELS.get(out.intent, out.intent)} ({out.confidence:.0%})", f"agent ai · {model}"),
                 _ev("AI draft reply", reply, f"agent ai · {model}")]
        confident = out.intent in REPLYABLE and out.confidence >= float(req["minConfidence"])
        budget = req["budget"]
        if confident and platform in ("instagram", "facebook") and req["canReply"] and budget["left"] > 0:
            budget["left"] -= 1
            p.kind = "reply_instagram_comment" if platform == "instagram" else "reply_facebook_comment"
            p.fingerprint, p.risk, p.confidence = f"reply:{platform}:{p.target_id}", "medium", round(out.confidence, 2)
            p.rationale = (f"The rules could not handle this comment ({req['reason']}), so AI drafted the reply: "
                           f"{INTENT_LABELS.get(out.intent, out.intent)} with {out.confidence:.0%} confidence. Public replies always wait for approval.")
            p.evidence = [*req["evidence"], *ai_ev, _ev("Replies today", f"{req['cap'] - budget['left']} of {req['cap']}", "agent_actions")]
            p.payload = {"title": f"Reply to {who} on {where}", "message": reply, "platform": platform, "commentId": p.target_id,
                         "intent": out.intent, "language": req["lang"], "template": None, "audienceLanguage": req["lang"],
                         "originalComment": req["original"]}
            return
        if confident and platform == "nadia" and out.intent == "application" and req["canConvert"]:
            p.kind, p.fingerprint, p.confidence = "convert_to_lead", f"lead:{p.target_id}", round(out.confidence, 2)
            p.rationale = f"The rules could not handle this comment ({req['reason']}); AI reads it as an application ({out.confidence:.0%})."
            p.evidence = [*req["evidence"], *ai_ev]
            p.payload = {"title": f"Turn {who} into a lead", "commentId": p.target_id, "originalComment": req["original"]}
            return
        # Low confidence (or nothing to answer publicly): the task stays, with the AI draft for the person.
        p.evidence = [*(p.evidence or []), *ai_ev]
        p.payload = {**p.payload, "draftReply": reply,
                     "body": (f"{p.payload.get('body') or ''}\n\nAI draft ({model}, {out.confidence:.0%} confident, intent "
                              f"{INTENT_LABELS.get(out.intent, out.intent)}): {reply}").strip()}

    # --------------------------------------------------------------------------------------------- golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        base = {"observedAt": "2026-12-02T06:00:00+00:00", "handledTargetIds": [], "repliesToday": 0,
                "settings": {"daily_reply_cap": 40, "min_confidence": 0.6, "lookback_days": 7}, "templates": {}}

        def ig(cid: str, text: str, **extra: Any) -> dict[str, Any]:
            return {"platform": "instagram", "id": cid, "text": text, "author": "asha", "account": "@eko", "canReply": True, "stored": None, **extra}

        return [
            {"name": "no comments raises nothing", "input": {**base, "items": []}, "expected": {"maxActions": 0}},
            {"name": "Hinglish eligibility question gets a reply", "input": {**base, "items": [ig("igcm_g1", "Kya main eligible hoon? documents kya chahiye")]},
             "expected": {"fingerprints": ["reply:instagram:igcm_g1"], "kinds": ["reply_instagram_comment"]}},
            {"name": "spam is hidden, not answered", "input": {**base, "items": [ig("igcm_g2", "Follow me for free followers https://spam.example")]},
             "expected": {"fingerprints": ["hide:instagram:igcm_g2"], "absentFingerprints": ["reply:instagram:igcm_g2"]}},
            {"name": "complaint goes to a person", "input": {**base, "items": [ig("igcm_g3", "Yeh fraud hai, paisa nahi mila")]},
             "expected": {"fingerprints": ["task:instagram:igcm_g3"], "absentFingerprints": ["reply:instagram:igcm_g3"]}},
            {"name": "already handled is skipped", "input": {**base, "handledTargetIds": ["igcm_g4"], "items": [ig("igcm_g4", "commission kitna milega?")]},
             "expected": {"maxActions": 0}},
            {"name": "applicant is left to the lead catcher", "input": {**base, "items": [ig("igcm_g6", "Mujhe CSP chahiye, apply kaise karein?")]},
             "expected": {"maxActions": 0}},
            {"name": "Comments Intelligence applicant stays here", "input": {**base, "items": [
                {"platform": "nadia", "id": "cmt_g7", "text": "Mujhe CSP chahiye, apply kaise karein?", "author": "asha", "account": "Reel",
                 "canReply": False, "canConvert": True, "stored": None}]},
             "expected": {"fingerprints": ["lead:cmt_g7"], "kinds": ["convert_to_lead"]}},
            {"name": "daily cap reached → task instead of reply", "input": {**base, "repliesToday": 40, "items": [ig("igcm_g5", "what is the commission?")]},
             "expected": {"fingerprints": ["task:instagram:igcm_g5"], "absentFingerprints": ["reply:instagram:igcm_g5"]}},
        ]
