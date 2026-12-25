"""``creative_studio`` — agent #5 of docs/AGENTS_PLAN.md. Weekly, and after an ads sync in which ``ads_watchdog``
flagged ad fatigue.

For every campaign that is active, scheduled or a draft and has an Ad Studio draft, it proposes ad-copy variants
(``add_draft_variant``, low risk: the variant is stored on the draft, nothing is published) from an **editable template
library** in the agent's settings (``templates``: angle × language, with ``{district}`` / ``{state}`` placeholders).
The default library is Hindi + English, built from Ad Studio's approved locked captions and default bullets. Every
variant must pass the Ad Studio guardrails (approved CTAs, no eligibility wording) — templates that do not are skipped
and reported in ``notes``.

Learning: each past ad's caption (``ads_creatives``) is tagged with the angles it uses (the same text checks as the
Experiments report: money/earnings, SBI, investment, plus women/community and local language), and the Performance
report's results per ad give a cost per lead per angle. Angles that cost less get a higher weight; the cheapest angle
with at least ``minResultsForAngle`` leads is the "winner". Proposals are ordered by that weight. No data → equal
weights (the snapshot says so).

AI (exception only, ``ai`` setting): only when *every* template for a draft's language fails the guardrails or a blocking
``compliance_guard`` rule. Then AI writes 2–3 variants; each must pass the same guardrails and compliance rules (failures
are dropped). The first passing variant is proposed (the others are attached as alternatives); when none passes, or AI is
off / limited / failing, a task asks the team to fix the template library.

Post captions (since 2026-12-25, docs/AGENTS_PLAN.md §2b phase 3 — moved here from the Content scheduler): the Content
scheduler publishes the posts that wait for a caption (``waitingForCaption`` in its latest run). For each, this agent
proposes ``write_post_caption`` (always needs approval; nothing is posted): an Instagram caption from its ``caption.*``
templates (rotated, only templates that pass the blocking compliance rules), or, for a Facebook repost of an Instagram
item, the ``repost.template`` wording around the original caption. When no template fits, AI (``ai`` setting) drafts the
caption, checked by the same compliance rules; otherwise a task asks the team to fix the caption library. The caption
templates and the repost wording are this agent's own knowledge, seeded once from what the Content scheduler had saved.
"""

from __future__ import annotations

import re
import statistics
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.models import AdsStudioDraft, AgentAction, Campaign
from app.services.ads import records
from app.services.ads.reports import experiments, performance
from app.services.ads.studio import rules
from app.services.common import IST

from . import tools_ads  # noqa: F401  (registers add_draft_variant)
from . import tools_content  # noqa: F401  (registers write_post_caption)
from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent

ANGLES = ("earnings", "trust_sbi", "zero_investment_esaf", "community_women", "local_language")
ANGLE_LABELS = {"earnings": "Earnings", "trust_sbi": "Trust / SBI brand", "zero_investment_esaf": "Zero-investment ESAF",
                "community_women": "Community / women", "local_language": "Local language"}
LANGUAGES = ("hindi", "english")

# Seeded from Ad Studio's locked captions (rules.LOCKED_CAPTIONS) and default bullets; CTAs are the approved Hindi phrases.
DEFAULT_TEMPLATES: list[dict[str, Any]] = [
    {"id": "earn-hi", "angle": "earnings", "language": "hindi", "headline": "SBI Kiosk Operator बनने का अवसर",
     "primaryText": "अपने इलाके में बैंकिंग सेवाओं से जुड़ें और स्थिर मासिक आय का अवसर पाएं।", "description": "स्थिर मासिक आय का अवसर",
     "ctaText": "आज ही आवेदन करें"},
    {"id": "earn-en", "angle": "earnings", "language": "english", "headline": "Earn a steady local income",
     "primaryText": "Become an SBI Kiosk Operator and build a steady monthly income serving people in your own area.",
     "description": "Steady monthly income", "ctaText": "आज ही आवेदन करें"},
    {"id": "sbi-hi", "angle": "trust_sbi", "language": "hindi", "headline": "SBI के साथ सीधा जुड़ाव",
     "primaryText": "अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं। SBI Kiosk Operator बनने का अवसर जानें।",
     "description": "SBI Kiosk Operator बनने का अवसर जानें", "ctaText": "अभी आवेदन करें"},
    {"id": "sbi-en", "angle": "trust_sbi", "language": "english", "headline": "Work with the trusted SBI name",
     "primaryText": "Run an SBI Customer Service Point in your area and bring trusted banking to your neighbours.",
     "description": "Training and support included", "ctaText": "अभी जानकारी प्राप्त करें"},
    {"id": "esaf-hi", "angle": "zero_investment_esaf", "language": "hindi", "headline": "बिना निवेश के बैंकिंग सेवा",
     "primaryText": "12वीं पास हैं? ESAF बैंक के साथ बिना निवेश के अपने इलाके में बैंकिंग सेवाएं दें।",
     "description": "प्रशिक्षण एवं सहयोग उपलब्ध", "ctaText": "अभी जानकारी प्राप्त करें"},
    {"id": "esaf-en", "angle": "zero_investment_esaf", "language": "english", "headline": "Start with no investment",
     "primaryText": "12th pass? Offer ESAF Bank banking services in your area with no investment.",
     "description": "Training and support included", "ctaText": "अभी जानकारी प्राप्त करें"},
    {"id": "women-hi", "angle": "community_women", "language": "hindi", "headline": "अपने इलाके में नई पहचान बनाएं",
     "primaryText": "महिलाओं के लिए सम्मानजनक काम: अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं।",
     "description": "अपने क्षेत्र में सम्मानजनक कार्य", "ctaText": "आज ही शुरुआत करें"},
    {"id": "women-en", "angle": "community_women", "language": "english", "headline": "A respected role in your community",
     "primaryText": "Women and community leaders: bring banking services to your neighbours as an SBI Kiosk Operator.",
     "description": "Respected work close to home", "ctaText": "आज ही शुरुआत करें"},
    {"id": "local-hi", "angle": "local_language", "language": "hindi", "headline": "{district} में बैंकिंग सेवा केंद्र",
     "primaryText": "{district} में अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं। SBI Kiosk Operator बनने का अवसर जानें।",
     "description": "अपने इलाके में बैंकिंग सेवाएं", "ctaText": "आज ही आवेदन करें"},
    {"id": "local-en", "angle": "local_language", "language": "english", "headline": "Banking for {district}",
     "primaryText": "Bring SBI banking services to {district}: become a Kiosk Operator in your own area.",
     "description": "Your area, your kiosk", "ctaText": "अभी आवेदन करें"},
]
DEFAULT_SETTINGS: dict[str, Any] = {"variantsPerDraft": 2, "minResultsForAngle": 10, "maxDrafts": 10, "templates": DEFAULT_TEMPLATES}
PLACEHOLDERS = ("district", "state")
# Post captions (moved from the Content scheduler). Defaults = the scheduler's former defaults.
from .content_scheduler import DEFAULT_SETTINGS as _SCHEDULER_DEFAULTS  # noqa: E402

DEFAULT_REPOST_TEMPLATE: str = _SCHEDULER_DEFAULTS["repostTemplate"]
DEFAULT_CAPTION_TEMPLATES: list[dict[str, Any]] = [dict(t) for t in _SCHEDULER_DEFAULTS["captionTemplates"]]
CAPTION_OPEN = ("proposed", "approved", "modified", "executing", "done")
_CAPTION_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def fill_caption(template: str, values: dict[str, Any]) -> str:
    """``{placeholder}`` substitution that leaves unknown placeholders as they are."""
    return _CAPTION_PLACEHOLDER_RE.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template or "").strip()


def caption_blocks(text: str, rules: list[dict[str, Any]] | None) -> list[str]:
    from .compliance_rules import check_content, effective_rules

    return [f["label"] for f in check_content(text, {"channel": "post"}, effective_rules(rules)) if f["severity"] == "block"]

_WOMEN_RE = re.compile(r"महिला|women|woman|पहचान|community|समुदाय|सम्मान", re.I)
_ESAF_RE = re.compile(r"esaf|बिना निवेश|zero investment|no investment|निवेश के बिना", re.I)
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")


def compliance_blocks(t: dict[str, Any], rules: list[dict[str, Any]] | None) -> list[str]:
    from .compliance_rules import check_content, effective_rules

    text = "\n".join(str(t.get(k) or "") for k in ("headline", "primaryText", "description"))
    return [f["label"] for f in check_content(text, {"channel": "ad"}, effective_rules(rules)) if f["severity"] == "block"]


def angles_of(text: str) -> list[str]:
    """The angles a caption uses (reuses the Experiments report's text checks where they exist)."""
    found = []
    if experiments._MONEY_RE.search(text):
        found.append("earnings")
    if experiments._SBI_RE.search(text):
        found.append("trust_sbi")
    if _ESAF_RE.search(text):
        found.append("zero_investment_esaf")
    if _WOMEN_RE.search(text):
        found.append("community_women")
    if "Punjabi" in experiments._language(text):
        found.append("local_language")
    return found


def clean_templates(raw: Any) -> list[dict[str, Any]]:
    out = []
    for i, t in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(t, dict) or t.get("angle") not in ANGLES or t.get("language") not in LANGUAGES:
            continue
        if t.get("enabled") is False:
            continue
        out.append({"id": str(t.get("id") or f"tpl-{i + 1}")[:40], "angle": t["angle"], "language": t["language"],
                    **{k: " ".join(str(t.get(k) or "").split()) for k in ("headline", "primaryText", "description", "ctaText")}})
    return out


def effective_settings(row: dict[str, Any] | None) -> dict[str, Any]:
    out = {**DEFAULT_SETTINGS}
    for key in ("variantsPerDraft", "minResultsForAngle", "maxDrafts"):
        try:
            out[key] = float((row or {}).get(key, out[key]))
        except (TypeError, ValueError):
            pass
    if isinstance((row or {}).get("templates"), list):
        out["templates"] = row["templates"]
    return out


def template_problems(t: dict[str, Any]) -> list[str]:
    """Guardrail check of one template (approved CTA, no banned wording, known placeholders, required fields)."""
    problems = []
    if not t.get("headline") or not t.get("primaryText"):
        problems.append("needs a headline and a primary text")
    unknown = {p for f in ("headline", "primaryText", "description") for p in _PLACEHOLDER_RE.findall(t.get(f) or "")} - set(PLACEHOLDERS)
    if unknown:
        problems.append("unknown placeholder(s): " + ", ".join(sorted("{" + u + "}" for u in unknown)))
    report = rules.check_copy({"headline_line1": t.get("headline"), "primary_text": t.get("primaryText"), "description": t.get("description"),
                               "cta_text": t.get("ctaText")})
    problems += report.violations
    return problems


def _fill(text: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), text or "")


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


class CreativeStudio(Agent):
    key = "creative_studio"
    title = "Creative studio"
    description = ("Ad copy variants per angle and language from an editable template library, inside the Ad Studio guardrails, "
                   "and the captions of organic posts (Instagram, Facebook reposts) for the Content scheduler. Learns from past "
                   "results which angle wins and proposes A/B variants for live and planned campaigns.")
    required_sources = ()
    optional_sources = ("meta_ads",)
    # create_task: a team task when no draft can take a variant, or no caption template fits a waiting post.
    tools = ("add_draft_variant", "write_post_caption", "create_task")
    default_schedule = "weekly thu 10:00"
    default_limits = {"max_actions_per_run": 20, "dedupe_hours": 24 * 7}
    default_settings = {**{k: v for k, v in DEFAULT_SETTINGS.items() if k != "templates"}, "ai": True}
    knowledge_settings_keys = ("templates",)
    implemented = True
    ai_capable = True
    trigger_label = "Weekly + on ad fatigue + when posts wait for captions"
    minutes_saved_per_action = 10.0

    # ------------------------------------------------------------------------------------------------ collect
    def seed_inputs(self, db: Any, workspace_id: str, saved_settings: dict[str, Any]) -> dict[str, Any]:
        """One-time copy of the Content scheduler's saved caption settings (the captions moved here on 2026-12-25). When
        the workspace already has caption entries (moved by the migration), the caption defaults are not added again."""
        from app.models import Agent as AgentRow, AgentKnowledge

        scheduler = db.scalar(select(AgentRow.settings).where(AgentRow.workspace_id == workspace_id, AgentRow.key == "content_scheduler"))
        scheduler = scheduler if isinstance(scheduler, dict) else {}
        has_captions = db.scalar(select(AgentKnowledge.id).where(
            AgentKnowledge.workspace_id == workspace_id, AgentKnowledge.owner_agent_key.in_((self.key, "content_scheduler")),
            AgentKnowledge.key.like("caption.%")).limit(1)) is not None
        return {**saved_settings, "repostTemplate": scheduler.get("repostTemplate"), "captionTemplates": scheduler.get("captionTemplates"),
                "captionsSeeded": has_captions}

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """One ``template.<id>`` entry per ad copy template (angle, language, headline, text, description, CTA), in order;
        then the post captions: ``repost.template`` and one ``caption.<key>`` per caption template."""
        out = [{"kind": "template", "key": f"template.{t.get('id') or f'tpl-{i + 1}'}", "body": dict(t)}
               for i, t in enumerate(effective_settings(saved_settings)["templates"]) if isinstance(t, dict)]
        out.append({"kind": "template", "key": "repost.template",
                    "body": {"text": str(saved_settings.get("repostTemplate") or DEFAULT_REPOST_TEMPLATE)}})
        if not saved_settings.get("captionsSeeded"):
            library = saved_settings.get("captionTemplates") if isinstance(saved_settings.get("captionTemplates"), list) else DEFAULT_CAPTION_TEMPLATES
            for i, t in enumerate(library):
                if isinstance(t, dict) and str(t.get("text") or "").strip():
                    out.append({"kind": "template", "key": f"caption.{t.get('key') or f'caption_{i + 1}'}",
                                "body": {"language": t.get("language") or "en", "text": str(t["text"])}})
        return out

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = effective_settings(ctx.agent.settings if ctx.agent is not None else None)
        kb = for_agent(ctx, self)
        cfg["templates"] = list(kb.bodies("template.").values()) or [dict(t) for t in DEFAULT_TEMPLATES]
        notes: list[str] = []
        captions = self._collect_captions(ctx, kb)
        notes += captions.pop("captionNotes", [])

        drafts = []
        campaigns = list(db.scalars(select(Campaign).where(Campaign.status.in_(("active", "scheduled", "draft")), Campaign.studio_draft_id.is_not(None))
                                    .order_by(Campaign.id)))
        for c in campaigns[: int(cfg["maxDrafts"])]:
            d = db.get(AdsStudioDraft, c.studio_draft_id)
            if d is None:
                continue
            copy = d.copy or {}
            drafts.append({"draftId": d.id, "campaignId": c.id, "campaignName": c.name, "campaignStatus": getattr(c.status, "value", c.status),
                           "isDemo": bool(c.is_demo),
                           "metaCampaignId": (d.meta_ids or {}).get("campaign_id"), "mode": d.mode, "language": (d.brief or {}).get("language") or "hindi",
                           "angle": copy.get("angle"), "districts": list((d.targeting or {}).get("districts") or [])[:5],
                           "headline": copy.get("headline"), "primaryText": copy.get("primary_text"),
                           "variantTemplates": [v.get("template_id") for v in copy.get("variants") or [] if isinstance(v, dict)],
                           "variantAngles": [v.get("creative_angle") for v in copy.get("variants") or [] if isinstance(v, dict)]})
        if not drafts:
            notes.append("No active, scheduled or draft campaign with an Ad Studio draft: nothing to add variants to.")

        # Angle results from the Performance report rows + the stored captions (Experiments data).
        angle_stats = {a: {"ads": 0, "spend": 0.0, "results": 0, "quality": 0} for a in ANGLES}
        creatives = records.load_creatives(db)
        if creatives:
            report = performance.build(records.load_ad_records(db), records.load_signups(db))
            for row in report["rows"]:
                c = creatives.get(row["ad_id"])
                if not c or row["channel"] != performance.LEAD:
                    continue
                for angle in angles_of(f"{c.get('primary_text') or ''} {c.get('headline') or ''}"):
                    s = angle_stats[angle]
                    s["ads"] += 1
                    s["spend"] += row["spend"]
                    s["results"] += row["results"]
                    s["quality"] += row["quality"]
        else:
            notes.append("No stored ad captions yet: every angle gets the same weight.")

        fatigued = {}
        for a in db.scalars(select(AgentAction).where(AgentAction.agent_key == "ads_watchdog", AgentAction.kind == "notify",
                                                      AgentAction.fingerprint.like("ads_fatigue:%"), AgentAction.created_at >= now - timedelta(days=7))):
            cid = str((a.payload or {}).get("campaignId") or "")
            if cid:
                fatigued[cid] = (a.payload or {}).get("title") or "Ad fatigue"
        from .compliance_rules import saved_rules as guard_rules  # compliance_guard's check, offered as a service

        saved_rules = guard_rules(db)
        return {"observedAt": now.isoformat(), "settings": cfg, "drafts": drafts, "complianceRules": saved_rules if isinstance(saved_rules, list) else [],
                "angleStats": {k: {**v, "spend": round(v["spend"], 2)} for k, v in angle_stats.items()}, "fatiguedCampaigns": fatigued,
                **captions, "notes": notes}

    def _collect_captions(self, ctx: AgentContext, kb: Any) -> dict[str, Any]:
        """The posts waiting for a caption (the Content scheduler's published output) and this agent's caption library."""
        from .outputs import latest_output

        published, _ = latest_output(ctx.db, "content_scheduler")
        waiting = [w for w in published.get("waitingForCaption") or [] if isinstance(w, dict) and w.get("slotKey")]
        mine = {str((a.payload or {}).get("slotKey")) for a in ctx.db.scalars(select(AgentAction).where(
            AgentAction.agent_key == self.key, AgentAction.kind == "write_post_caption", AgentAction.status.in_(CAPTION_OPEN),
            AgentAction.created_at >= ctx.now - timedelta(days=30)))}
        library = [{"key": k, **b} for k, b in kb.bodies("caption.").items()] or [dict(t) for t in DEFAULT_CAPTION_TEMPLATES]
        return {"waitingForCaption": [w for w in waiting if str(w["slotKey"]) not in mine],
                "captionTemplates": library, "repostTemplate": str(kb.body("repost.template", {}).get("text") or DEFAULT_REPOST_TEMPLATE),
                "captionNotes": [f"{len(waiting)} post(s) wait for a caption (Content scheduler)."] if waiting else []}

    # --------------------------------------------------------------------------------------------------- plan
    @staticmethod
    def weights(stats: dict[str, dict[str, Any]], min_results: float) -> tuple[dict[str, float], str | None]:
        cost = {a: s["spend"] / s["results"] for a, s in stats.items() if s.get("results", 0) >= min_results and s.get("spend")}
        if not cost:
            return {a: 1.0 for a in ANGLES}, None
        median = statistics.median(cost.values())
        out = {a: max(0.5, min(2.0, median / cost[a])) if a in cost else 1.0 for a in ANGLES}
        return out, min(cost, key=cost.get)

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        cfg = effective_settings(snapshot.get("settings"))
        stats = snapshot.get("angleStats") or {}
        weights, winner = self.weights(stats, cfg["minResultsForAngle"])
        rules = snapshot.get("complianceRules") or None
        written = clean_templates(cfg["templates"])
        templates = [t for t in written if not template_problems(t) and not compliance_blocks(t, rules)]
        fatigued = snapshot.get("fatiguedCampaigns") or {}
        per = max(1, int(cfg["variantsPerDraft"]))
        out: list[ProposedAction] = []
        for d in snapshot.get("drafts") or []:
            language = d.get("language") if d.get("language") in LANGUAGES else "hindi"
            used = set(d.get("variantTemplates") or [])
            district = (d.get("districts") or [None])[0]
            options = [t for t in templates if t["language"] == language and t["id"] not in used
                       and (district or "{district}" not in f"{t['headline']} {t['primaryText']} {t['description']}")]
            # Prefer angles the draft does not use yet, then the learned weight.
            current = set(a for a in d.get("variantAngles") or [] if a)
            if not any(t["language"] == language for t in templates):
                # Every template for this language fails the guardrails or compliance: a task, which AI may replace.
                failing = [t["id"] for t in written if t["language"] == language]
                reason = "every template fails the guardrails or compliance" if failing else "no template for this language"
                out.append(ProposedAction(
                    kind="create_task", fingerprint=f"variant_task:{d['draftId']}:{language}", risk="low", confidence=0.6,
                    target_type="ads_studio_draft", target_id=d["draftId"],
                    rationale=f"No usable {language} template for \"{d.get('campaignName')}\" ({reason}), so no variant can be proposed from the library.",
                    evidence=[_ev("Campaign", d.get("campaignName"), "campaigns"), _ev("Failing templates", ", ".join(failing) or "—", "creative_studio settings")],
                    payload={"title": f"Ad copy templates needed for \"{d.get('campaignName')}\"", "href": "/agents", "agentTitle": self.title,
                             "body": f"Every {language} ad copy template fails the Ad Studio guardrails or the compliance rules ({reason}). "
                                     "Fix the template library in the Creative studio settings."},
                    ai_request={"reason": reason, "draft": d, "language": language, "rules": rules,
                                "angle": d.get("angle") if d.get("angle") in ANGLES else "trust_sbi", "district": (d.get("districts") or [None])[0]},
                ))
                continue
            options.sort(key=lambda t: (t["angle"] in current, -weights.get(t["angle"], 1.0), t["id"]))
            seen_angles: set[str] = set()
            picked = []
            for t in options:
                if t["angle"] in seen_angles:
                    continue
                seen_angles.add(t["angle"])
                picked.append(t)
                if len(picked) >= per:
                    break
            fatigue = fatigued.get(str(d.get("metaCampaignId") or ""))
            for t in picked:
                values = {"district": district or "", "state": ""}
                headline, primary, desc = (_fill(t[k], values) for k in ("headline", "primaryText", "description"))
                s = stats.get(t["angle"]) or {}
                cpl = round(s["spend"] / s["results"], 2) if s.get("results") else None
                why = (f"Angle \"{ANGLE_LABELS[t['angle']]}\" " + (f"has cost ₹{cpl:,.0f} per lead over {s['results']} leads"
                                                                   if cpl is not None else "has no results yet")
                       + (" — the cheapest angle so far." if winner == t["angle"] else ".")
                       + (f" Ads of this campaign show fatigue ({fatigue}), so fresh copy is due." if fatigue else "")
                       + " The variant uses an approved CTA and passed the Ad Studio guardrails; it is stored on the draft for an A/B test, not published.")
                out.append(ProposedAction(
                    kind="add_draft_variant", fingerprint=f"variant:{d['draftId']}:{t['id']}", risk="low",
                    confidence=round(min(0.9, 0.5 + 0.2 * weights.get(t["angle"], 1.0)), 2), rationale=why,
                    target_type="ads_studio_draft", target_id=d["draftId"],
                    evidence=[_ev("Campaign", d.get("campaignName"), "campaigns"), _ev("Current headline", d.get("headline") or "—", "ads_studio_drafts"),
                              _ev("Angle weight (learned)", round(weights.get(t["angle"], 1.0), 2), "ads_creatives + Performance report"),
                              _ev("Angle spend / leads", f"₹{s.get('spend', 0):,.0f} / {s.get('results', 0)}", "ads_creatives + Performance report"),
                              _ev("Winning angle", ANGLE_LABELS.get(winner, "not enough data yet") if winner else "not enough data yet", "Experiments data"),
                              _ev("Template", f"{t['id']} ({t['language']})", "creative_studio settings"),
                              *([_ev("Fatigue flag", fatigue, "ads_watchdog")] if fatigue else [])],
                    payload={"title": f"New {ANGLE_LABELS[t['angle']].lower()} variant for \"{d.get('campaignName')}\"", "draftId": d["draftId"],
                             "campaignId": d.get("campaignId"), "campaignName": d.get("campaignName"), "angle": t["angle"], "language": t["language"],
                             "templateId": t["id"], "headline": headline, "primaryText": primary, "description": desc, "ctaText": t["ctaText"]},
                ))
        out.extend(self.plan_captions(snapshot, rules))
        return out

    def plan_captions(self, snapshot: dict[str, Any], rules: list[dict[str, Any]] | None) -> list[ProposedAction]:
        """One ``write_post_caption`` per post the Content scheduler holds back for want of a caption."""
        from datetime import datetime

        written = [t for t in snapshot.get("captionTemplates") or [] if isinstance(t, dict) and str(t.get("text") or "").strip()]
        fitting = [t for t in written if not caption_blocks(str(t["text"]), rules)]
        repost = str(snapshot.get("repostTemplate") or DEFAULT_REPOST_TEMPLATE)
        out: list[ProposedAction] = []
        for n, w in enumerate(snapshot.get("waitingForCaption") or []):
            slot_key = str(w.get("slotKey"))
            when = w.get("scheduledAt") or ""
            try:
                local = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
                label = f"{local.astimezone(IST):%a %d %b, %H:%M} IST"
            except ValueError:
                label = str(when)
            values = {"day_name": w.get("dayName") or "", "username": str(w.get("account") or "").lstrip("@")}
            evidence = [_ev("Post waiting", f"{w.get('platform')} · {label}", "content_scheduler (latest run: waitingForCaption)")]
            caption, template_key, reason = "", None, None
            if w.get("platform") == "facebook":
                caption = fill_caption(repost, {**values, "caption": w.get("sourceCaption") or "", "permalink": w.get("sourcePermalink") or ""})
                template_key = "repost.template"
                evidence.append(_ev("Instagram original", w.get("sourcePermalink"), "instagram_media"))
                if caption_blocks(caption, rules):
                    reason, caption = "the repost wording around this Instagram caption fails compliance", ""
            elif fitting:
                ordinal = sum(ord(ch) for ch in slot_key) + n
                t = fitting[ordinal % len(fitting)]
                caption, template_key = fill_caption(str(t["text"]), values), f"caption.{t.get('key')}"
            else:
                reason = "the caption library is empty" if not written else "no caption template fits (all fail compliance)"
            title = f"Caption for the {('Facebook repost' if w.get('platform') == 'facebook' else 'Instagram post')} of {label}"
            base_payload = {"platform": w.get("platform"), "slotKey": slot_key, "scheduledAt": when, "connectionId": w.get("connectionId"),
                            "pageId": w.get("pageId"), "sourceMediaId": w.get("sourceMediaId"), "account": w.get("account"),
                            "theme": w.get("theme"), "agentTitle": self.title}
            if caption:
                from .compliance_rules import detect_language

                out.append(ProposedAction(
                    kind="write_post_caption", fingerprint=f"caption:{slot_key}"[:200], risk="medium", confidence=0.6,
                    target_type="post_slot", target_id=slot_key[:128],
                    rationale=(f"The Content scheduler holds back the {w.get('platform')} post of {label}: it has no approved caption. "
                               f"This caption comes from the template \"{template_key}\" and passed the blocking compliance rules. "
                               "Edit it if needed; approving it lets the Content scheduler propose the post (which needs its own approval)."),
                    evidence=[*evidence, _ev("Template", template_key, "creative_studio knowledge")],
                    payload={**base_payload, "title": title, "caption": caption, "language": detect_language(caption), "templateKey": template_key},
                ))
                continue
            out.append(ProposedAction(
                kind="create_task", fingerprint=f"caption_task:{slot_key}"[:200], risk="low", confidence=0.6,
                target_type="post_slot", target_id=slot_key[:128],
                rationale=f"The {w.get('platform')} post of {label} waits for a caption and {reason}, so no caption can be proposed from the library.",
                evidence=evidence,
                payload={"title": f"Caption needed: {w.get('platform')} post of {label}", "href": "/agents?agent=creative_studio",
                         "agentTitle": self.title, "category": "content",
                         "body": (f"The Content scheduler is holding back the {w.get('platform')} post of {label} because it has no approved caption, "
                                  f"and {reason}. Fix the caption library in the Creative studio's knowledge base.")},
                ai_request={"type": "caption", "reason": reason, "waiting": w, "label": label, "base": base_payload, "title": title,
                            "evidence": evidence, "rules": rules},
            ))
        return out

    # ------------------------------------------------------------------------------------------ AI fallback
    def ai_assist(self, ai: Any, p: ProposedAction, snapshot: dict[str, Any]) -> None:
        import hashlib

        from app.ai.prompts import AGENT_SYSTEMS
        from app.ai.schemas import CopyVariants

        req = p.ai_request or {}
        if req.get("type") == "caption":
            self._ai_caption(ai, p, req)
            return
        d, language = req["draft"], req["language"]
        cta = rules.APPROVED_CTAS[0]
        out, model = ai.ask(system=AGENT_SYSTEMS["ad_copy"], schema=CopyVariants, demo=bool(d.get("isDemo")),
                            payload={"language": language, "angle": ANGLE_LABELS.get(req["angle"], req["angle"]), "district": req.get("district"),
                                     "currentHeadline": d.get("headline"), "ctaText": cta})
        if out is None:
            return
        passing = []
        for v in out.variants:
            t = {"id": "ai", "angle": req["angle"], "language": language, "headline": v.headline, "primaryText": v.primaryText,
                 "description": v.description, "ctaText": cta}
            if not template_problems(t) and not compliance_blocks(t, req.get("rules")):
                passing.append(t)
        if not passing:
            ai.note("AI ad copy failed the guardrails or compliance, used template")
            return
        first = passing[0]
        digest = hashlib.sha256(f"{first['headline']}|{first['primaryText']}".encode()).hexdigest()[:10]
        p.ai_model = model
        p.kind, p.fingerprint, p.risk, p.confidence = "add_draft_variant", f"variant:{d['draftId']}:ai-{digest}", "low", 0.5
        p.rationale = (f"No template could be used ({req['reason']}), so AI wrote {len(out.variants)} variant(s); {len(passing)} passed the Ad Studio "
                       "guardrails and compliance rules. It is stored on the draft for an A/B test, not published.")
        p.evidence = [_ev("Campaign", d.get("campaignName"), "campaigns"), _ev("Current headline", d.get("headline") or "—", "ads_studio_drafts"),
                      _ev("AI variants passing / written", f"{len(passing)} / {len(out.variants)}", f"agent ai · {model}")]
        p.payload = {"title": f"New AI-assisted variant for \"{d.get('campaignName')}\"", "draftId": d["draftId"], "campaignId": d.get("campaignId"),
                     "campaignName": d.get("campaignName"), "angle": req["angle"], "language": language, "templateId": f"ai-{digest}",
                     "headline": first["headline"], "primaryText": first["primaryText"], "description": first["description"], "ctaText": cta,
                     "aiAlternatives": [{k: t[k] for k in ("headline", "primaryText", "description")} for t in passing[1:]]}

    def _ai_caption(self, ai: Any, p: ProposedAction, req: dict[str, Any]) -> None:
        """AI fallback for a post caption (moved from the Content scheduler): only when no caption template fits."""
        from app.ai.prompts import AGENT_SYSTEMS
        from app.ai.schemas import CaptionDraft

        from .compliance_rules import detect_language

        w = req["waiting"]
        out, model = ai.ask(system=AGENT_SYSTEMS["caption"], schema=CaptionDraft,
                            payload={"platform": w.get("platform"), "dayName": w.get("dayName"), "theme": w.get("theme"),
                                     "language": "English or simple Hinglish"})
        if out is None:
            return
        caption = out.caption.strip()
        if caption_blocks(caption, req.get("rules")):
            ai.note("AI caption failed compliance, used template")
            return
        p.ai_model = model
        p.kind, p.fingerprint, p.risk, p.confidence = "write_post_caption", f"caption:{req['base']['slotKey']}"[:200], "medium", 0.5
        p.rationale = (f"The Content scheduler holds back the {w.get('platform')} post of {req['label']}: it has no approved caption, and "
                       f"{req['reason']}, so AI drafted one. It passed the blocking compliance rules; edit it before approving.")
        p.evidence = [*req["evidence"], _ev("Caption", f"AI draft ({model})", "agent ai")]
        p.payload = {**req["base"], "title": req["title"], "caption": caption, "language": detect_language(caption), "templateKey": None}

    # -------------------------------------------------------------------------------------------- golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        empty_stats = {a: {"ads": 0, "spend": 0.0, "results": 0, "quality": 0} for a in ANGLES}
        draft = {"draftId": "ads_eval1", "campaignId": "cmp-eval", "campaignName": "Eval", "language": "hindi", "angle": "general_opportunity",
                 "districts": ["Testpur"], "variantTemplates": [], "variantAngles": [], "metaCampaignId": None}
        won = {**empty_stats, "trust_sbi": {"ads": 3, "spend": 1000.0, "results": 20, "quality": 5},
               "earnings": {"ads": 3, "spend": 4000.0, "results": 20, "quality": 5}}
        base = {"observedAt": "2026-12-03T04:30:00+00:00", "settings": DEFAULT_SETTINGS, "fatiguedCampaigns": {}}
        waiting = [{"platform": "instagram", "slotKey": "ig:igc_eval:2026-12-04T19", "scheduledAt": "2026-12-04T13:30:00+00:00",
                    "dayName": "Friday", "connectionId": "igc_eval", "account": "@eval"}]
        return [
            {"name": "no drafts raises nothing", "input": {**base, "drafts": [], "angleStats": empty_stats}, "expected": {"maxActions": 0}},
            {"name": "a post waiting for a caption gets one",
             "input": {**base, "drafts": [], "angleStats": empty_stats, "waitingForCaption": waiting, "captionTemplates": DEFAULT_CAPTION_TEMPLATES},
             "expected": {"kinds": ["write_post_caption"], "fingerprints": ["caption:ig:igc_eval:2026-12-04T19"], "maxActions": 1}},
            {"name": "the winning angle comes first", "input": {**base, "drafts": [draft], "angleStats": won},
             "expected": {"kinds": ["add_draft_variant"], "fingerprints": ["variant:ads_eval1:sbi-hi"], "maxActions": 2}},
        ]
