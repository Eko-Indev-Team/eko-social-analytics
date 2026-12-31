"""The content calendar: Facebook Page posts and Instagram posts together, scheduled and published, plus the dates of
repeating posts that NADIA has not put on Meta yet.

Each entry says what can be done with it and, when it cannot, why (``editable`` / ``reschedulable`` / ``cancellable``
with a ``lockedReason``), following what Meta allows:

* Facebook, made in NADIA and still scheduled: text and time can change (``POST /<POST_ID>``), except a video (Meta
  documents no update for a scheduled video). Published: text only (``edit_post``). Made outside NADIA: read-only.
* Instagram, a NADIA publication still ``scheduled``: NADIA publishes it itself, so text and time can change in NADIA.
  Published: read-only (the Graph API cannot edit a caption).
* A repeating-post date not on Meta yet: text and time can change in NADIA.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.models import (
    AdsWebsiteSignup,
    AgentAction,
    FacebookPage,
    FacebookPost,
    InstagramConnection,
    InstagramMedia,
    InstagramPublication,
    PostFirstComment,
    PostSeries,
    PostSeriesItem,
    TeamMember,
)
from app.services.common import utcnow

from .links import PLACEMENTS

MAX_RANGE = timedelta(days=100)
MAX_ITEMS = 1500
IG_ASSET_URL = "/api/v1/integrations/instagram/publish-assets/{}"
AGENT_KINDS = ("schedule_instagram_post", "schedule_facebook_post")


def _agent_refs(db: Session) -> set[str]:
    refs: set[str] = set()
    rows = db.execute(select(AgentAction.result).where(AgentAction.agent_key == "content_scheduler", AgentAction.kind.in_(AGENT_KINDS),
                                                       AgentAction.status == "done")).scalars()
    for result in rows:
        if isinstance(result, dict):
            for key in ("publicationId", "postId"):
                if result.get(key):
                    refs.add(str(result[key]))
    return refs


def organic_signups(db: Session, refs: list[str]) -> dict[str, int]:
    """Sign-ups on the Kiosk website from each post's first-comment link (``utm_content`` = the NADIA post id and an
    ``*_organic`` placement). Counts only, never who signed up."""
    if not refs:
        return {}
    content = AdsWebsiteSignup.extra["utm_content"].astext
    placement = AdsWebsiteSignup.extra["placement"].astext
    rows = db.execute(select(content, func.count()).where(content.in_(refs), placement.in_(tuple(PLACEMENTS.values())))
                      .group_by(content)).all()
    return {ref: int(n) for ref, n in rows}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def entries(db: Session, *, start: datetime, end: datetime, platform: str | None, can_fb: bool, can_ig: bool,
            external_full: bool) -> dict[str, Any]:
    if end <= start:
        raise UnprocessableError("The end of the range must be after its start.")
    if end - start > MAX_RANGE:
        raise UnprocessableError("Ask for at most 100 days at a time.")
    now = utcnow()
    agent = _agent_refs(db)
    series_by_fb: dict[str, PostSeriesItem] = {}
    series_by_ig: dict[str, PostSeriesItem] = {}
    out: list[dict[str, Any]] = []
    members = {m.id: m.name for m in db.scalars(select(TeamMember))}
    comments = {(c.facebook_post_id or c.instagram_publication_id): c for c in db.scalars(select(PostFirstComment))}
    items = list(db.scalars(select(PostSeriesItem).where(PostSeriesItem.scheduled_at >= start - timedelta(days=1),
                                                         PostSeriesItem.scheduled_at < end + timedelta(days=1))))
    for it in items:
        if it.facebook_post_id:
            series_by_fb[it.facebook_post_id] = it
        if it.instagram_publication_id:
            series_by_ig[it.instagram_publication_id] = it
    series = {s.id: s for s in db.scalars(select(PostSeries).where(PostSeries.id.in_({i.series_id for i in items})))} if items else {}

    def comment_info(ref: str) -> dict[str, Any] | None:
        c = comments.get(ref)
        if c is None:
            return None
        return {"status": c.status, "message": c.message, "errorMessage": c.error_message, "postedAt": _iso(c.posted_at)}

    if platform in (None, "facebook"):
        pages = {p.id: p for p in db.scalars(select(FacebookPage))}
        when = func.coalesce(FacebookPost.scheduled_publish_time, FacebookPost.created_time)
        for post in db.scalars(select(FacebookPost).where(FacebookPost.status.in_(("scheduled", "published")), when >= start, when < end)
                               .order_by(when).limit(MAX_ITEMS)):
            page = pages.get(post.page_id)
            ours = post.created_by_member_id is not None
            sitem = series_by_fb.get(post.id)
            locked = None
            reschedulable = editable = cancellable = False
            if not can_fb:
                locked = "You are not allowed to publish on Facebook."
            elif post.status == "scheduled":
                if not ours:
                    locked = "Scheduled outside NADIA: Facebook lets an app change only the posts it made."
                elif post.media_kind == "video":
                    locked = "Facebook cannot move a scheduled video. Delete it and schedule it again."
                    cancellable = True
                else:
                    reschedulable = editable = cancellable = True
            else:
                editable = ours or external_full
                locked = None if editable else "Made outside NADIA: editing it needs the Owner's external-content setting."
                if editable:
                    locked = "Already published: only the text can change."
            thumb = post.media_url
            media = post.media or {}
            if not thumb and media.get("photoAssetIds"):
                thumb = IG_ASSET_URL.format(media["photoAssetIds"][0])
            if not thumb and media.get("thumbnailAssetId"):
                thumb = IG_ASSET_URL.format(media["thumbnailAssetId"])
            out.append({
                "ref": post.id, "platform": "facebook", "status": post.status, "at": _iso(post.scheduled_publish_time or post.created_time),
                "text": post.message, "thumbnailUrl": thumb, "mediaKind": post.media_kind or ("photo" if post.media_url else "text"),
                "targetName": page.name if page else None, "targetPicture": page.picture_url if page else None, "targetId": post.page_id,
                "permalink": post.permalink, "createdInNadia": ours, "createdByName": members.get(post.created_by_member_id or ""),
                "byAgent": post.id in agent, "seriesId": sitem.series_id if sitem else None,
                "occurrence": sitem.occurrence if sitem else None, "editable": editable, "reschedulable": reschedulable,
                "cancellable": cancellable, "lockedReason": locked, "firstComment": comment_info(post.id), "errorMessage": None,
                "metrics": {"likes": post.likes, "comments": post.comments, "shares": post.shares, "reach": post.reach},
            })

    if platform in (None, "instagram"):
        conns = {c.id: c for c in db.scalars(select(InstagramConnection))}
        when = func.coalesce(InstagramPublication.published_at, InstagramPublication.scheduled_at, InstagramPublication.created_at)
        published_media: set[str] = set()
        for pub in db.scalars(select(InstagramPublication).where(InstagramPublication.status != "cancelled", when >= start, when < end)
                              .order_by(when).limit(MAX_ITEMS)):
            c = conns.get(pub.connection_id)
            if pub.ig_media_id:
                published_media.add(pub.ig_media_id)
            sitem = series_by_ig.get(pub.id)
            first = next((i for i in (pub.items or []) if isinstance(i, dict)), {})
            thumb = IG_ASSET_URL.format(first["asset_id"]) if first.get("asset_id") else (first.get("url") if first.get("type") == "image" else None)
            scheduled = pub.status == "scheduled"
            locked = None
            if not can_ig:
                locked = "You are not allowed to publish on Instagram."
            elif pub.status == "published":
                locked = "Instagram does not let apps edit a published post."
            elif pub.status in ("queued", "publishing"):
                locked = "This post is being published right now."
            elif pub.status == "failed":
                locked = "This post failed to publish."
            out.append({
                "ref": pub.id, "platform": "instagram", "status": "published" if pub.status == "published" else
                ("failed" if pub.status == "failed" else "scheduled"), "at": _iso(pub.published_at or pub.scheduled_at or pub.created_at),
                "text": pub.caption, "thumbnailUrl": thumb, "mediaKind": pub.kind, "targetName": f"@{c.username}" if c else None,
                "targetPicture": c.profile_picture_url if c else None, "targetId": pub.connection_id, "permalink": pub.permalink,
                "createdInNadia": True, "createdByName": members.get(pub.created_by_member_id or ""), "byAgent": pub.id in agent,
                "seriesId": sitem.series_id if sitem else None, "occurrence": sitem.occurrence if sitem else None,
                "editable": can_ig and scheduled, "reschedulable": can_ig and scheduled, "cancellable": can_ig and pub.status in ("scheduled", "queued"),
                "lockedReason": locked, "firstComment": comment_info(pub.id), "errorMessage": pub.error_message, "metrics": None,
            })
        for media in db.scalars(select(InstagramMedia).where(InstagramMedia.removed_at.is_(None), InstagramMedia.posted_at >= start,
                                                             InstagramMedia.posted_at < end).order_by(InstagramMedia.posted_at).limit(MAX_ITEMS)):
            if media.ig_media_id in published_media:
                continue
            c = conns.get(media.connection_id)
            out.append({
                "ref": media.id, "platform": "instagram", "status": "published", "at": _iso(media.posted_at), "text": media.caption,
                "thumbnailUrl": media.thumbnail_url or media.media_url, "mediaKind": (media.media_type or "image").lower(),
                "targetName": f"@{c.username}" if c else None, "targetPicture": c.profile_picture_url if c else None,
                "targetId": media.connection_id, "permalink": media.permalink, "createdInNadia": False, "createdByName": None,
                "byAgent": False, "seriesId": None, "occurrence": None, "editable": False, "reschedulable": False, "cancellable": False,
                "lockedReason": "Instagram does not let apps edit a published post.", "firstComment": None, "errorMessage": None,
                "metrics": {"likes": media.like_count, "comments": media.comments_count, "shares": None, "reach": None},
            })

    # repeating-post dates not on Meta yet
    for it in items:
        s = series.get(it.series_id)
        if s is None or it.status not in ("pending", "failed") or it.facebook_post_id or it.instagram_publication_id:
            continue
        if platform and s.platform != platform or not (start <= it.scheduled_at < end):
            continue
        can = can_fb if s.platform == "facebook" else can_ig
        content = s.content or {}
        thumb = None
        if content.get("imageAssetId"):
            thumb = IG_ASSET_URL.format(content["imageAssetId"])
        elif content.get("photoAssetIds"):
            thumb = IG_ASSET_URL.format(content["photoAssetIds"][0])
        elif content.get("items"):
            first = content["items"][0]
            thumb = IG_ASSET_URL.format(first["assetId"]) if first.get("assetId") else (first.get("url") if first.get("type") == "image" else None)
        pending = it.status == "pending" and it.scheduled_at > now
        out.append({
            "ref": it.id, "platform": s.platform, "status": "failed" if it.status == "failed" else "scheduled", "at": _iso(it.scheduled_at),
            "text": it.message if it.message is not None else (content.get("message") or content.get("caption")), "thumbnailUrl": thumb,
            "mediaKind": s.kind, "targetName": None, "targetPicture": None, "targetId": s.target_id, "permalink": None, "createdInNadia": True,
            "createdByName": members.get(s.created_by_member_id or ""), "byAgent": False, "seriesId": s.id, "occurrence": it.occurrence,
            "editable": can and pending, "reschedulable": can and pending, "cancellable": can and pending,
            "lockedReason": None if pending else (it.error_message or "This date can no longer change."), "firstComment": None,
            "errorMessage": it.error_message if it.status == "failed" else None, "metrics": None, "waitingForWindow": pending,
        })
    signups = organic_signups(db, [e["ref"] for e in out if e["status"] == "published"])
    for e in out:
        e.setdefault("waitingForWindow", False)
        e["organicSignups"] = signups.get(e["ref"], 0) if e["status"] == "published" else None
    out.sort(key=lambda e: (e["at"] or "", e["ref"]))
    return {"items": out[:MAX_ITEMS], "truncated": len(out) > MAX_ITEMS}


# ------------------------------------------------------------------------------------------------ edit
def update_series_item(db: Session, item: PostSeriesItem, *, message: str | None, scheduled_at: datetime | None) -> PostSeriesItem:
    from .series import FB_MIN_AHEAD, IG_MIN_AHEAD, MAX_SPAN, ensure_compliant

    series = db.get(PostSeries, item.series_id)
    if item.status != "pending" or item.facebook_post_id or item.instagram_publication_id or series is None or series.status != "active":
        raise ConflictError("This date can no longer change.", details={"reason": "not_pending"})
    now = utcnow()
    if scheduled_at is not None:
        if scheduled_at.tzinfo is None:
            raise UnprocessableError("The scheduled time needs a time zone.")
        min_ahead = FB_MIN_AHEAD if series.platform == "facebook" else IG_MIN_AHEAD
        if scheduled_at < now + min_ahead or scheduled_at > now + MAX_SPAN:
            raise UnprocessableError("Pick a time at least 15 minutes from now and within a year.")
        clash = db.scalar(select(PostSeriesItem.id).where(PostSeriesItem.series_id == series.id, PostSeriesItem.scheduled_at == scheduled_at,
                                                          PostSeriesItem.id != item.id))
        if clash:
            raise ConflictError("Another post of this repeat is already at that time.")
        item.scheduled_at = scheduled_at
    if message is not None:
        text = message.strip()
        if not text and series.platform == "facebook":
            raise UnprocessableError("Write the text of the post.", details={"field": "message"})
        ensure_compliant(db, text)
        item.message = text
    db.flush()
    return item


def update_instagram(db: Session, settings, pub: InstagramPublication, *, message: str | None, scheduled_at: datetime | None) -> InstagramPublication:
    """A NADIA Instagram post still ``scheduled``: NADIA publishes it at its time, so its caption and time are NADIA's."""
    from app.services.instagram import publishing as ig

    from .series import ensure_compliant

    locked = db.scalar(select(InstagramPublication).where(InstagramPublication.id == pub.id).with_for_update())
    if locked is None or locked.status != "scheduled":
        raise ConflictError("Only a scheduled Instagram post can change.", details={"reason": "not_scheduled"})
    if scheduled_at is not None:
        if scheduled_at.tzinfo is None:
            raise UnprocessableError("The scheduled time needs a time zone.")
        now = utcnow()
        if scheduled_at < now + ig.MIN_SCHEDULE_AHEAD or scheduled_at > now + ig.MAX_SCHEDULE_AHEAD:
            raise UnprocessableError("Instagram posts can be scheduled from 1 minute to 75 days ahead.")
        locked.scheduled_at = scheduled_at
        locked.next_check_at = scheduled_at
    if message is not None:
        caption = ig._check_caption(message, locked.kind)
        ensure_compliant(db, caption)
        locked.caption = caption
    row = db.scalar(select(PostFirstComment).where(PostFirstComment.instagram_publication_id == locked.id))
    if row is not None and row.status == "pending" and scheduled_at is not None:
        row.due_at = scheduled_at
    db.flush()
    return locked


def find_ref(db: Session, ref: str) -> Any:
    model = FacebookPost if ref.startswith("fbpo_") else InstagramPublication if ref.startswith("igp_") else \
        PostSeriesItem if ref.startswith("psi_") else None
    row = db.get(model, ref) if model is not None else None
    if row is None:
        raise NotFoundError("Calendar post", ref)
    return row


def item_for(db: Session, *, facebook_post_id: str | None = None, instagram_publication_id: str | None = None) -> PostSeriesItem | None:
    cond = PostSeriesItem.facebook_post_id == facebook_post_id if facebook_post_id else PostSeriesItem.instagram_publication_id == instagram_publication_id
    return db.scalar(select(PostSeriesItem).where(cond))

