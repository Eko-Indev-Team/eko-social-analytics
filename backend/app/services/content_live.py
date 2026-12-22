"""Unit 10 (P1-2 slice A): the Content library of a live workspace, read from the synced tables.

Sources (filled by the existing syncs; this module only reads, it never calls Meta and never writes):

* Instagram: ``instagram_media`` (``like_count`` / ``comments_count`` from the media object) and the **latest insight
  snapshot** of each media in ``instagram_media_insights`` (the rows of its newest ``captured_at``; the sync writes
  every requested metric of a snapshot at the same observation time);
* Facebook: ``facebook_posts`` (``likes`` / ``comments`` / ``shares`` from the post object, ``reach`` / ``impressions``
  from post insights, latest value only).

Rules (docs/METRICS.md, "Synced content and comments"):

* a value Meta did not return is ``unavailable`` with a null value, never 0; a metric the platform does not have for
  the item is ``not_applicable``. Instagram ``views`` and Facebook ``impressions`` are different metrics and are never
  shown under one name;
* nothing is summed across items or platforms here, and no ratio is computed;
* Instagram media marked removed (deleted on Instagram) and Facebook posts that are scheduled or deleted are not part of
  the library;
* filters, counts, sorting and paging run on the server over the whole workspace before the page is taken (the Unit 9
  pattern). Sorting by a metric puts items without a reported value last in both directions.

Workspace isolation comes from the tenancy layer (every ORM read is filtered to the bound workspace) and, belt and
braces, every query joins the item to its connection or Page.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models import FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramMedia, InstagramMediaInsight
from app.models.enums import IgConnectionStatus
from app.schemas import synced as s

SortKey = Literal["postedAt", "likes", "comments", "shares", "reach"]
FormatFilter = Literal["reel", "image", "video", "carousel", "story", "post"]
PlatformFilter = Literal["all", "instagram", "facebook"]

# Insight metrics the Instagram sync requests (app/services/instagram/sync.py MEDIA_METRICS) → API field.
IG_INSIGHT_FIELDS = {"shares": "shares", "saved": "saves", "reach": "reach", "views": "views", "total_interactions": "total_interactions"}
METRIC_FIELDS = ("likes", "comments", "shares", "saves", "reach", "views", "impressions", "total_interactions")


def _metric(value: int | None, captured_at: datetime | None) -> s.SyncedMetricOut:
    if value is None:
        return s.SyncedMetricOut(value=None, status="unavailable", captured_at=None)
    return s.SyncedMetricOut(value=int(value), status="reported", captured_at=captured_at)


NOT_APPLICABLE = s.SyncedMetricOut(value=None, status="not_applicable", captured_at=None)


def instagram_format(media_type: str | None, product_type: str | None) -> str:
    product = (product_type or "").upper()
    kind = (media_type or "").upper()
    if product == "REELS":
        return "reel"
    if product == "STORY":
        return "story"
    return {"CAROUSEL_ALBUM": "carousel", "VIDEO": "video", "IMAGE": "image"}.get(kind, "other")


def _instagram_format_clause(fmt: str):
    product = func.upper(func.coalesce(InstagramMedia.media_product_type, ""))
    kind = func.upper(func.coalesce(InstagramMedia.media_type, ""))
    not_special = product.not_in(("REELS", "STORY"))
    return {
        "reel": product == "REELS",
        "story": product == "STORY",
        "carousel": not_special & (kind == "CAROUSEL_ALBUM"),
        "video": not_special & (kind == "VIDEO"),
        "image": not_special & (kind == "IMAGE"),
    }[fmt]


# ------------------------------------------------------------------------------------------------ sources
def sync_sources(db: Session) -> list[s.SyncSourceOut]:
    """Every Instagram account and Facebook Page of this workspace that has synced rows or is still connected.

    A disconnected account keeps its stored rows (they are shown, with the account marked disconnected), so it is
    listed while it holds media or posts."""
    out: list[s.SyncSourceOut] = []
    media_owners = select(InstagramMedia.connection_id).distinct()
    for c in db.scalars(select(InstagramConnection).where(or_(InstagramConnection.status != IgConnectionStatus.disconnected,
                                                               InstagramConnection.id.in_(media_owners)))
                        .order_by(InstagramConnection.username, InstagramConnection.id)):
        out.append(s.SyncSourceOut(platform="instagram", id=c.id, name=f"@{c.username}", status=str(c.status), last_synced_at=c.last_synced_at))
    post_owners = select(FacebookPost.page_id).distinct()
    for p in db.scalars(select(FacebookPage).where(or_(FacebookPage.status != "disconnected", FacebookPage.id.in_(post_owners)))
                        .order_by(FacebookPage.name, FacebookPage.id)):
        out.append(s.SyncSourceOut(platform="facebook", id=p.id, name=p.name, status=p.status, last_synced_at=p.last_synced_at))
    return out


def last_synced(sources: list[s.SyncSourceOut]) -> datetime | None:
    stamps = [x.last_synced_at for x in sources if x.last_synced_at]
    return max(stamps) if stamps else None


# ------------------------------------------------------------------------------------------------ candidates
@dataclass(frozen=True)
class _Key:
    platform: str
    id: str
    posted_at: datetime | None
    sort_value: int | None


def _latest_insight_values(db: Session, media_ids: list[str] | None, metric: str) -> dict[str, int | None]:
    """media id → the value of ``metric`` in that media's newest snapshot (None when it was unavailable or absent)."""
    newest = select(InstagramMediaInsight.media_id, func.max(InstagramMediaInsight.captured_at).label("at")).group_by(InstagramMediaInsight.media_id)
    if media_ids is not None:
        newest = newest.where(InstagramMediaInsight.media_id.in_(media_ids))
    sub = newest.subquery()
    rows = db.execute(select(InstagramMediaInsight.media_id, InstagramMediaInsight.value)
                      .join(sub, (InstagramMediaInsight.media_id == sub.c.media_id) & (InstagramMediaInsight.captured_at == sub.c.at))
                      .where(InstagramMediaInsight.metric == metric))
    return {media_id: value for media_id, value in rows}


def _instagram_keys(db: Session, *, q: str | None, fmt: str | None, sort: str) -> list[_Key]:
    if fmt == "post":
        return []
    stmt = (select(InstagramMedia.id, InstagramMedia.posted_at, InstagramMedia.like_count, InstagramMedia.comments_count)
            .join(InstagramConnection, InstagramConnection.id == InstagramMedia.connection_id)
            .where(InstagramMedia.removed_at.is_(None)))
    if q:
        stmt = stmt.where(InstagramMedia.caption.ilike(f"%{_escape(q)}%", escape="\\"))
    if fmt:
        stmt = stmt.where(_instagram_format_clause(fmt))
    rows = db.execute(stmt).all()
    insight = None
    if sort in ("shares", "reach"):
        insight = _latest_insight_values(db, None, sort)
    keys = []
    for media_id, posted_at, likes, comments in rows:
        value = {"likes": likes, "comments": comments}.get(sort) if insight is None else insight.get(media_id)
        keys.append(_Key("instagram", media_id, posted_at, value))
    return keys


def _facebook_keys(db: Session, *, q: str | None, fmt: str | None, sort: str) -> list[_Key]:
    if fmt and fmt != "post":
        return []
    stmt = (select(FacebookPost.id, FacebookPost.created_time, FacebookPost.likes, FacebookPost.comments, FacebookPost.shares, FacebookPost.reach)
            .join(FacebookPage, FacebookPage.id == FacebookPost.page_id)
            .where(FacebookPost.status == "published"))
    if q:
        stmt = stmt.where(FacebookPost.message.ilike(f"%{_escape(q)}%", escape="\\"))
    keys = []
    for post_id, created, likes, comments, shares, reach in db.execute(stmt).all():
        value = {"likes": likes, "comments": comments, "shares": shares, "reach": reach}.get(sort)
        keys.append(_Key("facebook", post_id, created, value))
    return keys


def _escape(q: str) -> str:
    return q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _sorted(keys: list[_Key], sort: str, direction: str) -> list[_Key]:
    """Stable, deterministic order. Items without a reported sort value go last in both directions."""
    if sort == "postedAt":
        dated = sorted((k for k in keys if k.posted_at), key=lambda k: (k.posted_at, k.id), reverse=direction == "desc")
        return dated + sorted((k for k in keys if not k.posted_at), key=lambda k: k.id)
    known = [k for k in keys if k.sort_value is not None]
    if direction == "desc":
        known.sort(key=lambda k: (-k.sort_value, _neg_time(k.posted_at), k.id))  # type: ignore[operator]
    else:
        known.sort(key=lambda k: (k.sort_value, _neg_time(k.posted_at), k.id))
    unknown = sorted((k for k in keys if k.sort_value is None), key=lambda k: (_neg_time(k.posted_at), k.id))
    return known + unknown


def _neg_time(value: datetime | None) -> float:
    """Newest first as a tie-breaker; undated last."""
    return -value.timestamp() if value else float("inf")


# ------------------------------------------------------------------------------------------------ items
def _instagram_items(db: Session, ids: list[str]) -> dict[str, s.SyncedContentItemOut]:
    if not ids:
        return {}
    media = list(db.scalars(select(InstagramMedia).join(InstagramConnection, InstagramConnection.id == InstagramMedia.connection_id)
                            .where(InstagramMedia.id.in_(ids))))
    connections = {c.id: c for c in db.scalars(select(InstagramConnection).where(InstagramConnection.id.in_({m.connection_id for m in media})))}
    snapshots = _latest_snapshots(db, [m.id for m in media])
    return {m.id: _instagram_item(m, connections[m.connection_id], snapshots.get(m.id, {})) for m in media}


def _latest_snapshots(db: Session, media_ids: list[str]) -> dict[str, dict[str, InstagramMediaInsight]]:
    if not media_ids:
        return {}
    newest = (select(InstagramMediaInsight.media_id, func.max(InstagramMediaInsight.captured_at).label("at"))
              .where(InstagramMediaInsight.media_id.in_(media_ids)).group_by(InstagramMediaInsight.media_id).subquery())
    out: dict[str, dict[str, InstagramMediaInsight]] = {}
    for row in db.scalars(select(InstagramMediaInsight).join(newest, (InstagramMediaInsight.media_id == newest.c.media_id)
                                                             & (InstagramMediaInsight.captured_at == newest.c.at))):
        out.setdefault(row.media_id, {})[row.metric] = row
    return out


def _instagram_item(m: InstagramMedia, c: InstagramConnection, snapshot: dict[str, InstagramMediaInsight]) -> s.SyncedContentItemOut:
    object_at = m.last_seen_at  # like_count / comments_count are refreshed whenever a sync sees the media
    metrics: dict[str, s.SyncedMetricOut] = {
        "likes": _metric(m.like_count, object_at),
        "comments": _metric(m.comments_count, object_at),
        "impressions": NOT_APPLICABLE,  # not requested for Instagram media (Meta replaced it with views)
    }
    for meta_name, field in IG_INSIGHT_FIELDS.items():
        row = snapshot.get(meta_name)
        metrics[field] = _metric(row.value if row else None, row.captured_at if row else None)
    insight_at = max((r.captured_at for r in snapshot.values()), default=None)
    stamps = [x for x in (object_at, insight_at) if x]
    return s.SyncedContentItemOut(
        id=m.id, platform="instagram", account_id=c.id, account_name=f"@{c.username}", format=instagram_format(m.media_type, m.media_product_type),
        media_type=m.media_product_type if (m.media_product_type or "").upper() in ("REELS", "STORY") else m.media_type,
        caption=m.caption, permalink=m.permalink, thumbnail_url=m.thumbnail_url or m.media_url, posted_at=m.posted_at,
        metrics=s.SyncedContentMetricsOut(**metrics), synced_at=max(stamps) if stamps else None,
    )


def _facebook_items(db: Session, ids: list[str]) -> dict[str, s.SyncedContentItemOut]:
    if not ids:
        return {}
    posts = list(db.scalars(select(FacebookPost).join(FacebookPage, FacebookPage.id == FacebookPost.page_id).where(FacebookPost.id.in_(ids))))
    pages = {p.id: p for p in db.scalars(select(FacebookPage).where(FacebookPage.id.in_({p.page_id for p in posts})))}
    return {p.id: _facebook_item(p, pages[p.page_id]) for p in posts}


def _facebook_item(p: FacebookPost, page: FacebookPage) -> s.SyncedContentItemOut:
    at = p.last_synced_at
    metrics = s.SyncedContentMetricsOut(
        likes=_metric(p.likes, at), comments=_metric(p.comments, at), shares=_metric(p.shares, at),
        reach=_metric(p.reach, at), impressions=_metric(p.impressions, at),
        saves=NOT_APPLICABLE, views=NOT_APPLICABLE, total_interactions=NOT_APPLICABLE,
    )
    return s.SyncedContentItemOut(
        id=p.id, platform="facebook", account_id=page.id, account_name=page.name, format="post", media_type=p.type, caption=p.message,
        permalink=p.permalink, thumbnail_url=p.media_url, posted_at=p.created_time, metrics=metrics, synced_at=at,
    )


# ------------------------------------------------------------------------------------------------ public
def list_content(db: Session, *, platform: str = "all", q: str | None = None, fmt: str | None = None, sort: str = "postedAt",
                 direction: str = "desc", page: int = 1, page_size: int = 24) -> s.SyncedContentPageOut:
    keys = _instagram_keys(db, q=q, fmt=fmt, sort=sort) + _facebook_keys(db, q=q, fmt=fmt, sort=sort)
    counts = s.SyncedCountsOut(all=len(keys), instagram=sum(k.platform == "instagram" for k in keys),
                               facebook=sum(k.platform == "facebook" for k in keys))
    if platform in ("instagram", "facebook"):
        keys = [k for k in keys if k.platform == platform]
    ordered = _sorted(keys, sort, direction)
    start = (page - 1) * page_size
    window = ordered[start:start + page_size]
    ig = _instagram_items(db, [k.id for k in window if k.platform == "instagram"])
    fb = _facebook_items(db, [k.id for k in window if k.platform == "facebook"])
    items = [(ig if k.platform == "instagram" else fb)[k.id] for k in window]
    sources = sync_sources(db)
    return s.SyncedContentPageOut(items=items, total=len(ordered), counts=counts, page=page, page_size=page_size, sources=sources,
                                  last_synced_at=last_synced(sources))


def get_content(db: Session, item_id: str) -> s.SyncedContentDetailOut:
    media = db.scalar(select(InstagramMedia).join(InstagramConnection, InstagramConnection.id == InstagramMedia.connection_id)
                      .where(InstagramMedia.id == item_id, InstagramMedia.removed_at.is_(None)))
    if media is not None:
        connection = db.get(InstagramConnection, media.connection_id)
        assert connection is not None
        rows = list(db.scalars(select(InstagramMediaInsight).where(InstagramMediaInsight.media_id == media.id)
                               .order_by(InstagramMediaInsight.captured_at, InstagramMediaInsight.metric)))
        latest = _latest_snapshots(db, [media.id]).get(media.id, {})
        history = [s.MetricObservationOut(metric=IG_INSIGHT_FIELDS.get(r.metric, r.metric), value=r.value,
                                          status="reported" if r.status == "ok" and r.value is not None else "unavailable",
                                          captured_at=r.captured_at) for r in rows]
        stored = db.scalar(select(func.count()).select_from(InstagramComment).where(InstagramComment.media_id == media.id)) or 0
        return s.SyncedContentDetailOut(item=_instagram_item(media, connection, latest), history=history, history_available=True,
                                        stored_comments=stored, sources=sync_sources(db))
    post = db.scalar(select(FacebookPost).join(FacebookPage, FacebookPage.id == FacebookPost.page_id)
                     .where(FacebookPost.id == item_id, FacebookPost.status == "published"))
    if post is None:
        raise NotFoundError("Content", item_id)
    page = db.get(FacebookPage, post.page_id)
    assert page is not None
    stored = db.scalar(select(func.count()).select_from(FacebookComment).where(FacebookComment.post_id == post.id)) or 0
    return s.SyncedContentDetailOut(item=_facebook_item(post, page), history=[], history_available=False, stored_comments=stored,
                                    sources=sync_sources(db))
