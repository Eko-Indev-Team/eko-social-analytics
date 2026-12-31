"""``content_scheduler`` — schedules the organic posts for Instagram and the Facebook Page (agent #7 in docs/AGENTS_PLAN.md).

It does not decide what is posted when: that is the Weekly content calendar's job (docs/AGENTS_PLAN.md §2b ②). Daily (and
on Run now) it:

1. reads **when** to post from the calendar (``content_slots.planned_times``): for a week with an approved content plan,
   the plan's days and times; for a week without one, the calendar's slot rule (best IST weekday × hour from the engagement
   of the last ``lookbackDays`` of posts, or the calendar's ``defaultSlots`` with too little history) and its
   ``postsPerWeek``. Times already covered by a scheduled post (``instagram_publications``, scheduled ``facebook_posts``)
   or by this agent's open proposals are skipped;
2. proposes, for each open time:
   * reposting the **top Instagram reel or post of the last 30 days** as a Facebook Page post
     (``schedule_facebook_post``): the picture when NADIA holds it as an uploaded asset, otherwise a text + link post to
     the permalink (Facebook needs an uploaded asset, not a URL);
   * an Instagram post (``schedule_instagram_post``) using a picture link from ``mediaLibrary``; with no unused picture,
     or no publishing permission, it becomes a team task (``create_task``).

Captions (since 2026-12-25, docs/AGENTS_PLAN.md §2b phase 3): this agent only schedules. It writes no caption; it uses a
caption the **Creative studio** wrote and a person approved (Creative studio's ``write_post_caption`` actions, status
done). A post without such a caption **waits**: the slot is published in the run snapshot as ``waitingForCaption`` (the
Creative studio reads it and drafts the caption, and the Ops watchdog flags it when the Creative studio is off). Each
approved caption is used once (``captionActionId`` on the scheduling proposal). Scheduling tools always need approval.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.models import AgentAction, InstagramPublication
from app.services.common import IST

from . import tools_content  # noqa: F401  (registers the tools)
from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent
# The slot knowledge belongs to the Weekly content calendar; these names are re-exported for older imports.
from .content_slots import (  # noqa: F401
    DAY_NAMES, DAYS, DEFAULT_SLOT_SETTINGS, EARLIEST, SLOT_GAP, _dt, _ev, _iso, approved_plans, best_slots, engagement_rate, free_times,
    load_slot_settings, parse_slot, planned_times, read_post_history, slot_label, slot_settings,
)

OPEN_STATUSES = ("proposed", "approved", "modified", "executing")
# A caption counts as used once a scheduling proposal carries it (a rejected post does not give its caption back).
CAPTION_USED = ("proposed", "approved", "modified", "executing", "done", "rejected")
CAPTION_WRITER = "creative_studio"
CAPTION_MAX_AGE_DAYS = 30
REPOST_BLOCKING = ("proposed", "approved", "modified", "executing", "done", "rejected")
TOP_WINDOW_DAYS = 30

DEFAULT_SETTINGS: dict[str, Any] = {
    "lookbackDays": 90,
    "horizonDays": 7,
    # The two caption keys below are kept only as the one-time seed for the Creative studio (they moved there, 2026-12-25).
    "repostTemplate": "{caption}\n\n▶ Watch it on our Instagram: {permalink}",
    "captionTemplates": [
        {"key": "csp_invite_en", "language": "en",
         "text": "Open an SBI Customer Service Point (CSP) in your village with Eko and serve your neighbours with banking every day. "
                 "Apply today: link in bio. #EkoIndia #SBICSP #DigitalIndia"},
        {"key": "csp_invite_hi", "language": "hi",
         "text": "Eko के साथ अपने गाँव में SBI ग्राहक सेवा केंद्र (CSP) खोलिए और हर दिन लोगों को बैंकिंग सेवा दीजिए। "
                 "आज ही आवेदन करें: लिंक bio में। #EkoIndia #SBICSP #DigitalIndia"},
        {"key": "csp_story_en", "language": "en",
         "text": "Meet the Eko CSPs who bring cash withdrawals, deposits and account opening to their village. {day_name} is a good day to start. "
                 "Link in bio. #EkoIndia #SBICSP"},
    ],
    # Public https picture/video links the team has approved for Instagram drafts: [{"url": "https://…", "type": "image"|"video"}].
    "mediaLibrary": [],
    # After each post goes live, the Kiosk website link (tagged with the platform and the post) as its first comment.
    # ``{link}`` is the tracked link. Instagram shows comment links as plain text (not clickable).
    "firstComment": {"enabled": True, "text": "Want to run your own Eko Kiosk and serve people in your area? Apply here: {link}"},
}


def first_comment_setting(db: Any) -> dict[str, Any] | None:
    """The content scheduler's first-comment setting ({enabled, text}), or None when it is off."""
    from sqlalchemy import select

    from app.models import Agent as AgentRow

    row = db.scalar(select(AgentRow).where(AgentRow.key == "content_scheduler"))
    value = settings_of(row).get("firstComment")
    if not isinstance(value, dict) or not value.get("enabled"):
        return None
    return value


# --------------------------------------------------------------------------------------------- helpers
def _fill(template: str, values: dict[str, Any]) -> str:
    """``{placeholder}`` substitution that leaves unknown placeholders as they are (never raises on a typo)."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def settings_of(agent_row: Any) -> dict[str, Any]:
    """This agent's own settings. Slot settings (postsPerWeek, defaultSlots, minPostsForSlots) are the calendar's: an older
    copy saved here is still read by ``content_slots.slot_settings`` as a fallback, never used directly."""
    stored = dict(getattr(agent_row, "settings", None) or {})
    return {**DEFAULT_SETTINGS, **stored}


class ContentScheduler(Agent):
    key = "content_scheduler"
    title = "Content scheduler"
    description = ("Schedules organic posts for Instagram and the Facebook Page at the times the Weekly content calendar set "
                   "(the approved weekly plan, else the calendar's slots): reuses the top Instagram reel or post as a Facebook post "
                   "and fills the planned times, always with a caption the Creative studio wrote and a person approved. "
                   "A post without one waits.")
    required_sources = ()
    optional_sources = ("instagram", "facebook_page")
    tools = ("schedule_instagram_post", "schedule_facebook_post", "create_task")
    default_schedule = "daily 07:00"
    default_autonomy = 1
    default_limits = {"max_actions_per_run": 12, "dedupe_hours": 168, "action_ttl_hours": 72}
    default_settings = {k: v for k, v in DEFAULT_SETTINGS.items() if k not in ("repostTemplate", "captionTemplates")}
    # Caption writing (templates, repost wording and the AI fallback) moved to the Creative studio.
    moved_settings_keys = {k: "creative_studio" for k in ("repostTemplate", "captionTemplates", "ai", "aiModel")}
    implemented = True
    trigger_label = "Daily 07:00 IST + manual"
    minutes_saved_per_action = 15.0

    # ------------------------------------------------------------------------------------------------ collect
    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """How approved captions are used. The caption templates moved to the Creative studio's knowledge base."""
        return [{"kind": "rule", "key": "rule.caption_use",
                 "body": {"source": CAPTION_WRITER, "maxAgeDays": CAPTION_MAX_AGE_DAYS, "waitWithoutCaption": True}}]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        cfg = {k: v for k, v in settings_of(ctx.agent).items() if k not in ("repostTemplate", "captionTemplates")}
        kb = for_agent(ctx, self)
        use = {"maxAgeDays": CAPTION_MAX_AGE_DAYS, **(kb.body("rule.caption_use", {}) or {})}
        lookback = max(14, min(180, int(cfg.get("lookbackDays") or 90)))
        horizon = max(1, min(14, int(cfg.get("horizonDays") or 7)))
        since, until = now - timedelta(days=lookback), now + timedelta(days=horizon)
        history = read_post_history(ctx, since, until)
        notes = list(history["notes"])
        ig_posts, fb_links = history["instagramPosts"], history["facebookLinks"]
        plans = approved_plans(db, now, horizon)
        notes.append(("Times follow the approved content plan for the week(s) of " + ", ".join(sorted(plans)) + "; other days use the "
                      "content calendar's slots.") if plans else "No approved content plan for these days: times use the content calendar's slots.")
        used_urls = {str(i.get("url")) for p in db.scalars(select(InstagramPublication).where(InstagramPublication.created_at >= now - timedelta(days=180)))
                     for i in (p.items or []) if isinstance(i, dict) and i.get("url")}

        mine = list(db.scalars(select(AgentAction).where(AgentAction.agent_key == self.key, AgentAction.created_at >= now - timedelta(days=60))))
        open_actions = []
        reposted: set[str] = set()
        used_captions: set[str] = set()
        for a in mine:
            payload = a.final_payload if a.final_payload is not None else (a.payload or {})
            if a.status in OPEN_STATUSES and payload.get("scheduledAt"):
                open_actions.append({"id": a.id, "kind": a.kind, "platform": payload.get("platform"), "scheduledAt": payload.get("scheduledAt")})
            if a.kind == "schedule_facebook_post" and a.target_type == "instagram_media" and a.status in REPOST_BLOCKING and a.target_id:
                reposted.add(a.target_id)
            if payload.get("mediaUrl") and a.status in (*OPEN_STATUSES, "done"):
                used_urls.add(str(payload["mediaUrl"]))
            if payload.get("captionActionId") and a.status in CAPTION_USED:
                used_captions.add(str(payload["captionActionId"]))
        for p in ig_posts:  # already on the Page (by link or in the text), whoever posted it
            if p["permalink"] and any(p["permalink"] in text for text in fb_links):
                reposted.add(p["id"])

        library = [{"url": str(i.get("url")), "type": "video" if i.get("type") == "video" else "image"}
                   for i in (cfg.get("mediaLibrary") or []) if isinstance(i, dict) and str(i.get("url") or "").startswith("https://")]
        # Captions the Creative studio wrote and a person approved (its published output), not used by a post yet.
        captions = []
        max_age = max(1, min(180, int(use.get("maxAgeDays") or CAPTION_MAX_AGE_DAYS)))
        for a in db.scalars(select(AgentAction).where(AgentAction.agent_key == CAPTION_WRITER, AgentAction.kind == "write_post_caption",
                                                      AgentAction.status == "done", AgentAction.decided_by.is_not(None),
                                                      AgentAction.created_at >= now - timedelta(days=max_age))
                            .order_by(AgentAction.decided_at, AgentAction.id)):
            payload = a.final_payload if a.final_payload is not None else (a.payload or {})
            text = str(payload.get("caption") or "").strip()
            if a.id in used_captions or not text or payload.get("platform") not in ("instagram", "facebook"):
                continue
            captions.append({"actionId": a.id, "platform": payload["platform"], "caption": text, "language": payload.get("language"),
                             "sourceMediaId": payload.get("sourceMediaId"), "connectionId": payload.get("connectionId"),
                             "pageId": payload.get("pageId")})
        return {"observedAt": now.isoformat(), "settings": cfg, "slotSettings": load_slot_settings(db), "contentPlans": plans,
                "lookbackDays": lookback, "horizonDays": horizon, "approvedCaptions": captions,
                "instagram": history["instagram"], "instagramPosts": ig_posts, "instagramScheduled": history["instagramScheduled"],
                "facebookPages": history["facebookPages"], "facebookPosts": history["facebookPosts"],
                "facebookScheduled": history["facebookScheduled"], "openActions": open_actions, "reposted": sorted(reposted),
                "mediaLibrary": [i for i in library if i["url"] not in used_urls], "notes": notes}

    # --------------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        horizon = int(snapshot.get("horizonDays") or 7)
        # When to post is the content calendar's decision (its settings; older values saved here are a fallback).
        slots_cfg = slot_settings(snapshot.get("slotSettings"), snapshot.get("settings"))
        min_posts = int(slots_cfg["minPostsForSlots"])
        per_week = slots_cfg["postsPerWeek"]
        defaults = slots_cfg["defaultSlots"]
        plans = {k: v for k, v in (snapshot.get("contentPlans") or {}).items() if isinstance(v, list)}
        captions = [c for c in snapshot.get("approvedCaptions") or [] if isinstance(c, dict) and c.get("caption")]
        taken_captions: set[str] = set()
        waiting: list[dict[str, Any]] = []

        def take_caption(platform: str, *, source_media: str | None = None, connection: str | None = None) -> dict[str, Any] | None:
            for c in captions:
                if c["actionId"] in taken_captions or c["platform"] != platform:
                    continue
                if platform == "facebook" and c.get("sourceMediaId") != source_media:
                    continue
                if platform == "instagram" and c.get("connectionId") not in (None, connection):
                    continue
                taken_captions.add(c["actionId"])
                return c
            return None

        out: list[ProposedAction] = []
        open_by_platform: dict[str, list[datetime]] = {"instagram": [], "facebook": []}
        for a in snapshot.get("openActions") or []:
            at = _dt(a.get("scheduledAt"))
            if at and a.get("platform") in open_by_platform:
                open_by_platform[a["platform"]].append(at)

        def occupied(platform: str, scheduled: list[str | None]) -> list[datetime]:
            times = [t for t in (_dt(s) for s in scheduled) if t] + open_by_platform[platform]
            return [t for t in times if now <= t <= now + timedelta(days=horizon)]

        def times_for(platform: str, best: dict[str, Any], taken: list[datetime]) -> list[tuple[datetime, dict]]:
            return planned_times(platform, now=now, horizon_days=horizon, plans=plans, best=best,
                                 per_week=int(per_week.get(platform) or 0), occupied=taken)

        def slot_evidence(platform: str, best: dict[str, Any], slot: dict[str, Any], taken: list[datetime], source: str) -> list[dict]:
            ev = [_ev("Slot (IST)", f"{DAY_NAMES[slot['weekday']]} {slot['hour']:02d}:{slot.get('minute', 0):02d}", source)]
            if slot.get("fromPlan"):
                ev.append(_ev("Slot from", f"approved content plan, week of {slot['fromPlan']}", "content_calendar"))
                if slot.get("theme"):
                    ev.append(_ev("Planned theme", f"{slot['theme']}: {slot.get('idea') or ''}".strip(), "content_calendar"))
            elif best["source"] == "history" and slot.get("avgRate") is not None:
                ev.append(_ev("Avg engagement rate in this slot", f"{slot['avgRate']}%", source))
                ev.append(_ev("Posts in this slot", slot["posts"], source))
            else:
                ev.append(_ev("Slot from", f"default slots (only {best['postsUsed']} rated post(s) in {snapshot.get('lookbackDays', 90)} days)",
                              "content_calendar settings"))
            ev.append(_ev(f"Scheduled {platform} posts, next {horizon} days", len(taken), source))
            ev.append(_ev("Target posts per week", per_week.get(platform), "content_calendar settings"))
            return ev

        # ---------------------------------------------------------------------- Facebook: repost top Instagram items
        pages = [p for p in snapshot.get("facebookPages") or [] if p.get("canPublish")]
        if pages:
            page = pages[0]
            taken = occupied("facebook", snapshot.get("facebookScheduled") or [])
            best = best_slots(snapshot.get("facebookPosts") or [], defaults.get("facebook") or [], min_posts=min_posts)
            times = times_for("facebook", best, taken)
            reposted = set(snapshot.get("reposted") or [])
            recent = [p for p in snapshot.get("instagramPosts") or []
                      if p.get("permalink") and p["id"] not in reposted and p.get("interactions") is not None
                      and (_dt(p.get("postedAt")) or now) >= now - timedelta(days=TOP_WINDOW_DAYS)]
            recent.sort(key=lambda p: (-(p["interactions"] or 0), -(p.get("reach") or 0), p["id"]))
            for (when, slot), item in zip(times, recent):
                local = when.astimezone(IST)
                is_reel = item.get("type") in ("REELS", "VIDEO", "REEL")
                approved = take_caption("facebook", source_media=item["id"])
                if approved is None:  # no caption from the Creative studio yet: the post waits
                    waiting.append({"platform": "facebook", "pageId": page["id"], "pageName": page["name"], "scheduledAt": when.isoformat(),
                                    "dayName": DAY_NAMES[local.weekday()], "sourceMediaId": item["id"], "sourcePermalink": item["permalink"],
                                    "sourceCaption": (item.get("caption") or "").strip()[:1000], "slotKey": f"fb:{page['id']}:{item['id']}"})
                    continue
                caption = approved["caption"]
                use_asset = bool(item.get("assetId")) and not is_reel
                src = "instagram_media + instagram_media_insights"
                rate = engagement_rate(item)
                out.append(ProposedAction(
                    kind="schedule_facebook_post", fingerprint=f"fb_slot:{page['id']}:{local.strftime('%Y-%m-%dT%H')}",
                    target_type="instagram_media", target_id=item["id"], risk="medium", confidence=0.7 if best["source"] == "history" else 0.55,
                    rationale=(f"The Facebook Page has {len(taken)} post(s) scheduled for the next {horizon} days against a target of "
                               f"{per_week.get('facebook')} a week. The best open slot is {DAY_NAMES[local.weekday()]} {local:%H:%M} IST "
                               f"({'from the approved content plan' if slot.get('fromPlan') else 'from past engagement' if best['source'] == 'history' else 'default slot: not enough Facebook history'}). "
                               f"The top Instagram {'reel' if is_reel else 'post'} of the last {TOP_WINDOW_DAYS} days had {item['interactions']} "
                               "interactions, so it is reused here with the caption the Creative studio wrote and a person approved. "
                               + ("Its picture is reused from NADIA's uploads." if use_asset else
                                  "Facebook needs an uploaded file for media, so this is a text post linking to the Instagram original.")),
                    evidence=[*slot_evidence("facebook", best, slot, taken, "facebook_posts"),
                              _ev("Instagram item", item["permalink"], src), _ev("Interactions", item["interactions"], src),
                              _ev("Reach", item.get("reach") if item.get("reach") is not None else "not synced", src),
                              _ev("Engagement rate", f"{rate}%" if rate is not None else "—", src),
                              _ev("Caption", f"approved Creative studio caption ({approved['actionId']})", "agent_actions (creative_studio)")],
                    payload={"platform": "facebook", "title": f"Facebook post {local:%a %d %b, %H:%M} IST", "pageId": page["id"],
                             "pageName": page["name"], "caption": caption, "link": None if use_asset else item["permalink"],
                             "imageAssetId": item["assetId"] if use_asset else None, "scheduledAt": when.isoformat(),
                             "sourceMediaId": item["id"], "sourcePermalink": item["permalink"], "captionActionId": approved["actionId"],
                             "slotSource": best["source"], "agentTitle": self.title},
                ))
            for when, slot in times[len(recent):]:  # gaps with nothing left to repost → a task for the team
                local = when.astimezone(IST)
                out.append(ProposedAction(
                    kind="create_task", fingerprint=f"fb_task:{page['id']}:{local.strftime('%Y-%m-%dT%H')}", risk="low", confidence=0.6,
                    rationale=(f"The Facebook Page needs a post on {DAY_NAMES[local.weekday()]} {local:%H:%M} IST to reach "
                               f"{per_week.get('facebook')} a week, and there is no Instagram item from the last {TOP_WINDOW_DAYS} days left to reuse."),
                    evidence=slot_evidence("facebook", best, slot, taken, "facebook_posts"),
                    payload={"platform": "facebook", "title": f"Facebook Page post needed for {local:%a %d %b, %H:%M} IST",
                             "body": (f"Write and schedule a Facebook Page post for {local:%A %d %B, %H:%M} IST on \"{page['name']}\". "
                                      "There is no recent Instagram post left to reuse."),
                             "href": "/facebook/posts", "scheduledAt": when.isoformat(), "agentTitle": self.title},
                ))

        # ---------------------------------------------------------------------- Instagram: fill gaps with drafts
        accounts = [a for a in snapshot.get("instagram") or [] if a.get("status") in ("connected", "error")]
        if accounts:
            account = next((a for a in accounts if a.get("canPublish")), accounts[0])
            taken = occupied("instagram", snapshot.get("instagramScheduled") or [])
            best = best_slots(snapshot.get("instagramPosts") or [], defaults.get("instagram") or [], min_posts=min_posts)
            times = times_for("instagram", best, taken)
            library = list(snapshot.get("mediaLibrary") or [])
            media_index = 0
            for when, slot in times:
                local = when.astimezone(IST)
                stamp = local.strftime("%Y-%m-%dT%H")
                evidence = slot_evidence("instagram", best, slot, taken, "instagram_media + instagram_media_insights")
                why = (f"Instagram has {len(taken)} post(s) scheduled for the next {horizon} days against a target of {per_week.get('instagram')} "
                       f"a week. {DAY_NAMES[local.weekday()]} {local:%H:%M} IST is "
                       f"{'in the approved content plan' + (' (' + str(slot.get('theme')) + ')' if slot.get('theme') else '') if slot.get('fromPlan') else 'one of the best slots from past engagement' if best['source'] == 'history' else 'a default slot (not enough Instagram history)'}.")
                media = library[media_index] if media_index < len(library) else None
                if account.get("canPublish") and media:
                    approved = take_caption("instagram", connection=account["id"])
                    if approved is None:  # no caption from the Creative studio yet: the post waits (its picture stays free)
                        waiting.append({"platform": "instagram", "connectionId": account["id"], "account": f"@{account['username']}",
                                        "scheduledAt": when.isoformat(), "dayName": DAY_NAMES[local.weekday()],
                                        "theme": slot.get("theme"), "idea": slot.get("idea"), "slotKey": f"ig:{account['id']}:{stamp}"})
                        continue
                    media_index += 1
                    out.append(ProposedAction(
                        kind="schedule_instagram_post", fingerprint=f"ig_slot:{account['id']}:{stamp}", risk="medium",
                        confidence=0.65 if best["source"] == "history" else 0.5, target_type="instagram_connection", target_id=account["id"],
                        rationale=why + " The caption is the one the Creative studio wrote and a person approved.",
                        evidence=[*evidence, _ev("Media", media["url"], "content_scheduler settings (mediaLibrary)"),
                                  _ev("Caption", f"approved Creative studio caption ({approved['actionId']})", "agent_actions (creative_studio)")],
                        payload={"platform": "instagram", "title": f"Instagram post {local:%a %d %b, %H:%M} IST", "connectionId": account["id"],
                                 "account": f"@{account['username']}", "caption": approved["caption"], "mediaUrl": media["url"],
                                 "mediaType": media["type"], "scheduledAt": when.isoformat(), "captionActionId": approved["actionId"],
                                 "slotSource": best["source"], "agentTitle": self.title},
                    ))
                else:
                    reason = ("the account was connected without the publishing permission" if not account.get("canPublish")
                              else "there is no unused picture in the media library")
                    out.append(ProposedAction(
                        kind="create_task", fingerprint=f"ig_task:{account['id']}:{stamp}", risk="low", confidence=0.6,
                        target_type="instagram_connection", target_id=account["id"],
                        rationale=why + f" NADIA cannot schedule it itself because {reason}, so this is a task for the team.",
                        evidence=evidence,
                        payload={"platform": "instagram", "title": f"Instagram post needed for {local:%a %d %b, %H:%M} IST",
                                 "body": (f"Schedule an Instagram post on @{account['username']} for {local:%A %d %B, %H:%M} IST "
                                          f"({reason}). Use a caption the Creative studio wrote and a person approved."),
                                 "href": "/instagram/publish", "scheduledAt": when.isoformat(), "agentTitle": self.title},
                    ))
        # Published for the Creative studio (it drafts these captions) and the Ops watchdog (it flags them while the studio is off).
        snapshot["waitingForCaption"] = waiting
        if waiting:
            notes = snapshot.setdefault("notes", [])
            notes.append(f"{len(waiting)} post(s) wait for a caption from the Creative studio (approved by a person) before they can be scheduled.")
        return out

    def after_run_events(self, snapshot: dict[str, Any]) -> list[str]:
        """Wake the Creative studio when posts wait for captions (it otherwise runs weekly)."""
        return ["post.caption_needed"] if snapshot.get("waitingForCaption") else []

    # ------------------------------------------------------------------------------------------ golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-02T01:30:00+00:00"  # Wed 07:00 IST
        base = {"observedAt": now, "settings": DEFAULT_SETTINGS, "lookbackDays": 90, "horizonDays": 7, "instagram": [], "instagramPosts": [],
                "instagramScheduled": [], "facebookPages": [], "facebookPosts": [], "facebookScheduled": [], "openActions": [], "reposted": [],
                "mediaLibrary": []}
        ig = {"id": "igc_eval", "username": "eval", "status": "connected", "followers": 1000, "canPublish": True}
        page = {"id": "fbpg_eval", "name": "Eval Page", "status": "connected", "followers": 500, "canPublish": True}
        ig_caption = [{"actionId": f"aga_cap_{i}", "platform": "instagram", "caption": f"Approved caption {i}", "connectionId": None}
                      for i in range(4)]
        fb_caption = [{"actionId": "aga_cap_fb", "platform": "facebook", "caption": "Top reel, now on Facebook", "sourceMediaId": "igm_eval_top"}]
        top = {"id": "igm_eval_top", "igMediaId": "1", "connectionId": "igc_eval", "type": "REELS", "caption": "Top reel",
               "permalink": "https://www.instagram.com/reel/EVAL/", "postedAt": "2026-11-28T13:30:00+00:00", "reach": 2000, "interactions": 300,
               "followers": 1000, "assetId": None}
        return [
            {"name": "nothing connected raises nothing", "input": base, "expected": {"maxActions": 0}},
            {"name": "Instagram without media becomes tasks", "input": {**base, "instagram": [ig]},
             "expected": {"kinds": ["create_task"], "maxActions": 4}},
            {"name": "Instagram with media and approved captions schedules posts",
             "input": {**base, "instagram": [ig], "approvedCaptions": ig_caption,
                       "mediaLibrary": [{"url": f"https://cdn.example.com/{i}.jpg", "type": "image"} for i in range(4)]},
             "expected": {"kinds": ["schedule_instagram_post"], "maxActions": 4}},
            {"name": "without an approved caption the post waits",
             "input": {**base, "instagram": [ig], "mediaLibrary": [{"url": "https://cdn.example.com/0.jpg", "type": "image"}]},
             "expected": {"maxActions": 0}},
            {"name": "top reel is reposted to the Facebook Page", "input": {**base, "facebookPages": [page], "instagramPosts": [top],
                                                                             "approvedCaptions": fb_caption},
             "expected": {"kinds": ["schedule_facebook_post", "create_task"], "maxActions": 3}},
            {"name": "approved weekly plan sets the times",
             "input": {**base, "instagram": [ig], "contentPlans": {"2026-11-30": [
                 {"date": "2026-12-03", "time": "10:30", "platform": "instagram", "theme": "How to apply"},
                 {"date": "2026-12-05", "time": "17:00", "platform": "instagram", "theme": "CSP story"}]}},
             # Wed-Sun follow the plan; Mon 7 and Tue 8 Dec (next week, no plan yet) get the calendar's slot rule: one default slot.
             "expected": {"fingerprints": ["ig_task:igc_eval:2026-12-03T10", "ig_task:igc_eval:2026-12-05T17", "ig_task:igc_eval:2026-12-08T19"],
                          "maxActions": 3}},
            {"name": "already reposted reel is not proposed again",
             "input": {**base, "facebookPages": [page], "instagramPosts": [top], "reposted": ["igm_eval_top"]},
             "expected": {"kinds": ["create_task"], "maxActions": 3}},
        ]
