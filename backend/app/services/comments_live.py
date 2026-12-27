"""Unit 10 (P1-2 slice B): one read-only list of the synced Instagram and Facebook comments of a live workspace.

Sources: ``instagram_comments`` (fetched only when the account granted the comments permission) and
``facebook_comments``. This module only reads: replying, hiding and deleting stay on their existing routes (Facebook)
or are later work (Instagram, P1-4). It never calls Meta and never sends comment text anywhere (no AI here).

* Filters (platform, post, hidden, top-level / replies, text search over comment text and author), counts, the total
  and paging run on the server over the whole workspace before the page is taken. Order: newest first, then id.
* ``likeCount`` and ``hidden`` are as Meta returned them: null when Meta did not return them, never 0 / false.
  Facebook's sync stores ``is_hidden`` as false until Meta reports it (docs/METRICS.md).
* Workspace isolation: the tenancy layer filters every read to the bound workspace, and each comment is joined to its
  connection or Page.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import func, literal, or_, select, union_all
from sqlalchemy.orm import Session

from app.models import FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramMedia
from app.schemas import synced as s
from app.services.content_live import last_synced, sync_sources
from app.services.instagram.queries import _latest_labels as latest_labels

ThreadFilter = Literal["all", "top", "replies"]
CAPTION_CHARS = 140


def _like(q: str) -> str:
    return "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _instagram_select(*, post_id: str | None, hidden: bool | None, thread: str, q: str | None):
    stmt = (select(InstagramComment.id.label("id"), literal("instagram").label("platform"), InstagramComment.commented_at.label("at"))
            .join(InstagramConnection, InstagramConnection.id == InstagramComment.connection_id)
            .join(InstagramMedia, InstagramMedia.id == InstagramComment.media_id))
    if post_id:
        stmt = stmt.where(InstagramComment.media_id == post_id)
    if hidden is not None:
        stmt = stmt.where(InstagramComment.hidden.is_(hidden))
    if thread == "top":
        stmt = stmt.where(InstagramComment.parent_ig_comment_id.is_(None))
    elif thread == "replies":
        stmt = stmt.where(InstagramComment.parent_ig_comment_id.is_not(None))
    if q:
        stmt = stmt.where(or_(InstagramComment.text.ilike(_like(q), escape="\\"), InstagramComment.username.ilike(_like(q), escape="\\")))
    return stmt


def _facebook_select(*, post_id: str | None, hidden: bool | None, thread: str, q: str | None):
    stmt = (select(FacebookComment.id.label("id"), literal("facebook").label("platform"), FacebookComment.created_time.label("at"))
            .join(FacebookPage, FacebookPage.id == FacebookComment.page_id)
            .join(FacebookPost, FacebookPost.id == FacebookComment.post_id))
    if post_id:
        stmt = stmt.where(FacebookComment.post_id == post_id)
    if hidden is not None:
        stmt = stmt.where(FacebookComment.is_hidden.is_(hidden))
    if thread == "top":
        stmt = stmt.where(FacebookComment.parent_id.is_(None))
    elif thread == "replies":
        stmt = stmt.where(FacebookComment.parent_id.is_not(None))
    if q:
        stmt = stmt.where(or_(FacebookComment.message.ilike(_like(q), escape="\\"), FacebookComment.author_name.ilike(_like(q), escape="\\")))
    return stmt


def _count(db: Session, stmt) -> int:
    return db.scalar(select(func.count()).select_from(stmt.subquery())) or 0


def _excerpt(text: str | None) -> str | None:
    if not text:
        return None
    return text if len(text) <= CAPTION_CHARS else text[: CAPTION_CHARS - 1].rstrip() + "…"


def list_comments(db: Session, *, platform: str = "all", post_id: str | None = None, hidden: bool | None = None, thread: str = "all",
                  q: str | None = None, page: int = 1, page_size: int = 25) -> s.SyncedCommentsPageOut:
    ig = _instagram_select(post_id=post_id, hidden=hidden, thread=thread, q=q)
    fb = _facebook_select(post_id=post_id, hidden=hidden, thread=thread, q=q)
    ig_total, fb_total = _count(db, ig), _count(db, fb)
    counts = s.SyncedCountsOut(all=ig_total + fb_total, instagram=ig_total, facebook=fb_total)
    parts = {"instagram": [ig], "facebook": [fb]}.get(platform, [ig, fb])
    total = {"instagram": ig_total, "facebook": fb_total}.get(platform, ig_total + fb_total)
    combined = union_all(*parts).subquery() if len(parts) > 1 else parts[0].subquery()
    window = db.execute(select(combined.c.id, combined.c.platform)
                        .order_by(combined.c.at.desc().nulls_last(), combined.c.id.desc())
                        .offset((page - 1) * page_size).limit(page_size)).all()
    items = _hydrate(db, [(row.platform, row.id) for row in window])
    sources = sync_sources(db)
    return s.SyncedCommentsPageOut(items=items, total=total, counts=counts, page=page, page_size=page_size, sources=sources,
                                   last_synced_at=last_synced(sources))


def _hydrate(db: Session, keys: list[tuple[str, str]]) -> list[s.SyncedCommentOut]:
    ig_ids = [i for p, i in keys if p == "instagram"]
    fb_ids = [i for p, i in keys if p == "facebook"]
    out: dict[tuple[str, str], s.SyncedCommentOut] = {}
    if ig_ids:
        rows = db.execute(select(InstagramComment, InstagramMedia, InstagramConnection)
                          .join(InstagramMedia, InstagramMedia.id == InstagramComment.media_id)
                          .join(InstagramConnection, InstagramConnection.id == InstagramComment.connection_id)
                          .where(InstagramComment.id.in_(ig_ids))).all()
        labels = latest_labels(db, ig_ids)
        for c, m, conn in rows:
            out[("instagram", c.id)] = s.SyncedCommentOut(
                id=c.id, platform="instagram", account_id=conn.id, account_name=f"@{conn.username}", text=c.text, author=c.username,
                from_account=bool(c.username) and (c.username or "").lower() == (conn.username or "").lower(),
                is_reply=c.parent_ig_comment_id is not None, like_count=c.like_count, hidden=c.hidden, commented_at=c.commented_at,
                post=s.SyncedCommentPostOut(id=m.id, caption=_excerpt(m.caption), permalink=m.permalink, posted_at=m.posted_at),
                synced_at=c.last_seen_at, ai=labels.get(c.id),
            )
    if fb_ids:
        rows = db.execute(select(FacebookComment, FacebookPost, FacebookPage)
                          .join(FacebookPost, FacebookPost.id == FacebookComment.post_id)
                          .join(FacebookPage, FacebookPage.id == FacebookComment.page_id)
                          .where(FacebookComment.id.in_(fb_ids))).all()
        fb_labels = latest_labels(db, fb_ids, "facebook")
        for c, post, pg in rows:
            out[("facebook", c.id)] = s.SyncedCommentOut(
                id=c.id, platform="facebook", account_id=pg.id, account_name=pg.name, text=c.message,
                author=pg.name if c.from_page else c.author_name, from_account=bool(c.from_page), is_reply=c.parent_id is not None,
                like_count=c.like_count, hidden=c.is_hidden, commented_at=c.created_time,
                post=s.SyncedCommentPostOut(id=post.id, caption=_excerpt(post.message), permalink=post.permalink, posted_at=post.created_time),
                synced_at=pg.last_synced_at,  # no per-comment 'last seen' time: the Page's last successful sync
                ai=fb_labels.get(c.id),
            )
    return [out[k] for k in keys if k in out]
