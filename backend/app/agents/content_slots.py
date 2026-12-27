"""When to post: the slot knowledge of the Weekly content calendar (docs/AGENTS_PLAN.md §2b ②).

``content_calendar`` owns this module and is the only agent that decides what is posted and when. It holds:

* the post history both content agents read (Instagram media + insights, Facebook Page posts, what is scheduled);
* the slot settings (``postsPerWeek``, ``defaultSlots``, ``minPostsForSlots``), stored on the calendar's settings. Values
  saved earlier on the Content scheduler are still read when the calendar has none (older workspaces);
* the ranking of slots from past engagement (``best_slots``);
* ``planned_times``: the concrete times the Content scheduler fills. A week with an approved content plan uses the
  plan's days; a week without one uses the calendar's own slot rule above. The scheduler never picks a time itself.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.models import (
    AgentAction, FacebookPage, FacebookPost, InstagramConnection, InstagramMedia, InstagramMediaInsight, InstagramPublication,
    InstagramPublishAsset,
)
from app.models.enums import IgConnectionStatus
from app.services.common import IST

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
INSIGHT_METRICS = ("reach", "total_interactions", "likes", "comments", "shares", "saved")
SLOT_GAP = timedelta(hours=3)      # two posts on one platform are kept at least this far apart
EARLIEST = timedelta(hours=1)      # never propose a slot sooner than this
# A shared plan that a person approved (or edited and approved) is the week's plan.
APPROVED_PLAN_STATUSES = ("approved", "modified", "executing", "done")
SLOT_KEYS = ("postsPerWeek", "defaultSlots", "minPostsForSlots")

DEFAULT_SLOT_SETTINGS: dict[str, Any] = {
    "postsPerWeek": {"instagram": 4, "facebook": 3},
    "defaultSlots": {"instagram": ["tue 19:00", "thu 19:00", "sat 11:00", "sun 18:00"],
                     "facebook": ["mon 13:00", "wed 13:00", "fri 18:00"]},
    "minPostsForSlots": 8,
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


def parse_slot(text: str) -> tuple[int, int, int] | None:
    """``"tue 19:00"`` → (weekday, hour, minute) or None."""
    m = re.fullmatch(r"\s*([a-z]{3})\w*\s+(\d{1,2}):(\d{2})\s*", str(text).lower())
    if not m or m.group(1) not in DAYS or not (0 <= int(m.group(2)) < 24 and 0 <= int(m.group(3)) < 60):
        return None
    return DAYS.index(m.group(1)), int(m.group(2)), int(m.group(3))


def slot_label(weekday: int, hour: int, minute: int = 0) -> str:
    return f"{DAYS[weekday]} {hour:02d}:{minute:02d}"


def monday_of(day: date) -> str:
    """The week key (Monday, ISO date) of the IST week ``day`` falls in; the same key the calendar's plans carry."""
    return (day - timedelta(days=day.weekday())).isoformat()


def slot_settings(calendar: dict[str, Any] | None, legacy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Slot settings: the calendar's value when it was changed from the default, else a value saved on the Content scheduler
    before 2026-12-25 (when these settings were the scheduler's), else the default. The calendar's row is created with
    the defaults, so an unchanged copy there must not hide an older choice saved on the scheduler."""
    calendar, legacy = calendar or {}, legacy or {}
    out: dict[str, Any] = {}
    for key in ("postsPerWeek", "defaultSlots"):
        merged: dict[str, Any] = {}
        for platform, default in DEFAULT_SLOT_SETTINGS[key].items():
            mine, old = (calendar.get(key) or {}).get(platform), (legacy.get(key) or {}).get(platform)
            merged[platform] = mine if mine is not None and mine != default else old if old is not None else default
        out[key] = merged
    default_min = DEFAULT_SLOT_SETTINGS["minPostsForSlots"]
    mine, old = calendar.get("minPostsForSlots"), legacy.get("minPostsForSlots")
    value = mine if mine not in (None, "") and int(mine) != default_min else old if old not in (None, "") else default_min
    out["minPostsForSlots"] = int(value)
    return out


def load_slot_settings(db) -> dict[str, Any]:
    from app.models import Agent as AgentRow

    rows = {r.key: (r.settings or {}) for r in db.scalars(select(AgentRow).where(AgentRow.key.in_(("content_calendar", "content_scheduler"))))}
    return slot_settings(rows.get("content_calendar"), rows.get("content_scheduler"))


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


def free_times(slots: list[dict[str, Any]], occupied: list[datetime], now: datetime, horizon_days: int, wanted: int,
               skip_weeks: set[str] | frozenset[str] = frozenset()) -> list[tuple[datetime, dict]]:
    """Concrete times in the next ``horizon_days`` for the ranked slots, at least ``SLOT_GAP`` from anything scheduled.
    Days in ``skip_weeks`` (weeks with an approved plan) are left to the plan."""
    if wanted <= 0:
        return []
    local_now = now.astimezone(IST)
    taken = list(occupied)
    out: list[tuple[datetime, dict]] = []
    for slot in slots:
        for offset in range(horizon_days + 1):
            day = (local_now + timedelta(days=offset)).date()
            if day.weekday() != slot["weekday"] or monday_of(day) in skip_weeks:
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


def planned_times(platform: str, *, now: datetime, horizon_days: int, plans: dict[str, list[dict[str, Any]]], best: dict[str, Any],
                  per_week: int, occupied: list[datetime]) -> list[tuple[datetime, dict]]:
    """The times the scheduler should fill for ``platform`` in the next ``horizon_days``.

    * Weeks with an approved plan: each planned day of this platform that is not already covered by a scheduled post
      (within ``SLOT_GAP``) and is still ahead.
    * Other days: the calendar's slot rule (``best``), ``per_week`` × days / 7 minus what is scheduled on those days.
    """
    end = now + timedelta(days=horizon_days)
    taken = list(occupied)
    out: list[tuple[datetime, dict]] = []
    for week, days in sorted(plans.items()):
        for d in days or []:
            if not isinstance(d, dict) or d.get("platform") != platform:
                continue
            try:
                hour, minute = (int(x) for x in str(d.get("time") or "").split(":")[:2])
                day = date.fromisoformat(str(d.get("date")))
            except ValueError:
                continue
            when = datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)
            if monday_of(day) != week or when < now + EARLIEST or when > end or any(abs(when - t) < SLOT_GAP for t in taken):
                continue
            out.append((when, {"weekday": day.weekday(), "hour": hour, "minute": minute, "label": slot_label(day.weekday(), hour, minute),
                               "avgRate": None, "posts": 0, "fromPlan": week, "theme": d.get("theme"), "idea": d.get("idea"),
                               "format": d.get("format")}))
            taken.append(when)
    planned = set(plans)
    local_now = now.astimezone(IST)
    open_days = [d for d in ((local_now + timedelta(days=o)).date() for o in range(horizon_days)) if monday_of(d) not in planned]
    if open_days:
        in_open = [t for t in occupied if monday_of(t.astimezone(IST).date()) not in planned]
        wanted = max(0, round(max(0, per_week) * len(open_days) / 7) - len(in_open))
        out += free_times(best["slots"], taken, now, horizon_days, wanted, skip_weeks=planned)
    return sorted(out, key=lambda x: x[0])


def approved_plans(db, now: datetime, horizon_days: int) -> dict[str, list[dict[str, Any]]]:
    """{week key: planned days} of the calendar's approved plans for the weeks the horizon touches (latest approval wins)."""
    local = now.astimezone(IST).date()
    weeks = sorted({monday_of(local + timedelta(days=o)) for o in range(horizon_days + 1)})
    out: dict[str, list[dict[str, Any]]] = {}
    for a in db.scalars(select(AgentAction).where(
            AgentAction.agent_key == "content_calendar", AgentAction.kind == "share_content_plan", AgentAction.target_type == "content_week",
            AgentAction.target_id.in_(weeks), AgentAction.status.in_(APPROVED_PLAN_STATUSES)).order_by(AgentAction.created_at)):
        payload = a.final_payload if a.final_payload is not None else (a.payload or {})
        days = payload.get("days") if isinstance(payload, dict) else None
        if isinstance(days, list):
            out[a.target_id] = [d for d in days if isinstance(d, dict)]
    return out


# ------------------------------------------------------------------------------------------ post history
def read_post_history(ctx, since: datetime, until: datetime) -> dict[str, Any]:
    """Instagram accounts + media with their latest insights, Facebook Pages + posts, and what is scheduled until ``until``.

    Read-only; both content agents use it. ``facebookLinks`` (text of every Page post) lets the scheduler see what was
    already reposted."""
    from app.services.instagram.publishing import has_publish_scope

    from . import tools_content

    db, now = ctx.db, ctx.now
    notes: list[str] = []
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
    lookback = max(1, round((now - since).total_seconds() / 86400))
    if not conns:
        notes.append("No Instagram account connected: Instagram slots, reposts and drafts skipped.")
    elif not ig_posts:
        notes.append(f"No Instagram posts in the last {lookback} days in NADIA: Instagram slots use the default slots.")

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
    return {"instagram": instagram, "instagramPosts": ig_posts, "instagramScheduled": ig_scheduled, "facebookPages": pages,
            "facebookPosts": fb_posts, "facebookScheduled": fb_scheduled, "facebookLinks": fb_links, "notes": notes}
