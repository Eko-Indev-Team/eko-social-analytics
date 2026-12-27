"""``ads_watchdog`` — agent #3 of docs/AGENTS_PLAN.md. Daily 08:00 IST and after each successful Meta ads sync.

What it checks (thresholds are in the agent's ``settings``, editable in the settings drawer):

* **Cost per lead** per ad: an ACTIVE ad whose CPL is above ``cplThresholdPct`` % of the account median for
  ``cplDays`` days → ``pause_ad``. "For N days" uses this agent's own daily observations (Meta stores lifetime totals
  only): the CPL over the last N days when an observation N days old exists, otherwise the lifetime CPL of an ad that
  has been running for at least N days. An ad with no lead after spending more than the threshold counts too.
* **Fatigue**: frequency (impressions ÷ reach) above ``frequencyMax``, or CTR down more than ``ctrDropPct`` % week on
  week (needs 14 days of observations) → a ``notify`` that links to ``creative_studio`` (refresh the creative).
* **Budget move**: among ad sets with a known daily budget, the cheapest (CPL at least ``budgetMarginPct`` % under the
  median, and spending at least ``pacingMinPct`` % of its budget, so it is budget-limited) gets more and the most
  expensive gets less → ``change_budget``, each capped at ±``budgetMovePct`` % (never above 20 %) and once per ad set
  per day. The cheaper platform (Facebook vs Instagram, from Meta's platform breakdown and lead platforms) is shown
  in the evidence and breaks ties.
* **Spend spike** (moved from ``ops_watchdog`` on 2026-12-25; this agent alone owns ad spend): last-24 h spend above
  ``spendSpikeFactor`` × the 7-day daily average → ``notify``. Needs 7 days of spend readings; each run records one
  (``spendObservation``, lifetime total with the Facebook / Instagram split) and the ``reporter`` reads these readings
  for the spend in its report period. Readings ``ops_watchdog`` stored before the move are read too.
* **Live lead-form ad with no lead in 24 h** (also moved from ``ops_watchdog``): only when the Meta data is at most
  ``zeroLeadFreshHours`` old and the ad had its first impression before yesterday → ``notify``.
* **No data → quiet.** Missing ads, too few ads for a median, no history: nothing is proposed and ``notes`` says why.

Tools: ``pause_ad``, ``resume_ad``, ``change_budget`` (all ``requires_approval``) and ``notify``.
"""

from __future__ import annotations

import logging
import statistics
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select

from app.models import AdsLead, AdsMetaAd, AdsOptimization, AdsStudioDraft, AdsSyncRun, AgentAction, AgentRun
from app.services.ads import platform_split
from app.services.common import IST

from . import tools_ads  # noqa: F401  (registers pause_ad / resume_ad / change_budget)
from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent

logger = logging.getLogger("nadia.agents.ads_watchdog")

DEFAULT_SETTINGS: dict[str, Any] = {
    "cplThresholdPct": 150,     # CPL above 150 % of the account median …
    "cplDays": 3,               # … for 3 days → propose pause_ad
    "minSpendForCpl": 500,      # ₹ spent before an ad's CPL is judged
    "minAdsForMedian": 3,       # ads with leads needed for an account median
    "frequencyMax": 3.5,        # fatigue: frequency above this …
    "ctrDropPct": 30,           # … or CTR down more than this % week on week
    "minImpressionsForCtr": 1000,
    "budgetMovePct": 20,        # size of a budget move (capped at the limit and 20 %)
    "budgetMarginPct": 25,      # an ad set must be this % cheaper / dearer than the median to move budget
    "pacingMinPct": 80,         # only raise the budget of an ad set that spends at least this % of it
    "spendSpikeFactor": 1.5,    # spend spike: last 24 h above this × the 7-day daily average
    "zeroLeadFreshHours": 6,    # zero-lead check only when the Meta data is at most this many hours old
}
HISTORY_DAYS = 16
# Alerts ops_watchdog raised before 2026-12-25; not raised again here within a day.
MOVED_FINGERPRINT_PREFIXES = ("ads_spend_spike:", "ads_zero_leads:")


def _f(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _meta_dt(value: str | None) -> datetime | None:
    """Meta times such as ``2026-12-01T10:00:00+0000``."""
    import re

    if not value:
        return None
    return _dt(re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", str(value).strip()))


def _money(value: float | None) -> str:
    return "—" if value is None else f"₹{value:,.2f}"


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


# What each alert tells people to do (the agent's playbooks; the thresholds stay in settings).
PLAYBOOKS = {
    "fatigue": "Open the Creative studio agent to get new copy variants for this campaign.",
    "spend_spike": "Check budgets and any ad that was changed recently.",
    "zero_leads": "Check the lead form, the budget and the audience.",
}


def _playbook(snapshot: dict[str, Any], name: str) -> str:
    return str((snapshot.get("playbooks") or {}).get(name) or PLAYBOOKS[name])


def effective_settings(row_settings: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    for key, value in (row_settings or {}).items():
        if key in DEFAULT_SETTINGS:
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                pass
    return out


def _closest(history: list[dict[str, Any]], target: datetime, tolerance_hours: float = 18) -> dict[str, Any] | None:
    best, best_gap = None, None
    for obs in history:
        at = _dt(obs.get("at"))
        if at is None:
            continue
        gap = abs((at - target).total_seconds()) / 3600
        if gap <= tolerance_hours and (best_gap is None or gap < best_gap):
            best, best_gap = obs, gap
    return best


class AdsWatchdog(Agent):
    key = "ads_watchdog"
    title = "Ads watchdog"
    description = ("Every morning and after each ads sync: cost per lead per ad and platform, ad fatigue, spend pacing, spend "
                   "spikes and live lead ads with no leads. Proposes pausing expensive ads, moving budget and refreshing tired "
                   "creatives, capped at ±20% a day. The only agent that watches ad spend.")
    required_sources = ("meta_ads",)
    tools = ("pause_ad", "resume_ad", "change_budget", "notify")
    default_schedule = "daily 08:00"
    default_limits = {"max_budget_change_pct": 20, "dedupe_hours": 72, "max_actions_per_run": 10}
    default_settings = dict(DEFAULT_SETTINGS)
    implemented = True
    trigger_label = "Daily 08:00 IST + after each ads sync"
    minutes_saved_per_action = 15.0

    # ------------------------------------------------------------------------------------------------ collect
    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"kind": "playbook", "key": f"playbook.{name}", "body": {"text": text}} for name, text in PLAYBOOKS.items()]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        notes: list[str] = []
        cfg = effective_settings(ctx.agent.settings if ctx.agent is not None else None)
        rows = list(db.scalars(select(AdsMetaAd).order_by(AdsMetaAd.ad_id)))
        lead_totals = {ad_id: int(n) for ad_id, n in db.execute(
            select(AdsLead.ad_id, func.count()).where(AdsLead.ad_id.is_not(None)).group_by(AdsLead.ad_id))}
        by_platform = platform_split.lead_counts(db)
        # B2: which ads NADIA created (published by an Ad Studio draft not marked external); every other ad is external.
        nadia_campaigns, nadia_ads = set(), set()
        for meta_ids, result in db.execute(select(AdsStudioDraft.meta_ids, AdsStudioDraft.result).where(AdsStudioDraft.mode == "live")):
            if (result or {}).get("external_objects"):
                continue
            nadia_campaigns.add(str((meta_ids or {}).get("campaign_id") or ""))
            nadia_ads.add(str((meta_ids or {}).get("ad_id") or ""))
        ads = []
        for a in rows:
            m = a.metrics or {}
            leads = lead_totals.get(a.ad_id, 0) if a.channel == "lead_form" else int(_f(m.get("leads")))
            split = platform_split.split([(a.ad_id, a.breakdowns)], by_platform)
            ads.append({"adId": a.ad_id, "adName": a.ad_name or a.campaign_name or a.ad_id, "campaignId": a.campaign_id,
                        "campaignName": a.campaign_name, "status": (a.status or "").upper(), "channel": a.channel,
                        "firstImpressionDate": a.first_impression_date, "spend": round(_f(m.get("spend")), 2),
                        "impressions": int(_f(m.get("impressions"))), "reach": int(_f(m.get("reach"))), "clicks": int(_f(m.get("clicks"))),
                        "external": not (a.ad_id in nadia_ads or a.campaign_id in nadia_campaigns),
                        "leads": leads, "platforms": {p: {"spend": v["spend"], "leads": v["leads"], "cpl": v["cpl"]} for p, v in split.items()}})
        if not ads:
            notes.append("No Meta ads data in NADIA yet: nothing to check.")
        budgets = {}
        for o in db.scalars(select(AdsOptimization)):
            if o.daily_budget and str(o.daily_budget).isdigit():
                budgets[o.campaign_id] = round(int(o.daily_budget) / 100, 2)  # Meta minor units (paise) → ₹
        if ads and not budgets:
            notes.append("No ad set daily budgets stored (lifetime or campaign budgets): budget moves skipped.")
        account_split = platform_split.split([(a.ad_id, a.breakdowns) for a in rows], by_platform) if rows else {}
        last_sync = db.scalar(select(func.max(AdsSyncRun.finished_at)).where(AdsSyncRun.kind == "meta", AdsSyncRun.status == "succeeded"))

        history: list[dict[str, Any]] = []
        for at, obs in db.execute(select(AgentRun.started_at, AgentRun.context_snapshot["observation"])
                                  .where(AgentRun.agent_key == self.key, AgentRun.status == "succeeded",
                                         AgentRun.started_at >= now - timedelta(days=HISTORY_DAYS))
                                  .order_by(AgentRun.started_at)):
            if isinstance(obs, dict) and obs.get("ads"):
                history.append({"at": obs.get("at") or (at.isoformat() if at else None), "ads": obs["ads"]})
        # Keep only the observations plan() looks at (1 day, N days, 7 and 14 days ago) so the snapshot stays small
        # even when the agent also runs after every hourly sync.
        wanted = [now - timedelta(days=d) for d in sorted({1, max(1, int(cfg["cplDays"])), 7, 14})]
        picked = [_closest(history, target, tolerance_hours=18) for target in wanted]
        history = [obs for obs in {id(o): o for o in picked if o is not None}.values()]
        if ads and not history:
            notes.append("First observation: N-day CPL and week-on-week CTR need this agent's earlier daily runs.")

        # Spend readings (lifetime totals; the difference between two readings is the pace). Before 2026-12-25 the
        # ops_watchdog recorded them (context_snapshot.metaAds.totalSpend); those are read too.
        from .reporter import spend_observation

        spend_now = spend_observation(db, now)
        readings: list[dict[str, Any]] = []
        for at, mine, old in db.execute(
                select(AgentRun.started_at, AgentRun.context_snapshot["spendObservation"]["total"].astext,
                       AgentRun.context_snapshot["metaAds"]["totalSpend"].astext)
                .where(AgentRun.agent_key.in_((self.key, "ops_watchdog")), AgentRun.status == "succeeded",
                       AgentRun.started_at >= now - timedelta(days=8))
                .order_by(AgentRun.started_at)):
            value = mine if mine not in (None, "null") else old
            if at is not None and value not in (None, "null"):
                readings.append({"at": at.isoformat(), "totalSpend": float(value)})
        live = [a for a in ads if a["status"] == "ACTIVE" and a["channel"] == "lead_form"]
        if live:
            since = now - timedelta(hours=24)
            last24: dict[str, int] = {a["adId"]: 0 for a in live}
            for ad_id, created in db.execute(select(AdsLead.ad_id, AdsLead.created_time).where(AdsLead.ad_id.in_(list(last24)))):
                created_at = _meta_dt(created)
                if created_at and created_at >= since:
                    last24[ad_id] += 1
            for a in live:
                a["leads24h"] = last24[a["adId"]]
        recent = set(db.scalars(select(AgentAction.fingerprint).where(
            AgentAction.agent_key == "ops_watchdog", AgentAction.created_at >= now - timedelta(hours=24),
            or_(*[AgentAction.fingerprint.like(f"{p}%") for p in MOVED_FINGERPRINT_PREFIXES]))))

        observation = {"at": now.isoformat(), "ads": {a["adId"]: {k: a[k] for k in ("spend", "leads", "impressions", "clicks")} for a in ads}}
        return {"observedAt": now.isoformat(), "settings": cfg, "maxBudgetChangePct": min(20.0, _f(ctx.limits.get("max_budget_change_pct")) or 20.0),
                "ads": ads, "budgets": budgets, "platformSplit": account_split, "lastSyncAt": last_sync.isoformat() if last_sync else None,
                "history": history, "observation": observation, "spendObservation": spend_now, "spendHistory": readings,
                "raisedByOpsWatchdog": sorted(f for f in recent if f), "notes": notes,
                "playbooks": {k: str(b.get("text") or "") for k, b in for_agent(ctx, self).bodies("playbook.").items()}}

    # --------------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        cfg = effective_settings(snapshot.get("settings"))
        ads = snapshot.get("ads") or []
        history = snapshot.get("history") or []
        out: list[ProposedAction] = []
        if not ads:
            return out
        src = "ads_meta_ads + ads_leads"
        today = now.astimezone(IST).date()
        week = today.isocalendar()
        week_key = f"{week[0]}-W{week[1]:02d}"
        split = snapshot.get("platformSplit") or {}
        platform_rows = [_ev(f"{p.title()} CPL (spend / leads)", f"{_money(v.get('cpl'))} ({_money(v.get('spend'))} / {v.get('leads', 0)})",
                             "ads_meta_ads.breakdowns.platform + ads_leads.platform") for p, v in split.items()]

        # ---- account median CPL
        judged = [a for a in ads if a["spend"] >= cfg["minSpendForCpl"]]
        cpls = [a["spend"] / a["leads"] for a in judged if a["leads"] > 0]
        median = statistics.median(cpls) if len(cpls) >= cfg["minAdsForMedian"] else None
        days = int(cfg["cplDays"])
        threshold = median * cfg["cplThresholdPct"] / 100 if median else None

        # ---- 1. expensive ads → pause_ad
        past = _closest(history, now - timedelta(days=days)) if days > 0 else None
        for a in ads:
            if threshold is None or a["status"] != "ACTIVE" or a["spend"] < cfg["minSpendForCpl"]:
                continue
            prev = (past or {}).get("ads", {}).get(a["adId"]) if past else None
            if prev is not None:
                spend, leads, basis = a["spend"] - _f(prev.get("spend")), a["leads"] - int(_f(prev.get("leads"))), f"last {days} days"
            else:
                started = a.get("firstImpressionDate")
                if not started or started > (today - timedelta(days=days)).isoformat():
                    continue  # too new to judge over N days, and no history
                spend, leads, basis = a["spend"], a["leads"], f"lifetime (running ≥ {days} days)"
            if spend <= 0:
                continue
            cpl = spend / leads if leads > 0 else None
            if not ((cpl is not None and cpl > threshold) or (leads == 0 and spend > threshold)):
                continue
            cpl_text = _money(cpl) if cpl is not None else f"no lead for {_money(spend)}"
            ad_platforms = [_ev(f"This ad on {p.title()}", f"{_money(v.get('spend'))} spend, {v.get('leads', 0)} leads, CPL {_money(v.get('cpl'))}", src)
                            for p, v in (a.get("platforms") or {}).items() if v.get("spend") or v.get("leads")]
            out.append(ProposedAction(
                kind="pause_ad", fingerprint=f"ads_pause:{a['adId']}", risk="medium", confidence=0.8 if prev is not None else 0.7,
                target_type="meta_ad", target_id=a["adId"],
                rationale=(f"\"{a['adName']}\" costs {cpl_text} per lead over the {basis}, above {cfg['cplThresholdPct']:g}% of the account "
                           f"median of {_money(median)} (threshold {_money(threshold)}). Pausing it stops the spend; "
                           + ("this is an external campaign created in Ads Manager: NADIA pauses it only if the Owner allows "
                              "changing external campaigns, and does not resume it (resume it in Ads Manager)."
                              if a.get("external") else "Undo resumes it (with spending checks).")),
                evidence=[_ev("Ad", a["adName"], src), _ev("Campaign", a.get("campaignName") or a["campaignId"], src),
                          _ev(f"CPL ({basis})", cpl_text, src), _ev(f"Spend ({basis})", round(spend, 2), src), _ev(f"Leads ({basis})", leads, src),
                          _ev("Account median CPL", round(median, 2), src), _ev("Threshold", round(threshold, 2), "ads_watchdog settings"),
                          _ev("Lifetime spend / leads", f"{_money(a['spend'])} / {a['leads']}", src), *ad_platforms, *platform_rows],
                payload={"title": f"Pause \"{a['adName']}\"", "adId": a["adId"], "adName": a["adName"], "campaignId": a["campaignId"],
                         "external": bool(a.get("external")),
                         "campaignName": a.get("campaignName"), "cpl": round(cpl, 2) if cpl is not None else None, "spend": round(spend, 2),
                         "leads": leads, "basis": basis, "medianCpl": round(median, 2)},
            ))

        # ---- 2. fatigue → notify linking to creative_studio
        week_ago, two_weeks = _closest(history, now - timedelta(days=7)), _closest(history, now - timedelta(days=14))
        for a in ads:
            if a["status"] != "ACTIVE" or a["impressions"] < cfg["minImpressionsForCtr"]:
                continue
            reasons: list[str] = []
            frequency = a["impressions"] / a["reach"] if a["reach"] else None
            if frequency is not None and frequency > cfg["frequencyMax"]:
                reasons.append(f"frequency {frequency:.1f} is above {cfg['frequencyMax']:g}")
            ctr_now = ctr_prev = None
            w1 = (week_ago or {}).get("ads", {}).get(a["adId"]) if week_ago else None
            w2 = (two_weeks or {}).get("ads", {}).get(a["adId"]) if two_weeks else None
            if w1 and w2:
                imp_now, imp_prev = a["impressions"] - _f(w1["impressions"]), _f(w1["impressions"]) - _f(w2["impressions"])
                if imp_now >= cfg["minImpressionsForCtr"] and imp_prev >= cfg["minImpressionsForCtr"]:
                    ctr_now = (a["clicks"] - _f(w1["clicks"])) / imp_now * 100
                    ctr_prev = (_f(w1["clicks"]) - _f(w2["clicks"])) / imp_prev * 100
                    if ctr_prev > 0 and (ctr_prev - ctr_now) / ctr_prev * 100 > cfg["ctrDropPct"]:
                        reasons.append(f"CTR fell from {ctr_prev:.2f}% to {ctr_now:.2f}% week on week")
            if not reasons:
                continue
            ctr_trend = f"{ctr_prev:.2f}% → {ctr_now:.2f}%" if ctr_now is not None and ctr_prev is not None else "needs 14 days of observations"
            out.append(ProposedAction(
                kind="notify", fingerprint=f"ads_fatigue:{a['adId']}:{week_key}", risk="low", confidence=0.75,
                target_type="meta_ad", target_id=a["adId"],
                rationale=f"\"{a['adName']}\" looks tired: {'; '.join(reasons)}. A fresh creative usually brings the cost back down.",
                evidence=[_ev("Ad", a["adName"], src), _ev("Frequency", round(frequency, 2) if frequency else "—", src),
                          _ev("Impressions / reach", f"{a['impressions']:,} / {a['reach']:,}", src), _ev("CTR trend (week on week)", ctr_trend, src),
                          _ev("Lifetime CTR", f"{a['clicks'] / a['impressions'] * 100:.2f}%", src), _ev("Spend", a["spend"], src)],
                payload={"title": f"Refresh the creative of \"{a['adName']}\"",
                         "body": (f"\"{a['adName']}\" ({a.get('campaignName') or 'campaign not named'}) shows ad fatigue: {'; '.join(reasons)}. "
                                  + _playbook(snapshot, "fatigue")),
                         "severity": "standard", "category": "campaigns", "href": "/agents?agent=creative_studio", "fixLabel": "Open Creative studio",
                         "agentTitle": self.title, "adId": a["adId"], "campaignId": a["campaignId"], "fatigue": True,
                         "meta": [{"label": "Frequency", "value": f"{frequency:.1f}" if frequency else "—"}, {"label": "CTR trend", "value": ctr_trend}]},
            ))

        # ---- 3. budget moves → change_budget
        budgets = snapshot.get("budgets") or {}
        cap = min(cfg["budgetMovePct"], _f(snapshot.get("maxBudgetChangePct")) or 20.0, 20.0)
        yesterday = _closest(history, now - timedelta(days=1), tolerance_hours=8)
        campaigns: dict[str, dict[str, Any]] = {}
        for a in ads:
            c = campaigns.setdefault(a["campaignId"], {"campaignId": a["campaignId"], "name": a.get("campaignName") or a["campaignId"], "spend": 0.0,
                                                       "leads": 0, "active": False, "spent24h": 0.0, "paced": yesterday is not None,
                                                       "platforms": {"facebook": [0.0, 0], "instagram": [0.0, 0]}})
            c["spend"] += a["spend"]
            c["leads"] += a["leads"]
            c["active"] = c["active"] or a["status"] == "ACTIVE"
            prev = (yesterday or {}).get("ads", {}).get(a["adId"]) if yesterday else None
            c["spent24h"] += a["spend"] - _f(prev.get("spend")) if prev else 0.0
            for p, v in (a.get("platforms") or {}).items():
                c["platforms"][p][0] += _f(v.get("spend"))
                c["platforms"][p][1] += int(_f(v.get("leads")))
        eligible = [c for cid, c in campaigns.items() if c["active"] and cid in budgets and c["spend"] >= cfg["minSpendForCpl"] and c["leads"] > 0]
        if len(eligible) >= 2 and cap > 0:
            for c in eligible:
                c["cpl"] = c["spend"] / c["leads"]
                c["budget"] = budgets[c["campaignId"]]
                c["pacing"] = c["spent24h"] / c["budget"] * 100 if c["paced"] and c["budget"] else None
                fb, ig = c["platforms"]["facebook"], c["platforms"]["instagram"]
                c["platform"] = "facebook" if fb[0] >= 0.9 * c["spend"] else "instagram" if ig[0] >= 0.9 * c["spend"] else "both"
            camp_median = statistics.median(c["cpl"] for c in eligible)
            cheaper_platform = None
            fb, ig = split.get("facebook") or {}, split.get("instagram") or {}
            if fb.get("cpl") and ig.get("cpl"):
                cheaper_platform = "facebook" if fb["cpl"] < ig["cpl"] else "instagram"
            margin = cfg["budgetMarginPct"] / 100
            cheap = [c for c in eligible if c["cpl"] <= camp_median * (1 - margin) and c["pacing"] is not None and c["pacing"] >= cfg["pacingMinPct"]]
            cheap.sort(key=lambda c: (c["cpl"], c["platform"] != cheaper_platform))
            dear = sorted([c for c in eligible if c["cpl"] >= camp_median * (1 + margin)], key=lambda c: -c["cpl"])
            for c, direction in ((cheap[0] if cheap else None, 1), (dear[0] if dear else None, -1)):
                if c is None:
                    continue
                new = round(c["budget"] * (1 + direction * cap / 100), 2)
                verb = "Raise" if direction > 0 else "Lower"
                why = (f"its CPL {_money(c['cpl'])} is {abs(c['cpl'] / camp_median - 1) * 100:.0f}% {'under' if direction > 0 else 'over'} the "
                       f"median of {_money(camp_median)} across {len(eligible)} live ad sets")
                if direction > 0:
                    why += f" and it spends {c['pacing']:.0f}% of its budget, so it is held back by the budget"
                if cheaper_platform:
                    why += f". {cheaper_platform.title()} is the cheaper platform overall"
                pacing = f"{c['pacing']:.0f}% ({_money(c['spent24h'])} in 24 h of {_money(c['budget'])})" if c["pacing"] is not None else "not measured yet (needs yesterday's run)"
                out.append(ProposedAction(
                    kind="change_budget", fingerprint=f"ads_budget:{c['campaignId']}:{today.isoformat()}", risk="high", confidence=0.7,
                    target_type="meta_campaign", target_id=c["campaignId"],
                    rationale=f"{verb} the daily budget of \"{c['name']}\" by {cap:g}%: {why}. Capped at ±{cap:g}% a day; Undo restores {_money(c['budget'])}.",
                    evidence=[_ev("Ad set (campaign)", c["name"], src), _ev("CPL", round(c["cpl"], 2), src), _ev("Median CPL of live ad sets", round(camp_median, 2), src),
                              _ev("Spend / leads (lifetime)", f"{_money(c['spend'])} / {c['leads']}", src), _ev("Pacing (spend vs budget)", pacing, src),
                              _ev("Daily budget before → after", f"{_money(c['budget'])} → {_money(new)}", "ads_optimization.daily_budget"),
                              _ev("Runs on", c["platform"], "ads_meta_ads.breakdowns.platform"), *platform_rows],
                    payload={"title": f"{verb} budget of \"{c['name']}\" {_money(c['budget'])} → {_money(new)}", "campaignId": c["campaignId"],
                             "campaignName": c["name"], "previousDailyBudget": c["budget"], "newDailyBudget": new,
                             "changePct": round(direction * cap, 1), "cpl": round(c["cpl"], 2), "medianCpl": round(camp_median, 2)},
                ))

        out.extend(self._spend_alerts(snapshot, cfg, now, ads))
        return out

    def _spend_alerts(self, snapshot: dict[str, Any], cfg: dict[str, Any], now: datetime, ads: list[dict[str, Any]]) -> list[ProposedAction]:
        """Spend spike and live lead ads with no lead in 24 h (both moved from ops_watchdog on 2026-12-25)."""
        out: list[ProposedAction] = []
        skip = set(snapshot.get("raisedByOpsWatchdog") or [])
        factor = cfg["spendSpikeFactor"]

        def alert(fp: str, title: str, body: str, *, severity: str, evidence: list[dict], rationale: str, confidence: float,
                  target: tuple[str, str] | None = None) -> None:
            if fp in skip:
                return
            out.append(ProposedAction(
                kind="notify", fingerprint=fp, rationale=rationale, evidence=evidence, confidence=confidence, risk="low",
                target_type=target[0] if target else None, target_id=target[1] if target else None,
                payload={"title": title, "body": body, "severity": severity, "category": "campaigns", "href": "/ads", "fixLabel": "Open Ads",
                         "meta": [{"label": e["label"], "value": str(e["value"])} for e in evidence[:4]], "agentTitle": self.title},
            ))

        # Spend spike (only with 7 days of readings).
        total = (snapshot.get("spendObservation") or {}).get("total")
        history = [(_dt(h.get("at")), h.get("totalSpend")) for h in snapshot.get("spendHistory") or []]
        history = [(at, float(v)) for at, v in history if at is not None and v is not None]
        if total is not None and history:
            week = [(at, v) for at, v in history if at <= now - timedelta(days=6, hours=12)]
            day = [(at, v) for at, v in history if now - timedelta(hours=27) <= at <= now - timedelta(hours=21)]
            if week and day:
                base_at, base_total = week[-1]
                day_at, day_total = min(day, key=lambda x: abs((now - x[0]) - timedelta(hours=24)))
                days = (now - base_at).total_seconds() / 86400
                last24 = (float(total) - day_total) * (24 * 3600 / max(1.0, (now - day_at).total_seconds()))
                avg = (float(total) - base_total) / days if days > 0 else 0.0
                if avg > 0 and last24 >= 0 and last24 > factor * avg:
                    src = "ads_meta_ads (lifetime spend read by ads_watchdog runs)"
                    alert(f"ads_spend_spike:{now.astimezone(IST).date().isoformat()}", "Meta ads spend is running hot",
                          f"Spend in the last 24 h is {_money(last24)}, {last24 / avg:.1f}× the 7-day daily average of {_money(avg)}. "
                          + _playbook(snapshot, "spend_spike"),
                          severity="high", confidence=0.8, rationale=f"Last-24 h spend is above {factor:g}× the 7-day average.",
                          evidence=[_ev("Spend, last 24 h", round(last24, 2), src), _ev("7-day daily average", round(avg, 2), src),
                                    _ev("Lifetime spend now", total, src), _ev("Observed since", base_at.isoformat(), src)])

        # Live lead-form ads with no lead in 24 h (only when the Meta data is fresh).
        last_ok = _dt(snapshot.get("lastSyncAt"))
        if last_ok and now - last_ok <= timedelta(hours=cfg["zeroLeadFreshHours"]):
            yesterday = (now.astimezone(IST) - timedelta(days=1)).date().isoformat()
            for a in ads:
                started = a.get("firstImpressionDate")
                if (a["status"] == "ACTIVE" and a.get("channel") == "lead_form" and a.get("leads24h") == 0
                        and started and started <= yesterday):
                    src = "ads_meta_ads + ads_leads"
                    alert(f"ads_zero_leads:{a['adId']}", f"No leads in 24 h from live ad \"{a['adName']}\"",
                          f"\"{a['adName']}\" ({a.get('campaignName') or 'campaign not named'}) is ACTIVE but brought no leads in the last "
                          "24 hours. " + _playbook(snapshot, "zero_leads"),
                          severity="standard", target=("meta_ad", a["adId"]), confidence=0.75,
                          rationale="Ad status ACTIVE, objective lead form, first impression before yesterday, 0 leads with created_time in the last 24 h.",
                          evidence=[_ev("Ad", a["adName"], src), _ev("Leads, last 24 h", 0, src), _ev("Leads, lifetime", a.get("leads", 0), src),
                                    _ev("First impression", started, src), _ev("Meta data synced", last_ok.isoformat(), src)])
        return out

    # -------------------------------------------------------------------------------------------- golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-02T02:30:00+00:00"

        def ad(i: int, spend: float, leads: int, **kw) -> dict[str, Any]:
            return {"adId": f"ad{i}", "adName": f"Ad {i}", "campaignId": f"{100 + i}", "campaignName": f"Campaign {i}", "status": "ACTIVE",
                    "channel": "lead_form", "firstImpressionDate": "2026-11-01", "spend": spend, "impressions": 20000, "reach": 10000,
                    "clicks": 300, "leads": leads, "platforms": {}, **kw}

        base = {"observedAt": now, "settings": DEFAULT_SETTINGS, "maxBudgetChangePct": 20, "budgets": {}, "platformSplit": {}, "history": []}
        ok = [ad(1, 1000, 10), ad(2, 1200, 10), ad(3, 900, 10)]
        spend_history = [{"at": f"2026-11-{day:02d}T02:30:00+00:00", "totalSpend": 1000.0 + (day - 25) * 100} for day in range(25, 31)]
        spend_history.append({"at": "2026-12-01T02:30:00+00:00", "totalSpend": 1600.0})
        return [
            {"name": "no data raises nothing", "input": {**base, "ads": []}, "expected": {"maxActions": 0}},
            {"name": "expensive ad is paused", "input": {**base, "ads": [*ok, ad(4, 5000, 10)]},
             "expected": {"fingerprints": ["ads_pause:ad4"], "kinds": ["pause_ad"]}},
            {"name": "ad without leads after a big spend", "input": {**base, "ads": [*ok, ad(5, 900, 0)]},
             "expected": {"fingerprints": ["ads_pause:ad5"]}},
            {"name": "too few ads for a median is quiet", "input": {**base, "ads": [ad(1, 1000, 10), ad(4, 5000, 10)]}, "expected": {"maxActions": 0}},
            {"name": "high frequency is fatigue", "input": {**base, "ads": [ad(6, 1000, 10, reach=4000)]},
             "expected": {"kinds": ["notify"], "maxActions": 1}},
            {"name": "spend spike over 1.5x the 7-day average", "input": {**base, "ads": [ad(1, 1000, 10)], "spendHistory": spend_history,
                                                                          "spendObservation": {"total": 1900.0}},
             "expected": {"fingerprints": ["ads_spend_spike:2026-12-02"], "kinds": ["notify"]}},
            {"name": "steady spend is not a spike", "input": {**base, "ads": [ad(1, 1000, 10)], "spendHistory": spend_history,
                                                              "spendObservation": {"total": 1700.0}},
             "expected": {"maxActions": 0}},
            {"name": "spike already raised by ops_watchdog today is not repeated",
             "input": {**base, "ads": [ad(1, 1000, 10)], "spendHistory": spend_history, "spendObservation": {"total": 1900.0},
                       "raisedByOpsWatchdog": ["ads_spend_spike:2026-12-02"]},
             "expected": {"maxActions": 0}},
            {"name": "live lead ad with no lead in 24 h", "input": {**base, "ads": [ad(7, 100, 1, leads24h=0)], "lastSyncAt": now},
             "expected": {"fingerprints": ["ads_zero_leads:ad7"], "kinds": ["notify"]}},
            {"name": "stale Meta data: no zero-lead alert", "input": {**base, "ads": [ad(7, 100, 1, leads24h=0)],
                                                                      "lastSyncAt": "2026-12-01T12:00:00+00:00"},
             "expected": {"maxActions": 0}},
        ]


def after_ads_sync(session_factory, settings, workspace_id: str, sync_run_id: str | None = None) -> str | None:
    """Queue and run ``ads_watchdog`` (event trigger) after a successful Meta ads sync, when the agent is on.

    Called from the ads sync job (already on the worker). Never raises: a broken agent must not fail the sync."""
    from app.core.tenancy import bind_workspace

    from . import runner

    try:
        with session_factory() as db:
            bind_workspace(db, workspace_id)
            row = runner.ensure_agents(db, workspace_id).get(AdsWatchdog.key)
            if row is None or not row.enabled or row.paused_reason:
                db.commit()
                return None
            run, created = runner.enqueue_run(db, workspace_id, AdsWatchdog.key, trigger="event", event_ref=sync_run_id)
            db.commit()
            run_id = run.id
        if not created:
            return None
        status = runner.run_job(session_factory, settings, run_id)
        _creative_studio_on_fatigue(session_factory, settings, workspace_id, run_id)
        return status
    except Exception:  # noqa: BLE001
        logger.exception("ads_watchdog after-sync run failed")
        return None


def _creative_studio_on_fatigue(session_factory, settings, workspace_id: str, watchdog_run_id: str) -> None:
    """When this watchdog run flagged ad fatigue, run ``creative_studio`` (if it is on) so new copy variants follow."""
    from app.core.tenancy import bind_workspace
    from app.models import AgentAction

    from . import runner

    with session_factory() as db:
        bind_workspace(db, workspace_id)
        flagged = db.scalar(select(AgentAction.id).where(AgentAction.run_id == watchdog_run_id, AgentAction.fingerprint.like("ads_fatigue:%")).limit(1))
        row = runner.ensure_agents(db, workspace_id).get("creative_studio")
        if flagged is None or row is None or not row.enabled or row.paused_reason:
            db.commit()
            return
        run, created = runner.enqueue_run(db, workspace_id, "creative_studio", trigger="event", event_ref=f"ads_fatigue:{watchdog_run_id}")
        db.commit()
        run_id = run.id
    if created:
        runner.run_job(session_factory, settings, run_id)
