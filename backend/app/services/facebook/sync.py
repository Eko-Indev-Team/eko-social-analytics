"""Facebook Page sync: Page profile, posts (+ post insights), scheduled posts and comments every
``FACEBOOK_SYNC_INTERVAL_MINUTES``; daily Page insights once per UTC day.

All writes are upserts keyed by Meta's ids (``uq_facebook_posts_page_id_fb_post_id``,
``uq_facebook_comments_page_id_fb_comment_id``, ``uq_facebook_page_daily_page_id_date``), so a retried or duplicated
run never creates duplicates. A metric Meta does not return stays NULL.

Error handling (worker): token errors (code 190 / HTTP 401) → Page ``expired``; permission errors → ``action_required``;
rate limits and outages → :class:`RetryLater` (the durable job in ``jobs.py`` retries with bounded backoff).

X-5: a run started for a credential generation does nothing if the Page's credential changed before it started, and
neither its results nor its provider errors are recorded if the Page's credential changed (or its job claim was taken
over) before they are committed: a stale token error can never expire a newer credential.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.tenancy import bind_workspace
from app.models import FacebookComment, FacebookPage, FacebookPageDaily, FacebookPost
from app.services import notification_events
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher, TokenDecryptError

from . import connections as conn
from .provider import FacebookClient, FacebookError

logger = logging.getLogger("nadia.facebook")

# Daily Page metrics → candidate Graph metric names, first one Meta accepts wins (Meta renamed several in 2025:
# impressions → media views). Values that no candidate returns stay NULL.
PAGE_DAILY_METRICS: dict[str, tuple[str, ...]] = {
    "followers": ("page_follows", "page_fans"),
    "new_followers": ("page_daily_follows_unique", "page_fan_adds_unique"),
    "unfollows": ("page_daily_unfollows_unique", "page_fan_removes_unique"),
    "reach": ("page_total_media_view_unique", "page_impressions_unique"),
    "impressions": ("page_media_view", "page_impressions"),
    "engagements": ("page_post_engagements",),
    "page_views": ("page_views_total",),
}
POST_METRICS: dict[str, tuple[str, ...]] = {
    "reach": ("post_total_media_view_unique", "post_impressions_unique"),
    "impressions": ("post_media_view", "post_impressions"),
    "engaged_users": ("post_engaged_users", "post_clicks_unique"),
}
POST_INSIGHTS_MAX_AGE = timedelta(days=90)


class RetryLater(Exception):
    """Transient failure (rate limit / outage): try the whole sync again after ``seconds``."""

    def __init__(self, seconds: int, code: str) -> None:
        super().__init__(code)
        self.seconds = seconds
        self.code = code


@dataclass
class SyncResult:
    posts: int = 0
    comments: int = 0
    days: int = 0
    insights: bool = False
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- parsing helpers
def parse_time(value: object) -> datetime | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if len(text) >= 5 and text[-5] in "+-" and text[-4:].isdigit():  # Graph style +0000
        text = f"{text[:-2]}:{text[-2:]}"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _count(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and value >= 0:
        return int(value)
    if isinstance(value, dict):  # {"count": n} (shares) or {"summary": {"total_count": n}} (likes/comments)
        if "count" in value:
            return _count(value["count"])
        summary = value.get("summary")
        if isinstance(summary, dict):
            return _count(summary.get("total_count"))
    return None


def _metric_value(values: list) -> int | None:
    for entry in reversed(values or []):
        if isinstance(entry, dict):
            value = entry.get("value")
            if isinstance(value, int | float) and not isinstance(value, bool):
                return int(value)
    return None


# --------------------------------------------------------------------------- posts
def apply_post(post: FacebookPost, data: dict, *, now: datetime) -> None:
    if "message" in data:
        post.message = data.get("message") or None
    if data.get("permalink_url"):
        post.permalink = str(data["permalink_url"])
    created = parse_time(data.get("created_time"))
    if created:
        post.created_time = created
    if data.get("status_type"):
        post.type = str(data["status_type"])[:64]
    if data.get("full_picture"):
        post.media_url = str(data["full_picture"])
    for column, key in (("likes", "likes"), ("comments", "comments"), ("shares", "shares")):
        if key in data:
            setattr(post, column, _count(data[key]))
    scheduled = parse_time(data.get("scheduled_publish_time"))
    if data.get("is_published") is False and scheduled:
        post.status = "scheduled"
        post.scheduled_publish_time = scheduled
    elif data.get("is_published") is not False:
        post.status = "published"
    post.last_synced_at = now


def upsert_post(db: Session, page: FacebookPage, data: dict, *, now: datetime) -> FacebookPost:
    fb_id = str(data["id"])
    post = db.scalar(select(FacebookPost).where(FacebookPost.page_id == page.id, FacebookPost.fb_post_id == fb_id))
    if post is None:
        post = FacebookPost(id=f"fbpo_{secrets.token_hex(8)}", workspace_id=page.workspace_id, page_id=page.id, fb_post_id=fb_id,
                            status="published")
        db.add(post)
    apply_post(post, data, now=now)
    return post


def resolve_metrics(client: FacebookClient, token: str, object_id: str, mapping: dict[str, tuple[str, ...]], **kwargs) -> dict[str, str]:
    """Column → the metric name Meta accepts for it (probed once per sync; renamed or unsupported metrics are skipped)."""
    first = {column: candidates[0] for column, candidates in mapping.items()}
    try:
        client.insights(token, object_id, ",".join(first.values()), **kwargs)
        return first
    except FacebookError as exc:
        if exc.kind not in ("invalid_request", "not_found"):
            raise
    resolved: dict[str, str] = {}
    for column, candidates in mapping.items():
        for metric in candidates:
            try:
                client.insights(token, object_id, metric, **kwargs)
            except FacebookError as exc:
                if exc.kind in ("invalid_request", "not_found"):
                    continue
                raise
            resolved[column] = metric
            break
    return resolved


def rotating_window(items: list, size: int, now: datetime) -> list:
    """``size`` items from an offset that moves every hour: each item gets its turn without any stored state."""
    if size <= 0 or len(items) <= size:
        return items[:max(size, 0)]
    start = int(now.timestamp() // 3600) * size % len(items)
    return (items + items)[start:start + size]


def refresh_post_insights(client: FacebookClient, token: str, post: FacebookPost, metrics: dict[str, str]) -> None:
    """One batched call per post; a metric Meta does not return becomes NULL."""
    if not metrics:
        return
    try:
        rows = client.insights(token, post.fb_post_id, ",".join(metrics.values()), period="lifetime")
    except FacebookError as exc:
        if exc.kind in ("invalid_request", "not_found"):
            return
        raise
    values = {row.get("name"): _metric_value(row.get("values") or []) for row in rows}
    for column, metric in metrics.items():
        setattr(post, column, values.get(metric))


# --------------------------------------------------------------------------- comments
def sync_comments(db: Session, client: FacebookClient, token: str, page: FacebookPage, post: FacebookPost) -> int:
    rows, complete = client.comments(token, post.fb_post_id)
    existing = {c.fb_comment_id: c for c in db.scalars(select(FacebookComment).where(FacebookComment.post_id == post.id))}
    seen: set[str] = set()
    page_replies: dict[str, str] = {}  # parent fb id → our reply fb id
    for data in rows:
        fb_id = str(data["id"])
        seen.add(fb_id)
        author = data.get("from") if isinstance(data.get("from"), dict) else {}
        from_page = str(author.get("id") or "") == page.page_id
        parent = data.get("parent") if isinstance(data.get("parent"), dict) else None
        parent_id = str(parent["id"]) if parent and parent.get("id") else None
        comment = existing.get(fb_id)
        if comment is None:
            comment = FacebookComment(id=f"fbcm_{secrets.token_hex(8)}", workspace_id=page.workspace_id, page_id=page.id, post_id=post.id,
                                      fb_comment_id=fb_id, replied_by_page=False, is_hidden=False, from_page=False)
            db.add(comment)
            existing[fb_id] = comment
        comment.parent_id = parent_id
        comment.author_name = str(author["name"])[:200] if author.get("name") else None
        comment.from_page = from_page
        comment.message = data.get("message") or None
        comment.created_time = parse_time(data.get("created_time"))
        comment.like_count = _count(data.get("like_count"))
        if isinstance(data.get("is_hidden"), bool):
            comment.is_hidden = data["is_hidden"]
        if from_page and parent_id:
            page_replies.setdefault(parent_id, fb_id)
    for parent_id, reply_id in page_replies.items():
        parent = existing.get(parent_id)
        if parent is not None:
            parent.replied_by_page = True
            parent.our_reply_id = parent.our_reply_id or reply_id
    if complete:  # we saw every comment: the rest were deleted on Facebook
        for fb_id, comment in existing.items():
            if fb_id not in seen:
                db.delete(comment)
    return len(rows)


# --------------------------------------------------------------------------- daily insights
def _day_of(end_time: object) -> date | None:
    """Meta's day-period ``end_time`` is the end of the day it measures (midnight Pacific in UTC): value belongs to the day before."""
    moment = parse_time(end_time)
    return (moment - timedelta(days=1)).date() if moment else None


def sync_daily(db: Session, client: FacebookClient, token: str, page: FacebookPage, *, now: datetime, days: int) -> int:
    since_day = now.date() - timedelta(days=days)
    since = int(datetime.combine(since_day, time.min, tzinfo=timezone.utc).timestamp())
    until = int(now.timestamp())
    series: dict[date, dict[str, int]] = {}
    for column, candidates in PAGE_DAILY_METRICS.items():
        for metric in candidates:
            try:
                rows = client.insights(token, page.page_id, metric, period="day", since=since, until=until)
            except FacebookError as exc:
                if exc.kind in ("invalid_request", "not_found"):
                    continue  # metric renamed / unsupported for this Page: try the next name
                raise
            for row in rows:
                if row.get("name") != metric:
                    continue
                for entry in row.get("values") or []:
                    day = _day_of(entry.get("end_time")) if isinstance(entry, dict) else None
                    value = entry.get("value") if isinstance(entry, dict) else None
                    if day and isinstance(value, int | float) and not isinstance(value, bool):
                        series.setdefault(day, {})[column] = int(value)
            break
    today = now.date()
    if page.followers_count is not None and "followers" not in series.get(today, {}):
        series.setdefault(today, {})["followers"] = page.followers_count  # today's observed Page count
    existing = {d.date: d for d in db.scalars(select(FacebookPageDaily).where(FacebookPageDaily.page_id == page.id,
                                                                              FacebookPageDaily.date >= since_day))}
    for day, values in series.items():
        row = existing.get(day)
        if row is None:
            row = FacebookPageDaily(workspace_id=page.workspace_id, page_id=page.id, date=day, captured_at=now)
            db.add(row)
            existing[day] = row
        for column, value in values.items():
            setattr(row, column, value)
        row.captured_at = now
    return len(series)


# --------------------------------------------------------------------------- one page
def insights_due(page: FacebookPage, now: datetime) -> bool:
    return page.insights_synced_at is None or page.insights_synced_at.date() < now.date()


def sync_page(db: Session, settings: Settings, client: FacebookClient, token: str, page: FacebookPage, *, now: datetime,
              include_insights: bool | None = None) -> SyncResult:
    """Fetch and store everything for one Page. Raises FacebookError for errors that stop the whole sync."""
    result = SyncResult()
    conn.apply_page_profile(page, client.page(token, page.page_id))

    rows, complete = client.posts(token, page.page_id, limit=settings.facebook_sync_max_posts)
    seen: set[str] = set()
    posts: list[FacebookPost] = []
    for data in rows:
        post = upsert_post(db, page, data, now=now)
        seen.add(post.fb_post_id)
        posts.append(post)
    result.posts = len(rows)
    oldest = min((p.created_time for p in posts if p.created_time), default=None)
    for stored in db.scalars(select(FacebookPost).where(FacebookPost.page_id == page.id, FacebookPost.status == "published")):
        if stored.fb_post_id in seen or stored.created_time is None or stored.media_kind == "video":
            continue  # a video row holds Meta's video id, which the posts list does not return
        if complete or (oldest is not None and stored.created_time >= oldest):
            stored.status = "deleted"  # no longer on the Page

    try:
        scheduled = client.scheduled_posts(token, page.page_id)
    except FacebookError as exc:
        if exc.kind not in ("permission_denied", "invalid_request"):
            raise
        scheduled = None
        result.warnings.append("scheduled_posts_unavailable")
    if scheduled is not None:
        scheduled_ids = set()
        for data in scheduled:
            data = {**data, "is_published": False}
            post = upsert_post(db, page, data, now=now)
            scheduled_ids.add(post.fb_post_id)
        for stored in db.scalars(select(FacebookPost).where(FacebookPost.page_id == page.id, FacebookPost.status == "scheduled")):
            if stored.media_kind == "video":
                continue  # scheduled videos are not listed by /scheduled_posts as feed posts (not verified live)
            if stored.fb_post_id not in scheduled_ids and stored.fb_post_id not in seen and \
                    (stored.scheduled_publish_time is None or stored.scheduled_publish_time > now):
                stored.status = "deleted"  # cancelled on Facebook
    db.flush()

    recent = sorted((p for p in posts if p.status == "published"), key=lambda p: p.created_time or now, reverse=True)
    try:
        cap = settings.facebook_sync_max_post_insights
        dated = [p for p in recent if p.created_time]
        fresh = [p for p in dated if now - p.created_time <= POST_INSIGHTS_MAX_AGE][:cap]
        # Older posts that never got views/reach (e.g. first stored by the full-history read) get them once, a batch
        # per run; the batch moves every hour, so a post Meta never answers for cannot hold up the others.
        fresh_ids = {p.fb_post_id for p in fresh}
        missing = [p for p in dated if p.fb_post_id not in fresh_ids and p.reach is None and p.impressions is None]
        insight_posts = fresh + rotating_window(missing, cap, now)
        metrics = resolve_metrics(client, token, insight_posts[0].fb_post_id, POST_METRICS, period="lifetime") if insight_posts else {}
        for post in insight_posts:
            refresh_post_insights(client, token, post, metrics)
    except FacebookError as exc:
        if exc.kind != "permission_denied":
            raise
        result.warnings.append("post_insights_permission")
    try:
        for post in [p for p in recent if p.comments != 0][:settings.facebook_sync_comment_posts]:
            result.comments += sync_comments(db, client, token, page, post)
    except FacebookError as exc:
        if exc.kind != "permission_denied":
            raise
        result.warnings.append("comments_permission")
    page.posts_synced_at = now

    if include_insights or (include_insights is None and insights_due(page, now)):
        days = settings.facebook_insights_days if page.insights_synced_at else 90
        try:
            result.days = sync_daily(db, client, token, page, now=now, days=days)
            page.insights_synced_at = now
            result.insights = True
        except FacebookError as exc:
            if exc.kind != "permission_denied":
                raise
            result.warnings.append("insights_permission")
    db.flush()
    return result


def _finish_ok(settings: Settings, page: FacebookPage, result: SyncResult, now: datetime) -> None:
    page.last_synced_at = now
    missing = conn.missing_scopes(settings, page.granted_scopes)
    permission_warnings = [w for w in result.warnings if w.endswith("_permission")]
    if missing or permission_warnings:
        conn.mark_action_required(page, ("Some Page permissions were not granted: " + ", ".join(missing) + ".") if missing else None)
    else:
        page.status = "connected"
        page.last_error_code = page.last_error = None


def handle_failure(page: FacebookPage, exc: FacebookError) -> None:
    """Record a provider failure on the Page (token → expired, permission → action_required)."""
    if exc.kind == "token_invalid":
        conn.mark_expired(page)
    elif exc.kind == "permission_denied":
        conn.mark_action_required(page)
    else:
        page.last_error_code = exc.kind
        page.last_error = exc.safe_message


def run_page_sync(session_factory, settings: Settings, *, client_factory: Callable[[], FacebookClient],
                  cipher_factory: Callable[[], TokenCipher], page_id: str, include_insights: bool | None = None,
                  attempt: int = 0, generation: int | None = None, fence: Callable[[Session], bool] | None = None) -> str:
    """Sync one Page (called by the durable job). Returns ok / failed / expired / skipped / missing / stale / fenced;
    raises :class:`RetryLater` for transient failures.

    ``generation`` is the Page credential generation the job was queued with; ``fence`` (job claim still current) is
    checked, under the job row lock, immediately before anything is committed."""
    with session_factory() as db:
        page = db.get(FacebookPage, page_id, with_for_update=True)  # unbound worker session
        if page is None:
            return "missing"
        bind_workspace(db, page.workspace_id)
        if generation is not None and (page.credential_generation or 0) != generation:
            return "stale"  # replaced, revoked or disconnected since the job was queued: never call Meta with it
        if page.status not in conn.ACTIVE_STATUSES:
            return "skipped"
        if fence is not None and not fence(db):
            return "fenced"
        now = utcnow()
        try:
            token = conn.page_token(cipher_factory(), page)
        except TokenDecryptError:
            conn.mark_expired(page, "The stored Page token can no longer be decrypted (encryption key changed). Reconnect the Page.")
            notification_events.reauth_required(db, platform="facebook", connection_id=page.id, name=page.name,
                                                   generation=page.credential_generation)
            db.commit()
            return "expired"
        client = client_factory()
        try:
            result = sync_page(db, settings, client, token, page, now=now, include_insights=include_insights)
        except FacebookError as exc:
            db.rollback()
            page = db.get(FacebookPage, page_id, with_for_update=True, populate_existing=True)
            if page is None:
                return "missing"
            if generation is not None and (page.credential_generation or 0) != generation:
                db.rollback()
                return "stale"  # the error belongs to the old credential: it must not expire or flag the new one
            if page.status not in conn.ACTIVE_STATUSES:
                return "skipped"
            if fence is not None and not fence(db):
                db.rollback()
                return "fenced"
            handle_failure(page, exc)
            if exc.kind in ("token_invalid", "permission_denied"):
                notification_events.reauth_required(db, platform="facebook", connection_id=page.id, name=page.name,
                                                   generation=page.credential_generation)
            elif exc.kind not in ("rate_limited", "unavailable"):  # transient failures are retried, not announced
                notification_events.sync_failed(db, platform="facebook", connection_id=page.id, name=page.name, reason=exc.kind)
            db.commit()
            if exc.kind in ("rate_limited", "unavailable"):
                wait = exc.retry_after or min(3600, 60 * (2 ** attempt))
                raise RetryLater(int(wait), exc.kind) from None
            logger.warning("Facebook Page sync failed kind=%s page=%s", exc.kind, page_id)
            return "expired" if exc.kind == "token_invalid" else "failed"
        finally:
            client.close()
        if generation is not None and not conn.still_current(db, page, generation):
            db.rollback()
            return "stale"  # results fetched with a credential that is no longer the stored one are discarded
        if fence is not None and not fence(db):
            db.rollback()
            return "fenced"  # the job was taken over (lease expired): the newer claim owns the Page's results
        _finish_ok(settings, page, result, now)
        db.commit()
        return "ok"


def due_pages(db: Session, settings: Settings, *, now: datetime | None = None, limit: int = 200) -> list[str]:
    """Pages whose posts/comments refresh is due (insights ride along once a day)."""
    now = now or utcnow()
    cutoff = now - timedelta(minutes=settings.facebook_sync_interval_minutes) + timedelta(seconds=30)
    rows = db.scalars(select(FacebookPage.id).where(
        FacebookPage.status.in_(conn.ACTIVE_STATUSES),
        (FacebookPage.posts_synced_at.is_(None)) | (FacebookPage.posts_synced_at < cutoff),
    ).order_by(FacebookPage.posts_synced_at.asc().nulls_first()).limit(limit))
    return list(rows)


def schedule_due(db: Session, settings: Settings, dispatcher: Callable[[str, float], None] | None) -> int:
    """Queue durable jobs for due Pages (see ``jobs.schedule_due``); returns how many were created."""
    from . import jobs

    return jobs.schedule_due(db, settings, dispatcher)


def purge_post(db: Session, post: FacebookPost) -> None:
    db.execute(delete(FacebookComment).where(FacebookComment.post_id == post.id))
