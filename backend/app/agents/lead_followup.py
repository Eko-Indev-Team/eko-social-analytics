"""``lead_followup`` — agent #1 of docs/AGENTS_PLAN.md (Team A, Phase 1). No AI: text comes from editable templates.

Every hour it reads the unified leads (Instagram ``leads`` + Meta lead-form ``ads_leads``, the same sets the Leads page
shows) created in the last ``lookbackDays`` days, with their qualification status (``app.services.qualification``,
unchanged) and this agent's own history (``agent_actions`` for the lead), and plans per lead:

* **missing details** (PIN / education / investment unknown) → a message asking for exactly those, in the lead's
  language (Hindi when the lead wrote in Devanagari, else ``defaultLanguage``). Instagram leads get a
  ``send_instagram_dm`` (approval always) only when DMs are possible (permission + a recipient id); everyone else gets an
  internal ``create_call_task`` with the same script;
* **SBI does not fit but ESAF could** (``esaf_pitch``) → the ESAF pitch template, same channel rule;
* **qualified** (``sbi_strong`` / ``esaf_strong``) → ``assign_lead`` to a caller (round-robin over ``settings.callers``)
  and ``mark_handover`` ("export ready");
* **reminders**: the same request again after 24 h and after 72 h without a reply, then it stops. A "reply" is the
  lead's missing details or qualification status changing (staff recorded an answer): that starts a new sequence for
  what is still missing (NADIA has no DM inbox, so a reply cannot be read directly);
* **waits 24 h after the Comment lead catcher's private reply** (one owner per contact, docs/AGENTS_PLAN.md §2b ⑥):
  an Instagram lead whose handle got a ``send_private_reply`` from ``lead_catcher`` in the last 24 h gets no message or
  call task from this agent until 24 h after that reply (hand-overs still go ahead). The link is the comment author's
  handle; Meta lead-form leads have no handle, so they cannot be linked and are not held;
* **stops for good** on ``not_qualified``, Instagram status ``lost``, or a rejected proposal whose reason says the lead
  is not interested.

Limits: ``max_leads_per_day`` distinct leads touched per IST day, quiet hours (no contact proposals inside the window),
and one open proposal per lead and kind (plus fingerprints per stage, deduped for ``dedupe_hours``).

AI (exception only, ``ai`` setting): routine messages are never AI-written. Only when a lead *did* answer but the rules
cannot read the answer (an education answer ``parse_education`` does not recognise, a PIN question answered without a
readable 6-digit PIN) does AI read those answers. Fields it reads confidently are taken out of the "please share" message;
when nothing is left to ask, the proposal becomes a call task asking staff to confirm and record what AI read (the
qualification rules and stored values are never changed by AI). Demo leads never go to AI.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select

from app.ai.safety import mask_pii
from app.models import AdsLead, AdsMetaAd, AgentAction, Campaign, Lead, TeamMember
from app.services.common import IST
from app.services.qualification import QUALIFIED_STATUSES, STATUS_LABELS

from . import tools_leads  # noqa: F401 — registers the lead tools
from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent
from .tools import in_quiet_hours
from .tools_leads import dm_connection, lead_href

CONTACT_KINDS = ("send_instagram_dm", "create_call_task")
OPEN_STATUSES = ("proposed", "approved", "modified", "executing")
NOT_INTERESTED = re.compile(r"not\s+interested|no\s+interest|रुचि\s+नहीं|interest\s+nahi|nahi\s+chahiye", re.I)
DEVANAGARI = re.compile(r"[ऀ-ॿ]")
MISSING_ORDER = ("pincode", "education", "investment")
REASON_TO_FIELD = {"pincode_unknown": "pincode", "education_unknown": "education", "investment_unknown": "investment"}

DEFAULT_TEMPLATES: dict[str, Any] = {
    "ask_missing": {
        "en": "Hi {name}, thank you for your interest in becoming an SBI Kiosk (CSP) partner with Eko. To check if you are eligible, "
              "please share {missing}.",
        "hi": "नमस्ते {name}, Eko के साथ SBI कियोस्क (CSP) पार्टनर बनने में रुचि दिखाने के लिए धन्यवाद। आपकी पात्रता जाँचने के लिए "
              "कृपया {missing} बताएं।",
    },
    "esaf_pitch": {
        "en": "Hi {name}, the SBI kiosk model may not fit right now, but ESAF Small Finance Bank's zero-investment banking "
              "correspondent model could. Would you like to know more?",
        "hi": "नमस्ते {name}, अभी SBI कियोस्क मॉडल आपके लिए सही नहीं बैठ रहा, लेकिन ESAF स्मॉल फाइनेंस बैंक का बिना निवेश वाला "
              "बैंकिंग कॉरेस्पॉन्डेंट मॉडल आपके लिए सही हो सकता है। क्या आप इसके बारे में और जानना चाहेंगे?",
    },
    "reminder_prefix": {"en": "Reminder: ", "hi": "याद दिला रहे हैं: "},
    "fields": {
        "en": {"pincode": "your area PIN code", "education": "your highest education", "investment": "whether you can invest the minimum amount"},
        "hi": {"pincode": "अपने इलाके का पिन कोड", "education": "अपनी सबसे ऊँची पढ़ाई", "investment": "क्या आप न्यूनतम राशि निवेश कर सकते हैं"},
    },
    "and": {"en": " and ", "hi": " और "},
    "name_fallback": {"en": "there", "hi": "जी"},
}
DEFAULT_SETTINGS: dict[str, Any] = {
    "templates": DEFAULT_TEMPLATES,
    "callers": [],            # team member ids, round-robin for hand-overs and call tasks
    "defaultLanguage": "hi",  # "hi" | "en" when the lead's own text gives no hint
    "lookbackDays": 30,       # leads created in this window are followed up
}

PRIVATE_REPLY_WAIT = timedelta(hours=24)

FIELD_LABELS_EN = {"pincode": "PIN code", "education": "education", "investment": "investment"}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


def _val(value: Any) -> Any:
    return getattr(value, "value", value)


def _lang(texts: list[Any], default: str) -> str:
    return "hi" if any(DEVANAGARI.search(str(t or "")) for t in texts) else (default if default in ("hi", "en") else "hi")


def merged_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    templates = {**DEFAULT_TEMPLATES}
    for name, value in (raw.get("templates") or {}).items():
        if isinstance(value, dict) and isinstance(templates.get(name), dict):
            templates[name] = {**templates[name], **value}
    return {**DEFAULT_SETTINGS, **{k: v for k, v in raw.items() if k != "templates"}, "templates": templates}


def render(template: str, **values: str) -> str:
    """``{placeholder}`` substitution that leaves unknown placeholders as they are (a typo never breaks a run)."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), template or "").strip()


_PIN_LABEL = re.compile(r"pin|पिन|postal|zip", re.I)
_PIN_VALUE = re.compile(r"(?<!\d)[1-9]\d{5}(?!\d)")
AI_MIN_CONFIDENCE = 0.7


def _unreadable(education_answer: str | None, education_ok: bool | None, pin_answer: str | None, pincode: str | None) -> dict[str, str]:
    """Answers the lead gave that the rules could not read (field → answer text, truncated)."""
    out: dict[str, str] = {}
    if education_answer and str(education_answer).strip() and education_ok is None:
        out["education"] = mask_pii(str(education_answer).strip())[:200]
    if not pincode and pin_answer and str(pin_answer).strip() and not _PIN_VALUE.search(str(pin_answer)):
        out["pincode"] = mask_pii(str(pin_answer).strip())[:200]
    return out


def _pin_answer(answers: dict[str, Any] | None) -> str | None:
    return next((str(v) for k, v in (answers or {}).items() if _PIN_LABEL.search(str(k)) and str(v or "").strip()), None)


class LeadFollowup(Agent):
    key = "lead_followup"
    title = "Lead follow-up"
    description = ("Every lead: asks for missing details (PIN, education, investment) in the lead's language, pitches ESAF when SBI "
                   "does not fit, hands qualified leads to a caller and marks them export ready, and reminds after 24 h and 72 h.")
    required_sources = ()
    optional_sources = ("instagram_dm", "smtp")
    tools = ("create_call_task", "send_instagram_dm", "assign_lead", "mark_handover")
    default_schedule = "every 1h"
    default_limits = {"max_actions_per_run": 40, "daily_action_cap": 200, "max_leads_per_day": 50, "dedupe_hours": 168,
                      "action_ttl_hours": 48, "quiet_hours": {"start": "21:00", "end": "09:00"}}
    default_settings = {**{k: v for k, v in DEFAULT_SETTINGS.items() if k != "templates"}, "ai": True}
    knowledge_settings_keys = ("templates",)
    implemented = True
    ai_capable = True
    trigger_label = "New lead + hourly"
    minutes_saved_per_action = 4.0

    # ------------------------------------------------------------------------------------------------ collect
    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """The message wording ({en, hi} per template). Qualification rules stay in their service
        (docs/LEAD_QUALIFICATION.md); callers, language and look-back stay in settings."""
        templates = merged_settings(saved_settings)["templates"]
        return [{"kind": "template", "key": f"template.{name}", "body": templates[name]} for name in DEFAULT_TEMPLATES]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        settings = merged_settings(ctx.agent.settings if ctx.agent is not None else None)
        settings["templates"] = merged_settings({"templates": for_agent(ctx, self).bodies("template.")})["templates"]
        notes: list[str] = []
        since = now - timedelta(days=float(settings.get("lookbackDays") or 30))
        default_lang = settings.get("defaultLanguage") or "hi"

        # This agent's own history per lead (target_type "lead", target_id = unified key).
        history: dict[str, list[AgentAction]] = defaultdict(list)
        for a in db.scalars(select(AgentAction).where(AgentAction.agent_key == self.key, AgentAction.target_type == "lead")
                            .order_by(AgentAction.created_at)):
            history[a.target_id].append(a)

        leads: list[dict[str, Any]] = []
        campaigns = {c.id: c.name for c in db.scalars(select(Campaign))}
        for lead in db.scalars(select(Lead).where(or_(Lead.created_at >= since, Lead.id.in_([k[3:] for k in history if k.startswith("ig:")])))):
            leads.append({
                "key": f"ig:{lead.id}", "platform": "instagram", "name": lead.name, "handle": lead.handle, "source": _val(lead.source),
                "status": _val(lead.status), "qualification": lead.qualification_status, "pincode": lead.pincode,
                "pincodeMatch": lead.pincode_match, "educationOk": lead.education_ok, "canInvest": lead.can_invest, "esaf": lead.esaf_response,
                "createdAt": _iso(lead.created_at), "updatedAt": _iso(lead.updated_at), "lastContactLabel": lead.last_contact_label,
                "phoneMasked": lead.phone_masked, "campaign": campaigns.get(lead.campaign_id),
                "recipientId": None,  # NADIA stores no Instagram-scoped user id for leads yet (see notes)
                "language": _lang([lead.first_message, lead.name], default_lang), "isDemo": bool(lead.is_demo),
                "unreadable": _unreadable(lead.education_answer, lead.education_ok, None, lead.pincode),
            })
        shown_ads = {a.ad_id: a for a in db.scalars(select(AdsMetaAd))}
        from app.services.ads.queries import mask_phone

        for lead in db.scalars(select(AdsLead).where(AdsLead.ad_id.is_not(None))):
            ad = shown_ads.get(lead.ad_id or "")
            created = _dt(lead.created_time)
            key = f"ad:{lead.meta_lead_id}"
            if ad is None or ((created is None or created < since) and key not in history):
                continue
            leads.append({
                "key": key, "platform": lead.platform or "facebook", "name": None, "handle": None, "source": "lead_form", "status": None,
                "qualification": lead.qualification_status, "pincode": lead.submitted_pincode, "pincodeMatch": lead.pincode_match,
                "educationOk": lead.education_ok, "canInvest": lead.can_invest, "esaf": lead.esaf_response,
                "createdAt": _iso(created) or lead.created_time, "updatedAt": None, "lastContactLabel": None,
                "phoneMasked": mask_phone(lead.phone), "campaign": ad.campaign_name, "recipientId": None,
                "language": _lang(list((lead.answers or {}).values()), default_lang), "isDemo": False,
                "unreadable": _unreadable(lead.education_answer, lead.education_ok, _pin_answer(lead.answers), lead.submitted_pincode),
            })

        # Private replies the Comment lead catcher sent in the last 24 h, by the comment author's handle (lowercase, no @).
        replied: dict[str, str] = {}
        for executed, payload in db.execute(select(AgentAction.executed_at, AgentAction.payload).where(
                AgentAction.agent_key == "lead_catcher", AgentAction.kind == "send_private_reply", AgentAction.status == "done",
                AgentAction.executed_at >= now - PRIVATE_REPLY_WAIT)):
            author = str(((payload or {}).get("originalComment") or {}).get("author") or "").strip().lstrip("@").lower()
            if author and executed is not None and (author not in replied or replied[author] < executed.isoformat()):
                replied[author] = executed.isoformat()

        for item in leads:
            handle = str(item.get("handle") or "").strip().lstrip("@").lower()
            item["privateReplyAt"] = replied.get(handle) if item["key"].startswith("ig:") and handle else None
            acts = history.get(item["key"], [])
            item["history"] = [{
                "kind": a.kind, "status": a.status, "seq": (a.payload or {}).get("seq"), "stage": (a.payload or {}).get("stage"),
                "createdAt": _iso(a.created_at), "executedAt": _iso(a.executed_at),
                "assigneeId": ((a.final_payload or a.payload) or {}).get("assigneeId"),
                "rejectReason": (a.result or {}).get("reason") if a.status == "rejected" and isinstance(a.result, dict) else None,
            } for a in acts]

        # Callers (active members only, in the configured order) and how many hand-overs were assigned so far.
        members = {m.id: m for m in db.scalars(select(TeamMember))}
        callers = [{"id": mid, "name": members[mid].name} for mid in settings.get("callers") or []
                   if mid in members and _val(members[mid].status) == "active"]
        if not callers:
            notes.append("No callers configured (settings.callers): qualified leads are marked export ready but not assigned.")
        assign_count = sum(1 for acts in history.values() for a in acts if a.kind == "assign_lead" and a.status in ("done", *OPEN_STATUSES))

        dm_ready = dm_connection(ctx) is not None
        if not dm_ready:
            notes.append("Instagram DMs not configured (no connected account with instagram_manage_messages): Instagram leads get call tasks.")
        else:
            notes.append("NADIA stores no Instagram-scoped recipient id for leads yet, so DMs cannot be addressed: call tasks are used.")

        day_start = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
        touched_today = sorted({a.target_id for acts in history.values() for a in acts if a.created_at and a.created_at >= day_start})
        if not leads:
            notes.append(f"No leads created in the last {settings.get('lookbackDays')} days.")
        leads.sort(key=lambda i: i.get("createdAt") or "", reverse=True)
        return {"observedAt": now.isoformat(), "leads": leads, "callers": callers, "assignCount": assign_count, "dmReady": dm_ready,
                "quietNow": in_quiet_hours(ctx.limits, now), "leadsTouchedToday": touched_today,
                "maxLeadsPerDay": int((ctx.limits or {}).get("max_leads_per_day") or 0),
                "settings": {"templates": settings["templates"], "defaultLanguage": settings.get("defaultLanguage")}, "notes": notes}

    # --------------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        templates = merged_settings({"templates": (snapshot.get("settings") or {}).get("templates") or {}})["templates"]
        callers = snapshot.get("callers") or []
        rr = int(snapshot.get("assignCount") or 0)
        touched = set(snapshot.get("leadsTouchedToday") or [])
        cap = int(snapshot.get("maxLeadsPerDay") or 0)
        quiet = bool(snapshot.get("quietNow"))
        out: list[ProposedAction] = []

        for lead in snapshot.get("leads") or []:
            key = lead["key"]
            hist = lead.get("history") or []
            if lead.get("qualification") == "not_qualified" or lead.get("status") == "lost":
                continue
            if any(h["status"] == "rejected" and NOT_INTERESTED.search(h.get("rejectReason") or "") for h in hist):
                continue
            if cap and key not in touched and len(touched) >= cap:
                continue
            open_kinds = {h["kind"] for h in hist if h["status"] in OPEN_STATUSES}
            proposals = self._plan_lead(lead, hist, open_kinds, templates, callers, rr, now, quiet, bool(snapshot.get("dmReady")))
            replied_at = _dt(lead.get("privateReplyAt"))
            if replied_at is not None and now - replied_at < PRIVATE_REPLY_WAIT:
                # The Comment lead catcher just wrote to this person: no second message from us within 24 h.
                proposals = [p for p in proposals if p.kind not in CONTACT_KINDS]
            if proposals:
                if any(p.kind == "assign_lead" for p in proposals):
                    rr += 1
                touched.add(key)
                out.extend(proposals)
        return out

    def _plan_lead(self, lead: dict[str, Any], hist: list[dict[str, Any]], open_kinds: set[str], templates: dict[str, Any],
                   callers: list[dict[str, Any]], rr: int, now: datetime, quiet: bool, dm_ready: bool) -> list[ProposedAction]:
        key, status = lead["key"], lead.get("qualification")
        src = "leads" if key.startswith("ig:") else "ads_leads"
        label = f"@{lead['handle']}" if lead.get("handle") else (lead.get("name") or key)
        reasons = self._reasons(lead)
        contacts = [h for h in hist if h["kind"] in CONTACT_KINDS and h["status"] == "done"]
        last_contact = max((h["executedAt"] for h in contacts if h.get("executedAt")), default=None)
        base_evidence = [
            _ev("Lead", label if key.startswith("ig:") else key, src), _ev("Platform", lead.get("platform"), src),
            _ev("Phone", lead.get("phoneMasked") or "—", src), _ev("PIN code", lead.get("pincode") or "—", src),
            _ev("Created", lead.get("createdAt") or "—", src),
            _ev("Qualification", STATUS_LABELS.get(status or "", status or "not checked yet"), "app.services.qualification"),
            _ev("Reasons", ", ".join(reasons) or "—", "app.services.qualification"),
            _ev("Last contact", last_contact or lead.get("lastContactLabel") or "never", "agent_actions" if last_contact else src),
        ]
        common = {"leadKey": key, "leadLabel": label, "href": lead_href(key), "fixLabel": "Open lead", "platform": lead.get("platform"),
                  "agentTitle": self.title}
        out: list[ProposedAction] = []

        # Qualified → assign to a caller + export ready.
        if status in QUALIFIED_STATUSES:
            track = "SBI" if status == "sbi_strong" else "ESAF"
            assigned = any(h["kind"] == "assign_lead" and h["status"] in ("done", *OPEN_STATUSES) for h in hist)
            rejected_assign = any(h["kind"] == "assign_lead" and h["status"] == "rejected" for h in hist)
            if callers and not assigned and not rejected_assign and "assign_lead" not in open_kinds:
                caller = callers[rr % len(callers)]
                out.append(ProposedAction(
                    kind="assign_lead", fingerprint=f"lf:{key}:assign", target_type="lead", target_id=key, risk="low", confidence=0.9,
                    rationale=f"The lead is {STATUS_LABELS[status]}; it goes to the next caller in the round-robin ({caller['name']}).",
                    evidence=[*base_evidence, _ev("Caller (round-robin)", caller["name"], "agents.settings.callers")],
                    payload={**common, "seq": "assign", "assigneeId": caller["id"], "assigneeName": caller["name"],
                             "title": f"Hand-over call: {label} ({track})",
                             "body": f"{label} is strongly qualified for {track}. Call them, confirm the details and complete the hand-over."},
                ))
            handed = any(h["kind"] == "mark_handover" and h["status"] in ("done", "rejected", *OPEN_STATUSES) for h in hist)
            if not handed:
                out.append(ProposedAction(
                    kind="mark_handover", fingerprint=f"lf:{key}:handover", target_type="lead", target_id=key, risk="low", confidence=0.95,
                    rationale=f"The lead is {STATUS_LABELS[status]}: mark it export ready for the {track} hand-over.",
                    evidence=base_evidence,
                    payload={**common, "seq": "handover", "qualification": status, "title": f"Export ready: {label} ({track})"},
                ))
            return out

        # Missing details or ESAF pitch → a message (DM when possible, else an internal call task).
        if status == "esaf_pitch":
            seq, missing = "esaf", []
        elif status in (None, "needs_info"):
            missing = [f for f in MISSING_ORDER if f in {REASON_TO_FIELD[r] for r in reasons if r in REASON_TO_FIELD}]
            if not missing:
                return out
            seq = "ask:" + "+".join(missing)
        else:
            return out
        if quiet or any(k in open_kinds for k in CONTACT_KINDS):
            return out
        if any(h["kind"] in CONTACT_KINDS and h["status"] == "rejected" and h.get("seq") == seq for h in hist):
            return out
        done = sorted((h for h in contacts if h.get("seq") == seq and h.get("executedAt")), key=lambda h: h["executedAt"])
        first, last = (_dt(done[0]["executedAt"]), _dt(done[-1]["executedAt"])) if done else (None, None)
        if len(done) >= 3:
            return out
        if len(done) == 0:
            stage = "first"
        elif len(done) == 1 and last and now - last >= timedelta(hours=24):
            stage = "reminder_24h"
        elif len(done) == 2 and first and now - first >= timedelta(hours=72):
            stage = "reminder_72h"
        else:
            return out

        lang = lead.get("language") if lead.get("language") in ("hi", "en") else "hi"
        name = (lead.get("name") or "").split(" ")[0] if key.startswith("ig:") and lead.get("name") else templates["name_fallback"][lang]
        def ask_text(fields: list[str]) -> str:
            parts = [templates["fields"][lang].get(f, f) for f in fields]
            joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + templates["and"][lang] + parts[-1]
            body = render(templates["ask_missing"][lang], name=name, missing=joined)
            return body if stage == "first" else templates["reminder_prefix"][lang] + body

        if seq == "esaf":
            text = render(templates["esaf_pitch"][lang], name=name)
            topic = "ESAF pitch"
            if stage != "first":
                text = templates["reminder_prefix"][lang] + text
        else:
            text = ask_text(missing)
            topic = "ask for " + ", ".join(FIELD_LABELS_EN[f] for f in missing)
        use_dm = key.startswith("ig:") and dm_ready and bool(lead.get("recipientId"))
        stage_label = {"first": "", "reminder_24h": " (24 h reminder)", "reminder_72h": " (72 h reminder)"}[stage]
        evidence = [*base_evidence, _ev("Missing", ", ".join(FIELD_LABELS_EN[f] for f in missing) or "—", "app.services.qualification"),
                    _ev("Contacts so far", len(done), "agent_actions"), _ev("Language", lang, src)]
        why = (f"{STATUS_LABELS.get(status or '', 'Not checked yet')}: " +
               ("SBI does not fit but ESAF could, so pitch ESAF." if seq == "esaf" else f"{', '.join(FIELD_LABELS_EN[f] for f in missing)} unknown.") +
               ("" if stage == "first" else f" No reply since the last contact ({done[-1]['executedAt']})."))
        payload = {**common, "seq": seq, "stage": stage, "language": lang, "missing": missing, "channel": "instagram_dm" if use_dm else "call_task"}
        if use_dm:
            out.append(ProposedAction(
                kind="send_instagram_dm", fingerprint=f"lf:{key}:{seq}:{stage}", target_type="lead", target_id=key, risk="medium", confidence=0.85,
                rationale=why + " Sent as an Instagram DM after approval.", evidence=evidence,
                # threadKey: this lead's DM conversation is Lead follow-up's (DM Responder leaves it alone, runner claim).
                payload={**payload, "recipientId": lead.get("recipientId"), "threadKey": f"instagram:{lead.get('recipientId')}",
                         "title": f"DM {label}: {topic}{stage_label}", "body": text},
            ))
        else:
            assignee = callers[0] if callers else None
            out.append(ProposedAction(
                kind="create_call_task", fingerprint=f"lf:{key}:{seq}:{stage}", target_type="lead", target_id=key, risk="low", confidence=0.85,
                rationale=why + (" No Instagram DM channel for this lead, so a call task for the team." if key.startswith("ig:")
                                 else " Lead-form leads are reached by phone, so a call task for the team."),
                evidence=evidence,
                payload={**payload, "assigneeId": assignee["id"] if assignee else None, "assigneeName": assignee["name"] if assignee else None,
                         "title": f"Call {label}: {topic}{stage_label}", "body": text},
            ))
        unreadable = {f: t for f, t in (lead.get("unreadable") or {}).items() if f in missing}
        if unreadable and out:
            out[-1].ai_request = {"reason": ", ".join(f"{FIELD_LABELS_EN[f]} answer unreadable by rules" for f in unreadable),
                                  "answers": unreadable, "missing": missing, "askText": ask_text, "label": label, "demo": bool(lead.get("isDemo")),
                                  "callers": callers}
        return out

    # ------------------------------------------------------------------------------------------ AI fallback
    def ai_assist(self, ai: Any, p: ProposedAction, snapshot: dict[str, Any]) -> None:
        from app.ai.prompts import AGENT_SYSTEMS
        from app.ai.schemas import LeadFields

        req = p.ai_request or {}
        out, model = ai.ask(system=AGENT_SYSTEMS["lead_fields"], schema=LeadFields, demo=req.get("demo", False),
                            payload={"unreadableAnswers": req["answers"]})
        if out is None or out.confidence < AI_MIN_CONFIDENCE:
            if out is not None:
                ai.note("AI was not confident reading a lead's answers, used template")
            return
        read: dict[str, str] = {}
        if "pincode" in req["answers"] and out.pincode:
            read["pincode"] = out.pincode
        if "education" in req["answers"] and out.educationAtLeast12th is not None:
            read["education"] = f"{out.educationLevel or '?'} ({'12th or higher' if out.educationAtLeast12th else 'below 12th'})"
        if not read:
            return
        p.ai_model = model
        evidence = [_ev(f"AI read {FIELD_LABELS_EN[f]}", v, f"agent ai · {model} (from the lead's own answer)") for f, v in read.items()]
        p.evidence = [*(p.evidence or []), *evidence]
        remaining = [f for f in req["missing"] if f not in read]
        if remaining:
            p.payload = {**p.payload, "missing": remaining, "body": req["askText"](remaining), "aiRead": read}
            p.rationale += f" AI read {', '.join(FIELD_LABELS_EN[f] for f in read)} from the lead's answer, so only the rest is asked."
            return
        assignee = (req.get("callers") or [None])[0]
        details = "; ".join(f"{FIELD_LABELS_EN[f]}: {v}" for f, v in read.items())
        p.kind = "create_call_task"
        p.rationale = (f"The lead answered, but the rules could not read it ({req['reason']}). AI read it as {details}. "
                       "A person should confirm this on a call and record it; NADIA does not change the lead's qualification itself.")
        p.payload = {**p.payload, "channel": "call_task", "aiRead": read, "assigneeId": assignee["id"] if assignee else None,
                     "assigneeName": assignee["name"] if assignee else None, "title": f"Confirm details: {req['label']}",
                     "body": f"AI read the lead's own answers as {details}. Please confirm with the lead and record the details on the lead."}
        p.payload.pop("recipientId", None)

    @staticmethod
    def _reasons(lead: dict[str, Any]) -> list[str]:
        from app.services.qualification import sbi_reasons

        return sbi_reasons(lead.get("pincodeMatch"), lead.get("educationOk"), lead.get("canInvest"))

    # -------------------------------------------------------------------------------------------- golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-02T06:00:00+00:00"
        base = {"observedAt": now, "callers": [{"id": "tm_eval", "name": "Caller"}], "assignCount": 0, "dmReady": False, "quietNow": False,
                "leadsTouchedToday": [], "maxLeadsPerDay": 50, "settings": {"templates": {}}}
        lead = {"key": "ad:eval1", "platform": "facebook", "qualification": "needs_info", "pincodeMatch": True, "educationOk": None,
                "canInvest": True, "language": "en", "history": []}
        return [
            {"name": "no leads, no actions", "input": {**base, "leads": []}, "expected": {"maxActions": 0}},
            {"name": "missing education → call task", "input": {**base, "leads": [lead]},
             "expected": {"fingerprints": ["lf:ad:eval1:ask:education:first"], "kinds": ["create_call_task"]}},
            {"name": "qualified → assign + handover", "input": {**base, "leads": [{**lead, "qualification": "sbi_strong", "educationOk": True}]},
             "expected": {"fingerprints": ["lf:ad:eval1:assign", "lf:ad:eval1:handover"]}},
            {"name": "not qualified stops", "input": {**base, "leads": [{**lead, "qualification": "not_qualified"}]}, "expected": {"maxActions": 0}},
            {"name": "quiet hours hold messages", "input": {**base, "quietNow": True, "leads": [lead]}, "expected": {"maxActions": 0}},
            {"name": "waits 24 h after the lead catcher's private reply",
             "input": {**base, "leads": [{**lead, "key": "ig:eval2", "platform": "instagram", "handle": "eval",
                                          "privateReplyAt": "2026-12-02T01:00:00+00:00"}]},
             "expected": {"maxActions": 0}},
            {"name": "after 24 h the follow-up goes ahead",
             "input": {**base, "leads": [{**lead, "key": "ig:eval2", "platform": "instagram", "handle": "eval",
                                          "privateReplyAt": "2026-12-01T05:00:00+00:00"}]},
             "expected": {"fingerprints": ["lf:ig:eval2:ask:education:first"]}},
        ]
