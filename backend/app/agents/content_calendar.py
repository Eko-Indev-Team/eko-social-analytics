"""Weekly content calendar (added 2026-12-24).

Every Monday morning it drafts the week's posting plan from what worked: the best IST slots per platform (from the
engagement of past Instagram and Facebook posts, or default slots while there is too little history), the formats that
earned the most engagement, the content pillars rotated through the week, and the top posts worth re-using. It proposes
ONE plan; on approval the plan is shared with the team as an in-app task. Nothing is published or scheduled here.

This agent is the only one that decides what is posted and when (docs/AGENTS_PLAN.md §2b ②). Its slot knowledge lives
in ``content_slots`` (its own module): the Content scheduler schedules at the times of the approved plan, and in a week
without one at this agent's slots, and never picks a time itself.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.services.common import IST

from . import tools_growth  # noqa: F401  (registers the tools)
from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent
from .content_slots import DAY_NAMES, DEFAULT_SLOT_SETTINGS, _dt, _ev, best_slots, engagement_rate, load_slot_settings, read_post_history, slot_settings

PILLARS = (
    {"key": "opportunity", "theme": "Business opportunity", "idea": "Why open an SBI CSP with Eko: daily footfall, serving the village, a respected role."},
    {"key": "proof", "theme": "CSP story", "idea": "A real Eko CSP: who they are, what they do each day, what changed for them."},
    {"key": "howto", "theme": "How to apply", "idea": "Three steps to apply, the documents needed and the apply link."},
    {"key": "service", "theme": "Services explained", "idea": "One banking service a CSP offers (cash withdrawal, deposit, account opening) in 15 seconds."},
    {"key": "faq", "theme": "Answering comments", "idea": "Answer the most asked question from this week's comments."},
    {"key": "trust", "theme": "Trust & safety", "idea": "Eko is an authorised SBI business correspondent: how to spot fake offers."},
)
# Slot settings (postsPerWeek, defaultSlots, minPostsForSlots) are this agent's; the Content scheduler reads them.
DEFAULT_SETTINGS: dict[str, Any] = {**DEFAULT_SLOT_SETTINGS}
LOOKBACK_DAYS = 90


def week_start(now: datetime) -> datetime:
    """The Monday the plan covers: today when it is Monday (the scheduled run), else the next Monday (IST)."""
    local = now.astimezone(IST)
    ahead = 0 if local.weekday() == 0 else 7 - local.weekday()
    return (local + timedelta(days=ahead)).replace(hour=0, minute=0, second=0, microsecond=0)


def week_key(now: datetime) -> str:
    return week_start(now).date().isoformat()


def top_formats(posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[str, list[float]] = {}
    for p in posts:
        rate = engagement_rate(p)
        if rate is not None and p.get("type"):
            buckets.setdefault(p["type"], []).append(rate)
    return sorted(({"format": k, "avgRate": round(sum(v) / len(v), 2), "posts": len(v)} for k, v in buckets.items()),
                  key=lambda f: -f["avgRate"])


class ContentCalendar(Agent):
    key = "content_calendar"
    title = "Weekly content calendar"
    description = ("Decides what to post and when. Every Monday drafts the week's posting plan: best times per platform, the format "
                   "that works, a content pillar per day and the top posts worth re-using. You approve it, the team gets it as a task "
                   "and the Content scheduler schedules at those times. Nothing is posted here.")
    required_sources = ()
    optional_sources = ("instagram", "facebook_page")
    tools = ("share_content_plan",)
    default_schedule = "weekly mon 08:00"
    default_limits = {"max_actions_per_run": 1, "daily_action_cap": 2, "dedupe_hours": 24 * 6, "action_ttl_hours": 72}
    default_settings = DEFAULT_SETTINGS
    implemented = True
    trigger_label = "Mondays 08:00"
    minutes_saved_per_action = 45.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """The content pillars the week rotates through (theme + idea). Slot settings stay in settings."""
        return [{"kind": "playbook", "key": f"pillar.{p['key']}", "body": {"theme": p["theme"], "idea": p["idea"]}} for p in PILLARS]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        now = ctx.now
        history = read_post_history(ctx, now - timedelta(days=LOOKBACK_DAYS), now + timedelta(days=7))
        keep = ("instagram", "instagramPosts", "instagramScheduled", "facebookPages", "facebookPosts", "facebookScheduled", "notes")
        out: dict[str, Any] = {"observedAt": now.isoformat(), **{k: history.get(k) for k in keep}}
        out["settings"] = load_slot_settings(ctx.db)
        out["pillars"] = [{"key": k, "theme": str(b.get("theme") or k), "idea": str(b.get("idea") or "")}
                          for k, b in for_agent(ctx, self).bodies("pillar.").items()]
        for p in out.get("instagramPosts") or []:
            p["caption"] = (p.get("caption") or "")[:160]
        return out

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        cfg = slot_settings(snapshot.get("settings"))
        per_week = cfg["postsPerWeek"]
        min_posts = int(cfg["minPostsForSlots"])
        has_ig, has_fb = bool(snapshot.get("instagram")), bool(snapshot.get("facebookPages"))
        if not has_ig and not has_fb:
            return []
        ig_posts, fb_posts = snapshot.get("instagramPosts") or [], snapshot.get("facebookPosts") or []
        slots = {"instagram": best_slots(ig_posts, cfg["defaultSlots"]["instagram"], min_posts=min_posts),
                 "facebook": best_slots(fb_posts, cfg["defaultSlots"]["facebook"], min_posts=min_posts)}
        formats = top_formats(ig_posts)
        top = sorted((p for p in ig_posts if engagement_rate(p) is not None), key=lambda p: -(engagement_rate(p) or 0))[:3]

        pillars = [p for p in snapshot.get("pillars") or [] if isinstance(p, dict) and p.get("key")] or list(PILLARS)
        monday = week_start(now)
        earliest = now + timedelta(hours=1)
        days: list[dict[str, Any]] = []
        pillar_i = 0
        for platform, enabled in (("instagram", has_ig), ("facebook", has_fb)):
            if not enabled:
                continue
            wanted = max(0, min(7, int(per_week.get(platform) or 0)))
            used_days: set[int] = set()
            for s in slots[platform]["slots"]:
                if len(used_days) >= wanted:
                    break
                when = monday + timedelta(days=s["weekday"], hours=s["hour"], minutes=s.get("minute", 0))
                if s["weekday"] in used_days or when < earliest:
                    continue
                used_days.add(s["weekday"])
                pillar = pillars[pillar_i % len(pillars)]
                pillar_i += 1
                fmt = (formats[0]["format"] if formats and platform == "instagram" else ("IMAGE" if platform == "facebook" else "REELS"))
                reuse = top[(pillar_i - 1) % len(top)] if top and pillar["key"] == "proof" else None
                days.append({"date": when.date().isoformat(), "dayLabel": DAY_NAMES[s["weekday"]][:3], "time": f"{s['hour']:02d}:{s.get('minute', 0):02d}",
                             "platform": platform, "format": fmt, "theme": pillar["theme"], "idea": pillar["idea"], "pillar": pillar["key"],
                             "slotSource": slots[platform]["source"], "reusePermalink": (reuse or {}).get("permalink")})
        if not days:
            return []
        days.sort(key=lambda d: (d["date"], d["time"]))
        wk = week_key(now)
        label = f"{monday.strftime('%d %b')} – {(monday + timedelta(days=6)).strftime('%d %b %Y')}"
        evidence = [_ev("Instagram posts analysed", len(ig_posts), "instagram_media + insights"),
                    _ev("Facebook posts analysed", len(fb_posts), "facebook_posts"),
                    _ev("Instagram slots from", slots["instagram"]["source"], "engagement history"),
                    _ev("Facebook slots from", slots["facebook"]["source"], "engagement history")]
        if formats:
            evidence.append(_ev("Best format", f"{formats[0]['format']} ({formats[0]['avgRate']}% avg engagement, {formats[0]['posts']} posts)", "instagram insights"))
        summary = (f"{len(days)} posts for the week of {label}: "
                   f"{sum(d['platform'] == 'instagram' for d in days)} on Instagram, {sum(d['platform'] == 'facebook' for d in days)} on Facebook.")
        return [ProposedAction(
            kind="share_content_plan", fingerprint=f"content_plan:{wk}", risk="low", confidence=0.8 if slots["instagram"]["source"] == "history" else 0.6,
            target_type="content_week", target_id=wk,
            rationale=("Slots come from when past posts earned the most engagement" if "history" in (slots["instagram"]["source"], slots["facebook"]["source"])
                       else "Too little post history yet, so the plan uses the default slots") + "; the pillars rotate so the week covers opportunity, proof and how to apply.",
            evidence=evidence,
            payload={"title": f"Content plan: week of {label}", "weekLabel": label, "weekStart": wk, "summary": summary, "days": days,
                     "topFormats": formats[:3], "topPosts": [{"permalink": p.get("permalink"), "type": p.get("type"), "rate": engagement_rate(p),
                                                              "caption": (p.get("caption") or "")[:120]} for p in top],
                     "agentTitle": self.title},
        )]

    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-21T02:30:00+00:00"
        base = {"observedAt": now, "instagram": [{"id": "igc"}], "facebookPages": [{"id": "fbp"}], "instagramPosts": [], "facebookPosts": []}
        return [
            {"name": "plans next week from default slots", "input": base,
             "expected": {"fingerprints": ["content_plan:2026-12-21"], "kinds": ["share_content_plan"]}},
            {"name": "nothing connected → no plan", "input": {"observedAt": now}, "expected": {"maxActions": 0}},
        ]
