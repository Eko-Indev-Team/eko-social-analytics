"""``compliance_guard`` rules engine (docs/AGENTS_PLAN.md #6). Deterministic, no AI.

``check_content(text, context) -> findings`` runs every enabled rule over one piece of text. A finding is
``{"ruleId", "label", "category", "severity": "block" | "warn", "message", "match"}``. ``match`` never repeats a full
phone or Aadhaar number (it is masked).

Rules come from ``DEFAULT_RULES`` merged with the workspace's edits, stored in the ``compliance_guard`` agent's OWN
knowledge base (``agent_knowledge``, one ``rule.<id>`` entry per rule; before it is seeded, the old
``settings["rules"]``) (same ``id`` = override of ``enabled`` / ``severity`` / ``label`` / ``message`` / ``phrases`` /
``channels``; a new ``id`` = a custom phrase rule). Custom rules are phrase lists only (no user regex, so a rule can never
hang the checker). Rule types:

* ``phrases`` — any phrase found (case-insensitive, whole words for Latin text; plain substring for Devanagari);
* ``regex``   — built-in patterns only (``patterns``);
* ``builtin`` — a named check: PII (phone, Aadhaar, email), all-caps, excessive punctuation, SBI without "CSP", and a
  language / audience mismatch.

Inline use: the runner calls ``compliance_gate`` before executing any action whose tool declares ``content_fields``
(and ``proposal_evidence`` when the action is proposed). A ``block`` finding stops the action (``failed`` with the
findings); ``warn`` findings are attached to the action's evidence so they show on the Inbox card.
"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any

from .tools import ToolError

if TYPE_CHECKING:  # pragma: no cover
    from sqlalchemy.orm import Session

    from .tools import Tool

SEVERITIES = ("block", "warn")
CHANNELS = ("public_reply", "post", "ad", "message", "email")
MAX_TEXT = 20_000
MAX_CUSTOM_RULES = 100
MAX_PHRASES = 60
SOURCE = "compliance_guard"

# ---------------------------------------------------------------------------------------------- defaults
DEFAULT_RULES: list[dict[str, Any]] = [
    # Banned claims ---------------------------------------------------------------------------------------
    {"id": "claim_guaranteed_income", "category": "banned_claim", "label": "Guaranteed income claim", "severity": "block", "type": "phrases",
     "phrases": ["guaranteed income", "guaranteed earning", "guaranteed earnings", "guaranteed salary", "guaranteed profit", "fixed income",
                 "fixed monthly income", "assured income", "pakki kamai", "pakki income", "guaranteed kamai", "fix kamai",
                 "गारंटीड इनकम", "गारंटीड कमाई", "पक्की कमाई", "निश्चित आय", "गारंटी आय"],
     "message": "Do not promise a guaranteed or fixed income. Say that CSPs earn a commission on each transaction."},
    {"id": "claim_100_guaranteed", "category": "banned_claim", "label": "\"100% guaranteed\" claim", "severity": "block", "type": "regex",
     "patterns": [r"100\s*(%|percent|pratishat|प्रतिशत)\s*(guarantee[d]?|pakka|sure|गारंटी|पक्का)", r"\bguarantee[d]?\s*100\s*%"],
     "message": "Do not write \"100% guaranteed\" (or \"100% pakka\")."},
    {"id": "claim_no_risk", "category": "banned_claim", "label": "\"No risk\" claim", "severity": "block", "type": "phrases",
     "phrases": ["no risk", "zero risk", "risk free", "risk-free", "without any risk", "koi risk nahi", "bina risk", "bilkul safe",
                 "कोई रिस्क नहीं", "बिना जोखिम", "कोई जोखिम नहीं", "जोखिम मुक्त"],
     "message": "Every business has some risk. Do not say \"no risk\" or \"risk free\"."},
    {"id": "claim_government_job", "category": "banned_claim", "label": "Government or bank job claim", "severity": "block", "type": "phrases",
     "phrases": ["government job", "govt job", "govt. job", "sarkari naukri", "sarkari job", "bank job", "bank ki naukri", "permanent job",
                 "सरकारी नौकरी", "बैंक की नौकरी", "बैंक में नौकरी", "पक्की नौकरी"],
     "message": "A CSP is a business partnership with Eko, not a government or bank job."},
    {"id": "fake_urgency", "category": "banned_claim", "label": "Fake urgency", "severity": "warn", "type": "phrases",
     "phrases": ["last chance", "only today", "today only", "limited seats", "offer ends today", "hurry up", "apply immediately", "only few seats",
                 "sirf aaj", "aaj hi apply", "aakhri mauka", "jaldi karein", "jaldi karo",
                 "आखिरी मौका", "सिर्फ आज", "केवल आज", "जल्दी करें", "सीमित सीटें"],
     "message": "Avoid pressure words like \"last chance\" or \"only today\" unless there is a real deadline."},
    # SBI / ESAF brand --------------------------------------------------------------------------------------
    {"id": "brand_sbi_impersonation", "category": "brand", "label": "Implies being SBI", "severity": "block", "type": "regex",
     "patterns": [r"\bwe\s+are\s+(the\s+)?(sbi|state\s+bank)\b", r"\b(sbi|state\s+bank\s+of\s+india)\s+official\b", r"\bofficial\s+(sbi|state\s+bank)\b",
                  r"\bthis\s+is\s+(sbi|state\s+bank)\b", r"\b(sbi|state\s+bank)\s+(team|branch)\s+(here|se)\b", r"\bhum\s+(sbi|state\s+bank)\s+(se\s+)?(hai|hain)\b",
                  r"हम\s*(एसबीआई|SBI|स्टेट\s*बैंक)\s*(से)?\s*(है|हैं)", r"\bsbi\s+ki\s+(taraf|or)\s+se\b"],
     "message": "Do not imply that NADIA or Eko is SBI. Say \"SBI CSP (Customer Service Point) through Eko\"."},
    {"id": "brand_sbi_csp_wording", "category": "brand", "label": "SBI without \"CSP\"", "severity": "warn", "type": "builtin", "check": "sbi_without_csp",
     "channels": ["post", "ad"],
     "message": "When you name SBI, say \"SBI CSP\" or \"SBI Customer Service Point\" so it is clear this is a CSP, not the bank."},
    {"id": "brand_esaf_name", "category": "brand", "label": "ESAF name", "severity": "warn", "type": "regex",
     "patterns": [r"\besaf\s+bank\b"],
     "message": "The bank's name is \"ESAF Small Finance Bank\" (not \"ESAF Bank\")."},
    # Meta policy -----------------------------------------------------------------------------------------
    {"id": "meta_personal_attributes", "category": "meta_policy", "label": "Personal attributes (Meta policy)", "severity": "block", "type": "regex",
     "patterns": [r"\bare\s+you\s+(poor|unemployed|jobless|in\s+debt|broke|struggling|bankrupt|sick|disabled|divorced|depressed)\b",
                  r"\b(you\s+are|you're)\s+(poor|unemployed|jobless|in\s+debt|broke)\b",
                  r"\bkya\s+aap\s+(berozgar|garib|gareeb|bekar|kangal|karz\s+mein)\b", r"\baap\s+(berozgar|garib|gareeb)\s+(ho|hain|hai)\b",
                  r"क्या\s+आप\s+(बेरोजगार|गरीब|कर्ज\s*में|बेकार)"],
     "message": "Meta does not allow text that asserts or implies a personal attribute (finances, job, health). Talk about the opportunity instead."},
    {"id": "meta_sensitive_words", "category": "meta_policy", "label": "Policy-sensitive words", "severity": "warn", "type": "phrases",
     "phrases": ["get rich", "rich quick", "double your money", "paisa double", "loan guaranteed", "instant loan", "earn lakhs", "lakhs per month",
                 "पैसा डबल", "लाखों कमाएं"],
     "message": "Meta reviews \"get rich\" style money claims strictly; rephrase as commission per transaction."},
    # PII in public text ----------------------------------------------------------------------------------
    {"id": "pii_phone", "category": "pii", "label": "Phone number in public text", "severity": "block", "type": "builtin", "check": "phone",
     "channels": ["public_reply", "post", "ad"],
     "message": "Do not post a phone number publicly. Ask the person to send a direct message or fill the form."},
    {"id": "pii_aadhaar", "category": "pii", "label": "Aadhaar-like number", "severity": "block", "type": "builtin", "check": "aadhaar",
     "channels": ["public_reply", "post", "ad", "message", "email"],
     "message": "A 12-digit Aadhaar-like number must never be posted or sent."},
    {"id": "pii_email", "category": "pii", "label": "Email address in a public reply", "severity": "warn", "type": "builtin", "check": "email",
     "channels": ["public_reply"],
     "message": "Avoid personal email addresses in public replies."},
    # Style -----------------------------------------------------------------------------------------------
    {"id": "style_all_caps", "category": "style", "label": "ALL CAPS", "severity": "warn", "type": "builtin", "check": "all_caps",
     "message": "Too much text in capital letters reads as shouting (and Meta may reject the ad)."},
    {"id": "style_punctuation", "category": "style", "label": "Excessive punctuation", "severity": "warn", "type": "builtin", "check": "punctuation",
     "message": "Use at most one ! or ? at a time."},
    # Language --------------------------------------------------------------------------------------------
    {"id": "language_mismatch", "category": "language", "label": "Language does not match the audience", "severity": "warn", "type": "builtin",
     "check": "language_mismatch",
     "message": "The text is in a different language from its audience (for example an English reply to a Hindi comment)."},
]
DEFAULT_IDS = {r["id"]: r for r in DEFAULT_RULES}
EDITABLE_KEYS = ("enabled", "severity", "label", "message", "phrases", "channels")

# -------------------------------------------------------------------------------------- language helpers
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_LATIN = re.compile(r"[A-Za-z]")
HINGLISH_MARKERS = frozenset({
    "hai", "hain", "kya", "kaise", "kaisa", "kaisi", "mujhe", "mera", "meri", "mere", "chahiye", "kitna", "kitni", "kitne", "nahi", "nahin",
    "haan", "karna", "karein", "karo", "kahan", "kaha", "milega", "milegi", "sakte", "sakta", "sakti", "aap", "aapka", "hoga", "hogi", "bhai",
    "ji", "kab", "kyu", "kyun", "kyon", "accha", "achha", "acha", "toh", "tha", "thi", "lagega", "lagta", "batao", "bataye", "bataiye", "apna",
    "humko", "hume", "hamein", "wala", "wali", "gaon", "kaun", "jankari", "chahta", "chahti", "dijiye", "kijiye",
})


def detect_language(text: str | None) -> str:
    """``hi`` (Devanagari script), ``hinglish`` (Latin script with Hindi words) or ``en``. Empty text → ``en``."""
    text = text or ""
    deva, latin = len(_DEVANAGARI.findall(text)), len(_LATIN.findall(text))
    if deva and deva >= 0.3 * (deva + latin):
        return "hi"
    words = re.findall(r"[a-z]+", text.lower())
    if any(w in HINGLISH_MARKERS for w in words):
        return "hinglish"
    return "en"


def hinglish_markers(text: str | None) -> list[str]:
    return sorted({w for w in re.findall(r"[a-z]+", (text or "").lower()) if w in HINGLISH_MARKERS})


AUDIENCE_ALIASES = {"hindi": "hi", "hi": "hi", "hinglish": "hinglish", "english": "en", "en": "en"}
LANGUAGE_NAMES = {"hi": "Hindi", "hinglish": "Hinglish", "en": "English"}


def _language_ok(text_lang: str, audience: str) -> bool:
    if text_lang == audience:
        return True
    # Hinglish (Hindi in Latin letters) is read by both Hindi and English audiences of this business.
    return text_lang == "hinglish" or (audience == "hinglish" and text_lang in ("hi", "en"))


# ------------------------------------------------------------------------------------------ matching
def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip().lower()


def _phrase_regex(phrase: str) -> re.Pattern[str] | None:
    phrase = _normalize(phrase)
    if not phrase:
        return None
    escaped = re.escape(phrase).replace(r"\ ", r"\s+")
    if _DEVANAGARI.search(phrase):
        return re.compile(escaped)
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])")


def _mask_digits(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    return f"{digits[:2]}{'•' * max(0, len(digits) - 4)}{digits[-2:]}" if len(digits) > 4 else "•" * len(digits)


PHONE_RE = re.compile(r"(?<![\d+])(?:\+91[\s-]?|91[\s-]|0)?[6-9](?:[\s-]?\d){9}(?!\d)")
AADHAAR_RE = re.compile(r"(?<![\d])[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?![\d])")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _builtin(check: str, text: str, context: dict[str, Any]) -> str | None:
    """The matched evidence (safe to show) or None."""
    if check == "phone":
        found = [m.group(0) for m in PHONE_RE.finditer(text)]
        return ", ".join(_mask_digits(m) for m in found[:3]) or None
    if check == "aadhaar":
        found = [m.group(0) for m in AADHAAR_RE.finditer(text)]
        return ", ".join(_mask_digits(m) for m in found[:3]) or None
    if check == "email":
        found = EMAIL_RE.findall(text)
        return ", ".join(f"{e[:2]}…@{e.split('@', 1)[1]}" for e in found[:3]) or None
    if check == "all_caps":
        letters = _LATIN.findall(text)
        caps_words = [w for w in re.findall(r"\b[A-Z]{3,}\b", text) if w not in ("SBI", "CSP", "ESAF", "EKO", "AEPS", "PIN", "KYC", "ATM", "UPI", "DM", "IST", "NADIA")]
        upper = sum(1 for c in letters if c.isupper())
        if (len(letters) >= 12 and upper / len(letters) > 0.7) or len(caps_words) >= 3:
            return " ".join(caps_words[:5]) or text[:40]
        return None
    if check == "punctuation":
        found = re.findall(r"[!?]{3,}|[!?](?:\s*[!?]){2,}", text)
        many = text.count("!") > 3
        return (found[0] if found else "!" * text.count("!")) if (found or many) else None
    if check == "sbi_without_csp":
        low = text.lower()
        if re.search(r"\bsbi\b|एसबीआई|state bank", low) and not re.search(r"\bcsp\b|customer service point|ग्राहक सेवा केंद्र|सीएसपी|kiosk|कियोस्क|\bbc\b", low):
            return "SBI"
        return None
    if check == "language_mismatch":
        audience = AUDIENCE_ALIASES.get(str(context.get("audienceLanguage") or "").lower())
        if not audience:
            return None
        text_lang = detect_language(text)
        if not _language_ok(text_lang, audience):
            return f"text {LANGUAGE_NAMES[text_lang]}, audience {LANGUAGE_NAMES[audience]}"
        return None
    return None


def _clean_rule(rule: dict[str, Any]) -> dict[str, Any] | None:
    """A rule as the engine uses it, or None when it is malformed."""
    rid = str(rule.get("id") or "").strip()[:64]
    if not rid:
        return None
    base = DEFAULT_IDS.get(rid)
    out = dict(base) if base else {"id": rid, "category": "custom", "type": "phrases", "phrases": [], "label": rid, "message": ""}
    for key in EDITABLE_KEYS:
        if key in rule and rule[key] is not None:
            out[key] = rule[key]
    if out.get("type") not in ("phrases", "regex", "builtin"):
        return None
    if not base:
        out["type"] = "phrases"  # custom rules are phrase lists only (no user regex)
    out["severity"] = out.get("severity") if out.get("severity") in SEVERITIES else "warn"
    out["enabled"] = bool(out.get("enabled", True))
    out["label"] = str(out.get("label") or rid)[:120]
    out["message"] = str(out.get("message") or "")[:400]
    out["phrases"] = [str(p)[:120] for p in (out.get("phrases") or []) if str(p).strip()][:MAX_PHRASES]
    channels = [c for c in (out.get("channels") or []) if c in CHANNELS]
    out["channels"] = channels or None
    out["builtIn"] = base is not None
    return out


def effective_rules(saved: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Defaults with the workspace's overrides applied (same id), followed by its custom rules."""
    overrides: dict[str, dict[str, Any]] = {}
    custom: list[dict[str, Any]] = []
    for rule in (saved or [])[: len(DEFAULT_RULES) + MAX_CUSTOM_RULES]:
        if not isinstance(rule, dict) or not rule.get("id"):
            continue
        if rule["id"] in DEFAULT_IDS:
            overrides[rule["id"]] = rule
        else:
            custom.append(rule)
    out = [_clean_rule({**r, **overrides.get(r["id"], {})}) for r in DEFAULT_RULES]
    seen = set(DEFAULT_IDS)
    for rule in custom:
        cleaned = _clean_rule(rule)
        if cleaned and cleaned["id"] not in seen:
            seen.add(cleaned["id"])
            out.append(cleaned)
    return [r for r in out if r]


def check_content(text: str | None, context: dict[str, Any] | None = None, rules: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Findings for one text. ``context``: ``channel`` (public_reply | post | ad | message | email; default public_reply),
    ``audienceLanguage`` (hi | hinglish | en | hindi | english), ``rules`` (the workspace's saved rules)."""
    context = context or {}
    raw = str(text or "")[:MAX_TEXT]
    if not raw.strip():
        return []
    norm = _normalize(raw)
    channel = context.get("channel") if context.get("channel") in CHANNELS else "public_reply"
    findings: list[dict[str, Any]] = []
    for rule in rules if rules is not None else effective_rules(context.get("rules")):
        if not rule.get("enabled", True):
            continue
        if rule.get("channels") and channel not in rule["channels"]:
            continue
        match: str | None = None
        if rule["type"] == "phrases":
            for phrase in rule.get("phrases") or []:
                pattern = _phrase_regex(phrase)
                if pattern and (m := pattern.search(norm)):
                    match = m.group(0)
                    break
        elif rule["type"] == "regex":
            for pattern in rule.get("patterns") or DEFAULT_IDS.get(rule["id"], {}).get("patterns") or []:
                if m := re.search(pattern, norm, flags=re.IGNORECASE):
                    match = m.group(0)
                    break
        elif rule["type"] == "builtin":
            check = rule.get("check") or DEFAULT_IDS.get(rule["id"], {}).get("check")
            match = _builtin(str(check), raw, context)
        if match:
            findings.append({"ruleId": rule["id"], "label": rule["label"], "category": rule.get("category", "custom"), "severity": rule["severity"],
                             "message": rule["message"], "match": match[:80]})
    findings.sort(key=lambda f: (f["severity"] != "block", f["ruleId"]))
    return findings


def summarize(findings: list[dict[str, Any]]) -> dict[str, Any]:
    blocks = [f for f in findings if f["severity"] == "block"]
    return {"findings": findings, "blocked": bool(blocks), "blocks": len(blocks), "warnings": len(findings) - len(blocks)}


def evidence_rows(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"label": f"Compliance {'BLOCK' if f['severity'] == 'block' else 'warning'}: {f['label']}",
             "value": f"{f['message']} (found: {f['match']})", "source": SOURCE, "severity": f["severity"], "ruleId": f["ruleId"]}
            for f in findings]


# ------------------------------------------------------------------------------------ workspace + runner
def saved_rules(db: Session) -> list[dict[str, Any]]:
    """The workspace's rule entries as compliance_guard keeps them in its OWN knowledge base (seeded lazily from its old
    ``settings["rules"]``). The content check is compliance_guard's job, offered to the runner and the other agents as a
    service: they call it, they never read or change these entries themselves."""
    from sqlalchemy import select

    from app.core.tenancy import active_workspace
    from app.models import Agent as AgentRow

    from .knowledge import Knowledge, ensure_seeded
    from .registry import get_agent

    row = db.scalar(select(AgentRow).where(AgentRow.key == "compliance_guard"))
    saved = (row.settings or {}).get("rules") if row is not None else None
    workspace_id, agent = active_workspace(db), get_agent("compliance_guard")
    if not workspace_id or agent is None:
        return saved if isinstance(saved, list) else []
    ensure_seeded(db, workspace_id, agent, row.settings if row is not None else None)
    return [e["body"] for e in Knowledge.load(db, workspace_id, agent).entries(kind="rule")]


def workspace_rules(db: Session) -> list[dict[str, Any]]:
    """The active workspace's effective rules (the session is already bound to the workspace)."""
    return effective_rules(saved_rules(db))


def payload_text(tool: Tool, payload: dict[str, Any] | None) -> str:
    payload = payload or {}
    parts = []
    for field in tool.content_fields:
        value = payload.get(field)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(str(v) for v in value if isinstance(v, str))
    return "\n".join(p for p in parts if p.strip())


def check_payload(db: Session, tool: Tool, payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    text = payload_text(tool, payload)
    if not text:
        return []
    payload = payload or {}
    context = {"channel": tool.content_channel, "audienceLanguage": payload.get("audienceLanguage")}
    return check_content(text, context, workspace_rules(db))


def proposal_evidence(db: Session, tool: Tool, payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Evidence rows for a new proposal (blocks included, so a person sees what to fix before approving)."""
    if not tool.content_fields:
        return []
    return evidence_rows(check_payload(db, tool, payload))


class ComplianceBlocked(ToolError):
    def __init__(self, findings: list[dict[str, Any]]) -> None:
        blocks = [f for f in findings if f["severity"] == "block"]
        super().__init__("Blocked by the compliance guard: " + "; ".join(f"{f['label']} ({f['match']})" for f in blocks[:3]))
        self.findings = findings


def compliance_gate(db: Session, action: Any, tool: Tool | None, payload: dict[str, Any] | None) -> None:
    """Runner hook before executing an action: warnings → appended to the action's evidence; a block → ``ComplianceBlocked``."""
    if tool is None or not tool.content_fields:
        return
    findings = check_payload(db, tool, payload)
    if not findings:
        return
    existing = {(e.get("ruleId"), e.get("value")) for e in (action.evidence or []) if isinstance(e, dict)}
    fresh = [row for row in evidence_rows(findings) if (row["ruleId"], row["value"]) not in existing]
    if fresh:
        action.evidence = [*(action.evidence or []), *fresh]
    if any(f["severity"] == "block" for f in findings):
        raise ComplianceBlocked(findings)
