"""``content_scheduler`` — the organic calendar for Instagram and the Facebook Page (agent #7 in docs/AGENTS_PLAN.md).

Daily (and on Run now) it:

1. works out the **best posting slots** per platform (IST weekday × hour) from the engagement rate of the last
   ``lookbackDays`` (default 90) of posts: Instagram media + their synced insights (``instagram_media``,
   ``instagram_media_insights``), Facebook Page posts (``facebook_posts``). With fewer than ``minPostsForSlots`` posts it
   falls back to the editable ``defaultSlots`` and says so;
2. finds **gaps** in the next 7 days of each calendar: target ``postsPerWeek`` minus what is already scheduled
   (``instagram_publications``, scheduled ``facebook_posts``) and what this agent already proposed;
3. proposes:
   * reposting the **top Instagram reel or post of the last 30 days** as a Facebook Page post
     (``schedule_facebook_post``): the caption with the ``repostTemplate`` tweak, the picture when NADIA holds it as an
     uploaded asset, otherwise a text + link post to the permalink (Facebook needs an uploaded asset, not a URL);
   * filling Instagram gaps with a draft from the caption template library (``schedule_instagram_post``) using a
     picture link from ``mediaLibrary``; with no unused picture, or no publishing permission, it becomes a team task
     (``create_task``).

Text comes from editable templates in the agent settings; numbers from the tables above. Scheduling tools always need
approval. AI (exception only, ``ai`` setting) writes an Instagram caption only when no caption template fits: the library
is empty or every template fails a blocking ``compliance_guard`` rule. The AI caption is checked by the same rules.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.models import (
    AgentAction, FacebookPage, FacebookPost, InstagramConnection, InstagramMedia, InstagramMediaInsight, InstagramPublication,
    InstagramPublishAsset,
)
from app.models.enums import IgConnectionStatus
from app.services.common import IST

from . import tools_content  # noqa: F401  (registers the tools)
from .base import Agent, AgentContext, ProposedAction

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
INSIGHT_METRICS = ("reach", "total_interactions", "likes", "comments", "shares", "saved")
OPEN_STATUSES = ("proposed", "approved", "modified", "executing")
REPOST_BLOCKING = ("proposed", "approved", "modified", "executing", "done", "rejected")
SLOT_GAP = timedelta(hours=3)      # two posts on one platform are kept at least this far apart
EARLIEST = timedelta(hours=1)      # never propose a slot sooner than this
TOP_WINDOW_DAYS = 30

DEFAULT_SETTINGS: dict[str, Any] = {
    "postsPerWeek": {"instagram": 4, "facebook": 3},
    "defaultSlots": {"instagram": ["tue 19:00", "thu 19:00", "sat 11:00", "sun 18:00"],
                     "facebook": ["mon 13:00", "wed 13:00", "fri 18:00"]},
    "lookbackDays": 90,
    "minPostsForSlots": 8,
    "horizonDays": 7,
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
}


# --------------------------------------------------------------------------------------------- helpers
def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


def _fill(template: str, values: dict[str, Any]) -> str:
    """``{placeholder}`` substitution that leaves unknown placeholders as they are (never raises on a typo)."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def parse_slot(text: str) -> tuple[int, int, int] | None:
    """``"tue 19:00"`` → (weekday, hour, minute) or None."""
    m = re.fullmatch(r"\s*([a-z]{3})\w*\s+(\d{1,2}):(\d{2})\s*", str(text).lower())
    if not m or m.group(1) not in DAYS or not (0 <= int(m.group(2)) < 24 and 0 <= int(m.group(3)) < 60):
        return None
    return DAYS.index(m.group(1)), int(m.group(2)), int(m.group(3))


def slot_label(weekday: int, hour: int, minute: int = 0) -> str:
    return f"{DAYS[weekday]} {hour:02d}:{minute:02d}"


def settings_of(agent_row: Any) -> dict[str, Any]:
    stored = dict(getattr(agent_row, "settings", None) or {})
    merged = {**DEFAULT_SETTINGS, **stored}
    for key in ("postsPerWeek", "defaultSlots"):
        merged[key] = {**DEFAULT_SETTINGS[key], **(stored.get(key) or {})}
    return merged


def engagement_rate(post: dict[str, Any]) -> float | None:
    interactions, reach = post.get("interactions"), post.get("reach")
    if interactions is None:
        return None
    if reach:
        return round(interactions / reach * 100, 3)
    if post.get("followers"):
        return round(interactions / post["followers"] * 100, 3)
    return None


def best_slots(posts: list[dict[str, Any]], defaults: list[str], *, min_posts: int) -> dict[str, Any]:
    """Rank IST weekday × hour buckets by mean engagement rate. Too little data → the default slots (and say so)."""
    rated = []
    for p in posts:
        at, rate = _dt(p.get("postedAt")), engagement_rate(p)
        if at is not None and rate is not None:
            local = at.astimezone(IST)
            rated.append((local.weekday(), local.hour, rate))
    default_slots = [s for s in (parse_slot(d) for d in defaults) if s]
    if len(rated) < max(1, min_posts):
        return {"source": "defaults", "postsUsed": len(rated), "slots": [
            {"weekday": d, "hour": h, "minute": mi, "label": slot_label(d, h, mi), "avgRate": None, "posts": 0} for d, h, mi in default_slots]}
    buckets: dict[tuple[int, int], list[float]] = {}
    for weekday, hour, rate in rated:
        buckets.setdefault((weekday, hour), []).append(rate)
    ranked = sorted(buckets.items(), key=lambda kv: (-(sum(kv[1]) / len(kv[1])), -len(kv[1]), kv[0]))
    slots = [{"weekday": d, "hour": h, "minute": 0, "label": slot_label(d, h), "avgRate": round(sum(r) / len(r), 2), "posts": len(r)}
             for (d, h), r in ranked]
    seen = {(s["weekday"], s["hour"]) for s in slots}
    slots += [{"weekday": d, "hour": h, "minute": mi, "label": slot_label(d, h, mi), "avgRate": None, "posts": 0}
              for d, h, mi in default_slots if (d, h) not in seen]
    return {"source": "history", "postsUsed": len(rated), "slots": slots}


def free_times(slots: list[dict[str, Any]], occupied: list[datetime], now: datetime, horizon_days: int, wanted: int) -> list[tuple[datetime, dict]]:
    """Concrete times in the next ``horizon_days`` for the ranked slots, at least ``SLOT_GAP`` from anything scheduled."""
    if wanted <= 0:
        return []
    local_now = now.astimezone(IST)
    taken = list(occupied)
    out: list[tuple[datetime, dict]] = []
    for slot in slots:
        for offset in range(horizon_days + 1):
            day = (local_now + timedelta(days=offset)).date()
            if day.weekday() != slot["weekday"]:
                continue
            when = datetime(day.year, day.month, day.day, slot["hour"], slot.get("minute", 0), tzinfo=IST)
            # A slot too close today recurs a week later, up to EARLIEST past the horizon: still allowed, or the slot is lost
            # for that hour every week (the agent proposed one post too few).
            if when < now + EARLIEST or when > now + timedelta(days=horizon_days) + EARLIEST:
                continue
            if any(abs(when - t) < SLOT_GAP for t in taken):
                continue
            out.append((when, slot))
            taken.append(when)
            break
        if len(out) >= wanted:
            break
    return sorted(out, key=lambda x: x[0])


class ContentScheduler(Agent):
    key = "content_scheduler"
    title = "Content scheduler"
    description = ("Organic calendar for Instagram and the Facebook Page: best posting times from past engagement, reuses the top "
                   "Instagram reel or post as a Facebook post, fills calendar gaps with drafts from the caption templates, and "
                   "schedules the approved ones.")
    required_sources = ()
    optional_sources = ("instagram", "facebook_page")
    tools = ("schedule_instagram_post", "schedule_facebook_post", "create_task")
    default_schedule = "daily 07:00"
    default_autonomy = 1
    default_limits = {"max_actions_per_run": 12, "dedupe_hours": 168, "action_ttl_hours": 72}
    default_settings = {**DEFAULT_SETTINGS, "ai": True}
    implemented = True
    ai_capable = True
    trigger_label = "Daily 07:00 IST + manual"
    minutes_saved_per_action = 15.0

    # ------------------------------------------------------------------------------------------------ collect
    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        from app.services.instagram.publishing import has_publish_scope

        db, now = ctx.db, ctx.now
        cfg = settings_of(ctx.agent)
        lookback = max(14, min(180, int(cfg.get("lookbackDays") or 90)))
        horizon = max(1, min(14, int(cfg.get("horizonDays") or 7)))
        since, until = now - timedelta(days=lookback), now + timedelta(days=horizon)
        notes: list[str] = []

        # Instagram accounts, media and their latest insights.
        conns = list(db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected)
                                .order_by(InstagramConnection.id)))
        instagram = [{"id": c.id, "username": c.username, "status": str(getattr(c.status, "value", c.status)), "followers": c.followers_count,
                      "canPublish": c.status == IgConnectionStatus.connected and has_publish_scope(c.granted_scopes)} for c in conns]
        followers = {c.id: c.followers_count for c in conns}
        media = list(db.scalars(select(InstagramMedia).where(InstagramMedia.connection_id.in_([c.id for c in conns]),
                                                             InstagramMedia.removed_at.is_(None), InstagramMedia.posted_at >= since)
                                .order_by(InstagramMedia.posted_at))) if conns else []
        latest: dict[str, dict[str, int]] = {}
        if media:
            for row in db.scalars(select(InstagramMediaInsight).where(
                    InstagramMediaInsight.media_id.in_([m.id for m in media]), InstagramMediaInsight.status == "ok",
                    InstagramMediaInsight.metric.in_(INSIGHT_METRICS)).order_by(InstagramMediaInsight.captured_at)):
                latest.setdefault(row.media_id, {})[row.metric] = int(row.value or 0)
        assets = {}
        published = list(db.scalars(select(InstagramPublication).where(InstagramPublication.ig_media_id.in_([m.ig_media_id for m in media])))) if media else []
        asset_ids = {(p.items or [{}])[0].get("asset_id") for p in published if p.kind == "image" and p.items}
        existing_assets = set(db.scalars(select(InstagramPublishAsset.id).where(InstagramPublishAsset.id.in_([a for a in asset_ids if a])))) if asset_ids else set()
        for p in published:
            first = (p.items or [{}])[0]
            if p.kind == "image" and first.get("asset_id") in existing_assets:
                assets[p.ig_media_id] = first["asset_id"]
        ig_posts = []
        for m in media:
            ins = latest.get(m.id, {})
            if "total_interactions" in ins:
                interactions = ins["total_interactions"]
            elif any(k in ins for k in ("likes", "comments", "shares", "saved")):
                interactions = sum(ins.get(k, 0) for k in ("likes", "comments", "shares", "saved"))
            elif m.like_count is not None or m.comments_count is not None:
                interactions = (m.like_count or 0) + (m.comments_count or 0)
            else:
                interactions = None
            ig_posts.append({"id": m.id, "igMediaId": m.ig_media_id, "connectionId": m.connection_id,
                             "type": (m.media_product_type or m.media_type or "").upper(), "caption": (m.caption or "")[:1500],
                             "permalink": m.permalink, "postedAt": _iso(m.posted_at), "reach": ins.get("reach"), "interactions": interactions,
                             "followers": followers.get(m.connection_id), "assetId": assets.get(m.ig_media_id)})
        if not conns:
            notes.append("No Instagram account connected: Instagram slots, reposts and drafts skipped.")
        elif not ig_posts:
            notes.append(f"No Instagram posts in the last {lookback} days in NADIA: Instagram slots use the default slots.")

        # Facebook Pages and posts.
        pages = [{"id": p.id, "name": p.name, "status": p.status, "followers": p.followers_count,
                  "canPublish": bool(ctx.settings.facebook_configured) and p.status in ("connected", "action_required")
                  and tools_content.FB_PUBLISH_SCOPE in set(p.granted_scopes or [])}
                 for p in db.scalars(select(FacebookPage).where(FacebookPage.status != "disconnected").order_by(FacebookPage.id))]
        fb_posts, fb_scheduled, fb_links = [], [], []
        if pages:
            page_ids = [p["id"] for p in pages]
            page_followers = {p["id"]: p["followers"] for p in pages}
            for post in db.scalars(select(FacebookPost).where(FacebookPost.page_id.in_(page_ids), FacebookPost.status != "deleted")):
                fb_links.append(" ".join(x for x in (post.link_url, post.message) if x))
                if post.status == "scheduled":
                    if post.scheduled_publish_time and now <= post.scheduled_publish_time <= until:
                        fb_scheduled.append(_iso(post.scheduled_publish_time))
                elif post.created_time and post.created_time >= since:
                    parts = [post.likes, post.comments, post.shares]
                    interactions = sum(v or 0 for v in parts) if any(v is not None for v in parts) else None
                    fb_posts.append({"id": post.id, "postedAt": _iso(post.created_time), "interactions": interactions, "reach": post.reach,
                                     "followers": page_followers.get(post.page_id)})
        if not pages:
            notes.append("No Facebook Page connected: Facebook slots and reposts skipped.")
        elif not any(p["canPublish"] for p in pages):
            notes.append("The Facebook Page cannot be posted to (Facebook app not configured, Page needs reconnecting, or pages_manage_posts "
                         "missing): Facebook reposts skipped.")

        ig_scheduled = [_iso(p.scheduled_at) for p in db.scalars(select(InstagramPublication).where(
            InstagramPublication.status.in_(("scheduled", "queued")), InstagramPublication.scheduled_at.is_not(None),
            InstagramPublication.scheduled_at >= now, InstagramPublication.scheduled_at <= until))]
        used_urls = {str(i.get("url")) for p in db.scalars(select(InstagramPublication).where(InstagramPublication.created_at >= now - timedelta(days=180)))
                     for i in (p.items or []) if isinstance(i, dict) and i.get("url")}

        mine = list(db.scalars(select(AgentAction).where(AgentAction.agent_key == self.key, AgentAction.created_at >= now - timedelta(days=60))))
        open_actions = []
        reposted: set[str] = set()
        for a in mine:
            payload = a.final_payload if a.final_payload is not None else (a.payload or {})
            if a.status in OPEN_STATUSES and payload.get("scheduledAt"):
                open_actions.append({"id": a.id, "kind": a.kind, "platform": payload.get("platform"), "scheduledAt": payload.get("scheduledAt")})
            if a.kind == "schedule_facebook_post" and a.target_type == "instagram_media" and a.status in REPOST_BLOCKING and a.target_id:
                reposted.add(a.target_id)
            if payload.get("mediaUrl") and a.status in (*OPEN_STATUSES, "done"):
                used_urls.add(str(payload["mediaUrl"]))
        for p in ig_posts:  # already on the Page (by link or in the text), whoever posted it
            if p["permalink"] and any(p["permalink"] in text for text in fb_links):
                reposted.add(p["id"])

        library = [{"url": str(i.get("url")), "type": "video" if i.get("type") == "video" else "image"}
                   for i in (cfg.get("mediaLibrary") or []) if isinstance(i, dict) and str(i.get("url") or "").startswith("https://")]
        from app.models import Agent as AgentRow

        guard = db.scalar(select(AgentRow).where(AgentRow.key == "compliance_guard"))
        saved_rules = (guard.settings or {}).get("rules") if guard is not None else None
        return {"observedAt": now.isoformat(), "settings": cfg, "lookbackDays": lookback, "horizonDays": horizon,
                "complianceRules": saved_rules if isinstance(saved_rules, list) else [],
                "instagram": instagram, "instagramPosts": ig_posts, "instagramScheduled": ig_scheduled,
                "facebookPages": pages, "facebookPosts": fb_posts, "facebookScheduled": fb_scheduled,
                "openActions": open_actions, "reposted": sorted(reposted),
                "mediaLibrary": [i for i in library if i["url"] not in used_urls], "notes": notes}

    # --------------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        cfg = {**DEFAULT_SETTINGS, **(snapshot.get("settings") or {})}
        horizon = int(snapshot.get("horizonDays") or 7)
        min_posts = int(cfg.get("minPostsForSlots") or 8)
        per_week = {**DEFAULT_SETTINGS["postsPerWeek"], **(cfg.get("postsPerWeek") or {})}
        defaults = {**DEFAULT_SETTINGS["defaultSlots"], **(cfg.get("defaultSlots") or {})}
        from .compliance_rules import check_content, effective_rules

        rules = effective_rules(snapshot.get("complianceRules") or None)
        written = [t for t in (cfg.get("captionTemplates") or []) if isinstance(t, dict) and str(t.get("text") or "").strip()]
        # A template "fits" when it passes the blocking compliance rules (a template that would be blocked is never used).
        templates = [t for t in written if not any(f["severity"] == "block" for f in check_content(str(t["text"]), {"channel": "post"}, rules))]
        no_fit_reason = None if templates else ("caption templates empty" if not written else "no caption template fits (all fail compliance)")
        out: list[ProposedAction] = []
        open_by_platform: dict[str, list[datetime]] = {"instagram": [], "facebook": []}
        for a in snapshot.get("openActions") or []:
            at = _dt(a.get("scheduledAt"))
            if at and a.get("platform") in open_by_platform:
                open_by_platform[a["platform"]].append(at)

        def occupied(platform: str, scheduled: list[str | None]) -> list[datetime]:
            times = [t for t in (_dt(s) for s in scheduled) if t] + open_by_platform[platform]
            return [t for t in times if now <= t <= now + timedelta(days=horizon)]

        def gap_count(platform: str, taken: list[datetime]) -> int:
            target = max(0, int(per_week.get(platform) or 0))
            return max(0, round(target * horizon / 7) - len(taken))

        def slot_evidence(platform: str, best: dict[str, Any], slot: dict[str, Any], taken: list[datetime], source: str) -> list[dict]:
            ev = [_ev("Slot (IST)", f"{DAY_NAMES[slot['weekday']]} {slot['hour']:02d}:{slot.get('minute', 0):02d}", source)]
            if best["source"] == "history" and slot.get("avgRate") is not None:
                ev.append(_ev("Avg engagement rate in this slot", f"{slot['avgRate']}%", source))
                ev.append(_ev("Posts in this slot", slot["posts"], source))
            else:
                ev.append(_ev("Slot from", f"default slots (only {best['postsUsed']} rated post(s) in {snapshot.get('lookbackDays', 90)} days)",
                              "content_scheduler settings"))
            ev.append(_ev(f"Scheduled {platform} posts, next {horizon} days", len(taken), source))
            ev.append(_ev("Target posts per week", per_week.get(platform), "content_scheduler settings"))
            return ev

        # ---------------------------------------------------------------------- Facebook: repost top Instagram items
        pages = [p for p in snapshot.get("facebookPages") or [] if p.get("canPublish")]
        if pages:
            page = pages[0]
            taken = occupied("facebook", snapshot.get("facebookScheduled") or [])
            best = best_slots(snapshot.get("facebookPosts") or [], defaults.get("facebook") or [], min_posts=min_posts)
            times = free_times(best["slots"], taken, now, horizon, gap_count("facebook", taken))
            reposted = set(snapshot.get("reposted") or [])
            recent = [p for p in snapshot.get("instagramPosts") or []
                      if p.get("permalink") and p["id"] not in reposted and p.get("interactions") is not None
                      and (_dt(p.get("postedAt")) or now) >= now - timedelta(days=TOP_WINDOW_DAYS)]
            recent.sort(key=lambda p: (-(p["interactions"] or 0), -(p.get("reach") or 0), p["id"]))
            for (when, slot), item in zip(times, recent):
                local = when.astimezone(IST)
                is_reel = item.get("type") in ("REELS", "VIDEO", "REEL")
                caption = _fill(str(cfg.get("repostTemplate") or DEFAULT_SETTINGS["repostTemplate"]),
                                {"caption": (item.get("caption") or "").strip(), "permalink": item["permalink"],
                                 "day_name": DAY_NAMES[local.weekday()]}).strip()
                use_asset = bool(item.get("assetId")) and not is_reel
                src = "instagram_media + instagram_media_insights"
                rate = engagement_rate(item)
                out.append(ProposedAction(
                    kind="schedule_facebook_post", fingerprint=f"fb_slot:{page['id']}:{local.strftime('%Y-%m-%dT%H')}",
                    target_type="instagram_media", target_id=item["id"], risk="medium", confidence=0.7 if best["source"] == "history" else 0.55,
                    rationale=(f"The Facebook Page has {len(taken)} post(s) scheduled for the next {horizon} days against a target of "
                               f"{per_week.get('facebook')} a week. The best open slot is {DAY_NAMES[local.weekday()]} {local:%H:%M} IST "
                               f"({'from past engagement' if best['source'] == 'history' else 'default slot: not enough Facebook history'}). "
                               f"The top Instagram {'reel' if is_reel else 'post'} of the last {TOP_WINDOW_DAYS} days had {item['interactions']} "
                               "interactions, so it is reused here. "
                               + ("Its picture is reused from NADIA's uploads." if use_asset else
                                  "Facebook needs an uploaded file for media, so this is a text post linking to the Instagram original.")),
                    evidence=[*slot_evidence("facebook", best, slot, taken, "facebook_posts"),
                              _ev("Instagram item", item["permalink"], src), _ev("Interactions", item["interactions"], src),
                              _ev("Reach", item.get("reach") if item.get("reach") is not None else "not synced", src),
                              _ev("Engagement rate", f"{rate}%" if rate is not None else "—", src)],
                    payload={"platform": "facebook", "title": f"Facebook post {local:%a %d %b, %H:%M} IST", "pageId": page["id"],
                             "pageName": page["name"], "caption": caption, "link": None if use_asset else item["permalink"],
                             "imageAssetId": item["assetId"] if use_asset else None, "scheduledAt": when.isoformat(),
                             "sourceMediaId": item["id"], "sourcePermalink": item["permalink"],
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
            times = free_times(best["slots"], taken, now, horizon, gap_count("instagram", taken))
            library = list(snapshot.get("mediaLibrary") or [])
            for i, (when, slot) in enumerate(times):
                local = when.astimezone(IST)
                template = templates[(local.toordinal() + local.hour) % len(templates)] if templates else {"key": "none", "text": ""}
                caption = _fill(str(template["text"]), {"day_name": DAY_NAMES[local.weekday()], "username": account["username"]}).strip()
                stamp = local.strftime("%Y-%m-%dT%H")
                evidence = [*slot_evidence("instagram", best, slot, taken, "instagram_media + instagram_media_insights"),
                            _ev("Caption template", template.get("key"), "content_scheduler settings")]
                why = (f"Instagram has {len(taken)} post(s) scheduled for the next {horizon} days against a target of {per_week.get('instagram')} "
                       f"a week. {DAY_NAMES[local.weekday()]} {local:%H:%M} IST is "
                       f"{'one of the best slots from past engagement' if best['source'] == 'history' else 'a default slot (not enough Instagram history)'}.")
                media = library[i] if i < len(library) else None
                if account.get("canPublish") and media and caption:
                    out.append(ProposedAction(
                        kind="schedule_instagram_post", fingerprint=f"ig_slot:{account['id']}:{stamp}", risk="medium",
                        confidence=0.65 if best["source"] == "history" else 0.5, target_type="instagram_connection", target_id=account["id"],
                        rationale=why + " The caption is a draft from the template library; edit it before approving.",
                        evidence=[*evidence, _ev("Media", media["url"], "content_scheduler settings (mediaLibrary)")],
                        payload={"platform": "instagram", "title": f"Instagram post {local:%a %d %b, %H:%M} IST", "connectionId": account["id"],
                                 "account": f"@{account['username']}", "caption": caption, "mediaUrl": media["url"], "mediaType": media["type"],
                                 "scheduledAt": when.isoformat(), "templateKey": template.get("key"), "slotSource": best["source"],
                                 "agentTitle": self.title},
                    ))
                else:
                    reason = ("the account was connected without the publishing permission" if not account.get("canPublish")
                              else "there is no unused picture in the media library" if not media
                              else "no caption template fits" if written else "the caption template library is empty")
                    out.append(ProposedAction(
                        kind="create_task", fingerprint=f"ig_task:{account['id']}:{stamp}", risk="low", confidence=0.6,
                        target_type="instagram_connection", target_id=account["id"],
                        rationale=why + f" NADIA cannot schedule it itself because {reason}, so this is a task for the team.",
                        evidence=evidence,
                        payload={"platform": "instagram", "title": f"Instagram post needed for {local:%a %d %b, %H:%M} IST",
                                 "body": (f"Schedule an Instagram post on @{account['username']} for {local:%A %d %B, %H:%M} IST "
                                          f"({reason}). Draft caption:\n\n{caption}"),
                                 "href": "/instagram/publish", "scheduledAt": when.isoformat(), "caption": caption, "agentTitle": self.title},
                    ))
                    if no_fit_reason:
                        out[-1].ai_request = {"reason": no_fit_reason, "dayName": DAY_NAMES[local.weekday()], "account": account, "media": media,
                                              "stamp": stamp, "when": when.isoformat(), "local": local, "why": why, "evidence": evidence,
                                              "slotSource": best["source"], "rules": rules}
        return out

    # ------------------------------------------------------------------------------------------ AI fallback
    def ai_assist(self, ai: Any, p: ProposedAction, snapshot: dict[str, Any]) -> None:
        from app.ai.prompts import AGENT_SYSTEMS
        from app.ai.schemas import CaptionDraft

        from .compliance_rules import check_content

        req = p.ai_request or {}
        out, model = ai.ask(system=AGENT_SYSTEMS["caption"], schema=CaptionDraft,
                            payload={"platform": "instagram", "dayName": req["dayName"], "language": "English or simple Hinglish"})
        if out is None:
            return
        caption = out.caption.strip()
        if any(f["severity"] == "block" for f in check_content(caption, {"channel": "post"}, req["rules"])):
            ai.note("AI caption failed compliance, used template")
            return
        p.ai_model = model
        account, media, local = req["account"], req["media"], req["local"]
        if account.get("canPublish") and media:
            p.kind, p.fingerprint, p.risk = "schedule_instagram_post", f"ig_slot:{account['id']}:{req['stamp']}", "medium"
            p.confidence = 0.6 if req["slotSource"] == "history" else 0.45
            p.rationale = req["why"] + f" No caption template fits ({req['reason']}), so AI drafted the caption; edit it before approving."
            p.evidence = [*req["evidence"], _ev("Media", media["url"], "content_scheduler settings (mediaLibrary)")]
            p.payload = {"platform": "instagram", "title": f"Instagram post {local:%a %d %b, %H:%M} IST", "connectionId": account["id"],
                         "account": f"@{account['username']}", "caption": caption, "mediaUrl": media["url"], "mediaType": media["type"],
                         "scheduledAt": req["when"], "templateKey": None, "slotSource": req["slotSource"], "agentTitle": self.title}
            return
        p.payload = {**p.payload, "caption": caption,
                     "body": f"{p.payload.get('body') or ''}\n\nAI draft caption ({model}):\n\n{caption}".strip()}

    # ------------------------------------------------------------------------------------------ golden set
    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-02T01:30:00+00:00"  # Wed 07:00 IST
        base = {"observedAt": now, "settings": DEFAULT_SETTINGS, "lookbackDays": 90, "horizonDays": 7, "instagram": [], "instagramPosts": [],
                "instagramScheduled": [], "facebookPages": [], "facebookPosts": [], "facebookScheduled": [], "openActions": [], "reposted": [],
                "mediaLibrary": []}
        ig = {"id": "igc_eval", "username": "eval", "status": "connected", "followers": 1000, "canPublish": True}
        page = {"id": "fbpg_eval", "name": "Eval Page", "status": "connected", "followers": 500, "canPublish": True}
        top = {"id": "igm_eval_top", "igMediaId": "1", "connectionId": "igc_eval", "type": "REELS", "caption": "Top reel",
               "permalink": "https://www.instagram.com/reel/EVAL/", "postedAt": "2026-11-28T13:30:00+00:00", "reach": 2000, "interactions": 300,
               "followers": 1000, "assetId": None}
        return [
            {"name": "nothing connected raises nothing", "input": base, "expected": {"maxActions": 0}},
            {"name": "Instagram without media becomes tasks", "input": {**base, "instagram": [ig]},
             "expected": {"kinds": ["create_task"], "maxActions": 4}},
            {"name": "Instagram with media library schedules drafts",
             "input": {**base, "instagram": [ig], "mediaLibrary": [{"url": f"https://cdn.example.com/{i}.jpg", "type": "image"} for i in range(4)]},
             "expected": {"kinds": ["schedule_instagram_post"], "maxActions": 4}},
            {"name": "top reel is reposted to the Facebook Page", "input": {**base, "facebookPages": [page], "instagramPosts": [top]},
             "expected": {"kinds": ["schedule_facebook_post", "create_task"], "maxActions": 3}},
            {"name": "already reposted reel is not proposed again",
             "input": {**base, "facebookPages": [page], "instagramPosts": [top], "reposted": ["igm_eval_top"]},
             "expected": {"kinds": ["create_task"], "maxActions": 3}},
        ]
