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

No AI: ``ai_rewrite`` is a marked, unused hook.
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

from . import tools_ads  # noqa: F401  (registers add_draft_variant)
from .base import Agent, AgentContext, ProposedAction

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

_WOMEN_RE = re.compile(r"महिला|women|woman|पहचान|community|समुदाय|सम्मान", re.I)
_ESAF_RE = re.compile(r"esaf|बिना निवेश|zero investment|no investment|निवेश के बिना", re.I)
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")


def ai_rewrite(text: str) -> str:  # optional, off: owner said no AI for now (never called)
    return text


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
    description = ("Ad copy variants per angle and language from an editable template library, inside the Ad Studio guardrails. "
                   "Learns from past results which angle wins and proposes A/B variants for live and planned campaigns.")
    required_sources = ()
    optional_sources = ("meta_ads",)
    tools = ("add_draft_variant",)
    default_schedule = "weekly thu 10:00"
    default_limits = {"max_actions_per_run": 20, "dedupe_hours": 24 * 7}
    default_settings = {**DEFAULT_SETTINGS, "templates": [dict(t) for t in DEFAULT_TEMPLATES]}
    implemented = True
    trigger_label = "Weekly + on ad fatigue"
    minutes_saved_per_action = 10.0

    # ------------------------------------------------------------------------------------------------ collect
    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = effective_settings(ctx.agent.settings if ctx.agent is not None else None)
        notes: list[str] = []

        drafts = []
        campaigns = list(db.scalars(select(Campaign).where(Campaign.status.in_(("active", "scheduled", "draft")), Campaign.studio_draft_id.is_not(None))
                                    .order_by(Campaign.id)))
        for c in campaigns[: int(cfg["maxDrafts"])]:
            d = db.get(AdsStudioDraft, c.studio_draft_id)
            if d is None:
                continue
            copy = d.copy or {}
            drafts.append({"draftId": d.id, "campaignId": c.id, "campaignName": c.name, "campaignStatus": getattr(c.status, "value", c.status),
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
        return {"observedAt": now.isoformat(), "settings": cfg, "drafts": drafts,
                "angleStats": {k: {**v, "spend": round(v["spend"], 2)} for k, v in angle_stats.items()}, "fatiguedCampaigns": fatigued,
                "notes": notes}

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
        templates = [t for t in clean_templates(cfg["templates"]) if not template_problems(t)]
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
        return out

    # -------------------------------------------------------------------------------------------- golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        empty_stats = {a: {"ads": 0, "spend": 0.0, "results": 0, "quality": 0} for a in ANGLES}
        draft = {"draftId": "ads_eval1", "campaignId": "cmp-eval", "campaignName": "Eval", "language": "hindi", "angle": "general_opportunity",
                 "districts": ["Testpur"], "variantTemplates": [], "variantAngles": [], "metaCampaignId": None}
        won = {**empty_stats, "trust_sbi": {"ads": 3, "spend": 1000.0, "results": 20, "quality": 5},
               "earnings": {"ads": 3, "spend": 4000.0, "results": 20, "quality": 5}}
        base = {"observedAt": "2026-12-03T04:30:00+00:00", "settings": DEFAULT_SETTINGS, "fatiguedCampaigns": {}}
        return [
            {"name": "no drafts raises nothing", "input": {**base, "drafts": [], "angleStats": empty_stats}, "expected": {"maxActions": 0}},
            {"name": "the winning angle comes first", "input": {**base, "drafts": [draft], "angleStats": won},
             "expected": {"kinds": ["add_draft_variant"], "fingerprints": ["variant:ads_eval1:sbi-hi"], "maxActions": 2}},
        ]
