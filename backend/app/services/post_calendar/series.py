"""Repeating posts ("Repeat" in the composers): a series of Facebook Page or Instagram posts on a daily, weekday or weekly
rule, like Meta Business Suite's repeat option.

A series is expanded into its dates once, when it is created (at most ``MAX_OCCURRENCES`` posts, at most
``MAX_SPAN`` ahead, times in India time). Each date is a ``PostSeriesItem``. A date inside the platform's scheduling
window becomes a real post right away (Facebook: scheduled on Meta, 10 minutes to 30 days ahead; Instagram: a NADIA
publication, up to 75 days ahead); a later date stays ``pending`` in NADIA and the calendar job (``tick``) turns it into a
post once it comes inside the window. Every post is checked again when it is made: the series is still active, its
creator is still an active member allowed to publish, the text passes the compliance rules (a ``block`` marks that date
``failed``) and the workspace still allows writes to Meta. "Cancel series" cancels every date still to come, including
the ones already scheduled on Meta.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError, ConflictError, NotFoundError, UnprocessableError
from app.models import FacebookPage, FacebookPost, InstagramPublication, PostSeries, PostSeriesItem, TeamMember
from app.models.enums import MemberStatus
from app.services.audit import record_activity
from app.services.common import utcnow
from app.services.demo_policy import ensure_provider_writes_allowed, integration_read_only, provider_writes_allowed
from app.services.permissions import has_permission

from . import first_comment as fc

logger = logging.getLogger("nadia.post_calendar.series")

TZ = ZoneInfo("Asia/Kolkata")
FREQUENCIES = ("daily", "weekdays", "weekly")
MAX_OCCURRENCES = 90
MAX_SPAN = timedelta(days=365)
FB_WINDOW = timedelta(days=30)          # actions.SCHEDULE_MAX
FB_MIN_AHEAD = timedelta(minutes=12)    # Meta's 10 minutes plus a margin for the job's 2-minute beat
IG_WINDOW = timedelta(days=75)          # publishing.MAX_SCHEDULE_AHEAD
IG_MIN_AHEAD = timedelta(minutes=2)
MAX_ATTEMPTS = 5
TRANSIENT = ("rate_limited", "unavailable", "bad_response")
PERMISSION = {"facebook": "facebook:publish", "instagram": "instagram:publish"}


@dataclass
class Rule:
    frequency: str
    weekdays: list[int]          # 0 = Monday … 6 = Sunday (weekly only)
    until: date | None
    count: int | None

    def as_json(self) -> dict[str, Any]:
        return {"frequency": self.frequency, "weekdays": self.weekdays, "until": self.until.isoformat() if self.until else None,
                "count": self.count, "timezone": "Asia/Kolkata"}


def parse_rule(raw: dict[str, Any] | None) -> Rule:
    raw = raw or {}
    frequency = str(raw.get("frequency") or "")
    if frequency not in FREQUENCIES:
        raise UnprocessableError("Choose how often the post repeats: daily, weekdays or weekly.", details={"field": "repeat.frequency"})
    weekdays = sorted({int(d) for d in (raw.get("weekdays") or []) if str(d).lstrip("-").isdigit()})
    if frequency == "weekly":
        if not weekdays or any(d < 0 or d > 6 for d in weekdays):
            raise UnprocessableError("Pick at least one day of the week.", details={"field": "repeat.weekdays"})
    else:
        weekdays = []
    until = raw.get("until")
    count = raw.get("count")
    if (until in (None, "")) == (count in (None, "")):
        raise UnprocessableError("Say when the repeat ends: on a date, or after a number of posts.", details={"field": "repeat.until"})
    if until not in (None, ""):
        try:
            until = until if isinstance(until, date) else date.fromisoformat(str(until))
        except ValueError:
            raise UnprocessableError("The end date is not a valid date.", details={"field": "repeat.until"}) from None
        count = None
    else:
        until = None
        try:
            count = int(count)
        except (TypeError, ValueError):
            raise UnprocessableError("The number of posts must be a whole number.", details={"field": "repeat.count"}) from None
        if not 2 <= count <= MAX_OCCURRENCES:
            raise UnprocessableError(f"A repeating post makes 2 to {MAX_OCCURRENCES} posts.", details={"field": "repeat.count"})
    return Rule(frequency=frequency, weekdays=weekdays, until=until, count=count)


def expand(rule: Rule, first: datetime) -> list[datetime]:
    """Every date of the series (UTC), the first one included. The time of day is the first post's India time."""
    if first.tzinfo is None:
        raise UnprocessableError("The scheduled time needs a time zone.")
    local = first.astimezone(TZ)
    at = time(local.hour, local.minute, tzinfo=TZ)
    start = local.date()
    if rule.until is not None:
        if rule.until < start:
            raise UnprocessableError("The end date is before the first post.", details={"field": "repeat.until"})
        if rule.until - start > MAX_SPAN:
            raise UnprocessableError("A repeating post can run for at most one year.", details={"field": "repeat.until"})
    out: list[datetime] = []
    day = start
    while len(out) < (rule.count or MAX_OCCURRENCES + 1) and day - start <= MAX_SPAN:
        if rule.until is not None and day > rule.until:
            break
        weekday = day.weekday()
        if (rule.frequency == "daily" or (rule.frequency == "weekdays" and weekday < 5)
                or (rule.frequency == "weekly" and weekday in rule.weekdays) or day == start):
            out.append(datetime.combine(day, at).astimezone(timezone.utc))
        day += timedelta(days=1)
    if len(out) > MAX_OCCURRENCES:
        raise UnprocessableError(f"This repeat makes more than {MAX_OCCURRENCES} posts. Pick an earlier end date.",
                                 details={"field": "repeat.until", "max": MAX_OCCURRENCES})
    if len(out) < 2:
        raise UnprocessableError("This repeat makes only one post. Pick a later end date.", details={"field": "repeat.until"})
    return out


# ------------------------------------------------------------------------------------------------ compliance
def compliance_blocks(db: Session, text: str | None) -> list[dict[str, Any]]:
    from app.agents.compliance_rules import check_content, workspace_rules

    return [f for f in check_content(text, {"channel": "post"}, workspace_rules(db)) if f["severity"] == "block"]


def ensure_compliant(db: Session, text: str | None) -> None:
    blocks = compliance_blocks(db, text)
    if blocks:
        raise UnprocessableError("The post breaks a compliance rule: " + "; ".join(f["message"] for f in blocks),
                                 details={"field": "message", "findings": blocks})


# ------------------------------------------------------------------------------------------------ create
@dataclass
class Makers:
    """What turns one date into a real post (the request's clients, or the job's)."""
    settings: Any
    facebook_client: Any = None
    instagram_client: Any = None
    cipher: Any = None


def _text(series: PostSeries, item: PostSeriesItem) -> str | None:
    if item.message is not None:
        return item.message
    return series.content.get("message") if series.platform == "facebook" else series.content.get("caption")


def create_series(db: Session, makers: Makers, *, platform: str, member_id: str, target_id: str, content: dict[str, Any],
                  first: datetime, rule_raw: dict[str, Any], first_comment: dict[str, Any] | None) -> PostSeries:
    """Validate, expand, store and make the posts already inside the window. The first post is made inside the request:
    if Meta refuses it, nothing is kept. Later dates in the window are made too; one that fails is marked ``failed``."""
    if platform not in PERMISSION:
        raise UnprocessableError("Unknown platform.")
    rule = parse_rule(rule_raw)
    dates = expand(rule, first)
    now = utcnow()
    min_ahead = FB_MIN_AHEAD if platform == "facebook" else IG_MIN_AHEAD
    if dates[0] < now + min_ahead:
        minutes = int(min_ahead.total_seconds() // 60) + 3
        raise UnprocessableError(f"The first post of a repeat must be at least {minutes} minutes from now.", details={"field": "scheduledAt"})
    if platform == "facebook":
        page = db.get(FacebookPage, target_id)
        if page is None:
            raise NotFoundError("Facebook Page", target_id)
        ensure_provider_writes_allowed(db, page.workspace_id, "facebook.create_post")
        if content.get("videoAssetId"):
            raise UnprocessableError("A video cannot repeat yet. Schedule it once, or repeat a text or photo post.",
                                     details={"field": "videoAssetId"})
        text = content.get("message")
    else:
        from app.services.instagram.connections import usable_connection

        connection = usable_connection(db, target_id)
        ensure_provider_writes_allowed(db, connection.workspace_id, "instagram.publish")
        if content.get("kind") == "story":
            raise UnprocessableError("A story cannot repeat. Repeat a photo, carousel or reel.", details={"field": "kind"})
        text = content.get("caption")
    ensure_compliant(db, text)
    comment = None
    if first_comment and first_comment.get("enabled"):
        from .links import clean_comment

        comment = {"enabled": True, "text": clean_comment(db, first_comment.get("text"))}
    kind = (("photos" if content.get("photoAssetIds") else "photo" if content.get("imageAssetId") else "link" if content.get("link") else "text")
            if platform == "facebook" else str(content.get("kind")))
    series = PostSeries(id=f"pser_{secrets.token_hex(8)}", platform=platform, target_id=target_id, kind=kind, content=content,
                        rule=rule.as_json(), first_comment=comment or {}, status="active", created_by_member_id=member_id)
    db.add(series)
    db.flush()
    items = [PostSeriesItem(id=f"psi_{secrets.token_hex(8)}", series_id=series.id, occurrence=i + 1, scheduled_at=when, status="pending",
                            attempts=0) for i, when in enumerate(dates)]
    db.add_all(items)
    db.flush()
    window = FB_WINDOW if platform == "facebook" else IG_WINDOW
    _make(db, makers, series, items[0], raise_errors=True)  # an error here rolls the whole request back
    for item in items[1:]:
        if item.scheduled_at > now + window - timedelta(minutes=5):
            break
        _make(db, makers, series, item, raise_errors=False)
    _audit(db, series, "Repeating Post Scheduled",
           f"A {platform.title()} post repeats {_rule_words(rule)} ({len(items)} posts, first on "
           f"{dates[0].astimezone(TZ):%d %b %Y %H:%M} IST).", member_id)
    return series


def _rule_words(rule: Rule) -> str:
    if rule.frequency == "weekly":
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        return "every week on " + ", ".join(names[d] for d in rule.weekdays)
    return "every day" if rule.frequency == "daily" else "every weekday"


def _audit(db: Session, series: PostSeries, title: str, summary: str, actor_id: str | None) -> None:
    record_activity(db, workspace_id=series.workspace_id, category="content", kind="Publishing", kind_icon="event_repeat", kind_tone="neutral",
                    kind_icon_class="text-text-secondary", title=title, summary=summary, narrative=summary,
                    target={"label": series.platform.title(), "to": "/calendar", "module": "Publishing"}, actor_id=actor_id,
                    payload={"type": "POST_SERIES_" + title.upper().replace(" ", "_"), "series_id": series.id, "platform": series.platform})


def _make(db: Session, makers: Makers, series: PostSeries, item: PostSeriesItem, *, raise_errors: bool) -> None:
    """Turn one date into a post on its platform."""
    text = _text(series, item)
    blocks = compliance_blocks(db, text)
    if blocks:
        if raise_errors:
            ensure_compliant(db, text)
        item.status, item.error_code = "failed", "compliance_blocked"
        item.error_message = "; ".join(f["message"] for f in blocks)
        return
    item.attempts = (item.attempts or 0) + 1
    try:
        if series.platform == "facebook":
            post = _make_facebook(db, makers, series, item, text)
            item.facebook_post_id, item.status = post.id, "scheduled"
            if series.first_comment.get("enabled"):
                fc.attach_facebook(db, makers.settings, post, series.first_comment.get("text") or "", series.created_by_member_id,
                                   makers.facebook_client, makers.cipher)
        else:
            pub = _make_instagram(db, makers, series, item, text)
            item.instagram_publication_id, item.status = pub.id, "scheduled"
            if series.first_comment.get("enabled"):
                fc.attach_instagram(db, pub, series.first_comment.get("text") or "", series.created_by_member_id)
        item.error_code = item.error_message = None
    except ApiError as exc:
        if raise_errors:
            raise
        kind = (exc.details or {}).get("kind") if isinstance(exc.details, dict) else None
        kind = kind or exc.code
        if kind in TRANSIENT and item.attempts < MAX_ATTEMPTS:
            item.error_code, item.error_message = kind, exc.message
            return  # the job tries again
        item.status, item.error_code, item.error_message = "failed", kind, exc.message


def _make_facebook(db: Session, makers: Makers, series: PostSeries, item: PostSeriesItem, text: str | None) -> FacebookPost:
    from app.services.facebook import actions

    page = db.get(FacebookPage, series.target_id)
    if page is None:
        raise NotFoundError("Facebook Page", series.target_id)
    c = series.content
    body = actions.NewPost(message=text, link=c.get("link"), image_asset_id=c.get("imageAssetId"), scheduled_at=item.scheduled_at,
                           photo_asset_ids=list(c.get("photoAssetIds") or []))
    return actions.create_post(db, makers.facebook_client, makers.cipher, page=page, member_id=series.created_by_member_id, body=body)  # type: ignore[arg-type]


def _make_instagram(db: Session, makers: Makers, series: PostSeries, item: PostSeriesItem, text: str | None) -> InstagramPublication:
    from app.services.instagram import publishing as pub

    c = series.content
    items = [pub.ItemIn(type=i.get("type"), url=i.get("url"), asset_id=i.get("assetId")) for i in c.get("items") or []]
    created = pub.create_publication(db, makers.settings, member_id=series.created_by_member_id, connection_id=series.target_id,  # type: ignore[arg-type]
                                     kind=c.get("kind"), caption=text, items=items, scheduled_at=item.scheduled_at,
                                     share_to_feed=c.get("shareToFeed", True), alt_text=c.get("altText"), cover_url=c.get("coverUrl"))
    if created.status != "scheduled":
        created.status = "cancelled"
        raise ConflictError("The post was not scheduled.")
    return created


# ------------------------------------------------------------------------------------------------ cancel
def get_series(db: Session, series_id: str) -> PostSeries:
    series = db.get(PostSeries, series_id)
    if series is None:
        raise NotFoundError("Repeating post", series_id)
    return series


def series_items(db: Session, series_id: str) -> list[PostSeriesItem]:
    return list(db.scalars(select(PostSeriesItem).where(PostSeriesItem.series_id == series_id).order_by(PostSeriesItem.scheduled_at)))


def cancel_series(db: Session, makers: Makers, series: PostSeries, *, member_id: str | None) -> dict[str, int]:
    """Cancel every date still to come. Dates already scheduled on Meta are deleted there (Facebook) or cancelled in
    NADIA (Instagram); one that cannot be cancelled (already publishing) is left and counted."""
    if series.status == "cancelled":
        return {"cancelled": 0, "kept": 0}
    counts = {"cancelled": 0, "kept": 0}
    now = utcnow()
    for item in series_items(db, series.id):
        if item.status not in ("pending", "scheduled") or item.scheduled_at <= now:
            continue
        try:
            if item.status == "scheduled":
                if item.facebook_post_id:
                    from app.services.facebook import actions

                    post = db.get(FacebookPost, item.facebook_post_id)
                    if post is not None and post.status == "scheduled":
                        actions.delete_post(db, makers.facebook_client, makers.cipher, post)
                elif item.instagram_publication_id:
                    from app.services.instagram import publishing as pub

                    pub.cancel(db, item.instagram_publication_id)
        except ApiError as exc:
            logger.info("series item not cancelled id=%s code=%s", item.id, exc.code)
            counts["kept"] += 1
            continue
        item.status = "cancelled"
        counts["cancelled"] += 1
    series.status, series.cancelled_at = "cancelled", now
    db.flush()
    _audit(db, series, "Repeating Post Cancelled",
           f"The {series.platform.title()} repeating post was cancelled: {counts['cancelled']} future posts removed"
           + (f", {counts['kept']} could not be cancelled." if counts["kept"] else "."), member_id)
    return counts


# ------------------------------------------------------------------------------------------------ the job
def _creator_ok(db: Session, series: PostSeries) -> str | None:
    member = db.get(TeamMember, series.created_by_member_id) if series.created_by_member_id else None
    if member is None or member.status != MemberStatus.active:
        return "The person who set up this repeat is no longer an active team member."
    if not has_permission(str(getattr(member.access, "value", member.access)), PERMISSION[series.platform]):  # type: ignore[arg-type]
        return "The person who set up this repeat is no longer allowed to publish."
    return None


def materialize_due(session_factory, settings, *, makers_factory, limit: int = 40) -> dict[str, int]:
    """Make the posts whose date has come inside the window; mark missed dates ``failed``. One commit per date."""
    from app.core.tenancy import bind_workspace

    counts = {"scheduled": 0, "failed": 0, "waiting": 0}
    now = utcnow()
    horizon = now + max(FB_WINDOW, IG_WINDOW)
    with session_factory() as db:
        ids = list(db.scalars(select(PostSeriesItem.id).join(PostSeries, PostSeries.id == PostSeriesItem.series_id)
                              .where(PostSeriesItem.status == "pending", PostSeriesItem.scheduled_at <= horizon)
                              .order_by(PostSeriesItem.scheduled_at).limit(limit)))
    makers_by_platform: dict[str, Makers] = {}
    for item_id in ids:
        with session_factory() as db:
            item = db.scalar(select(PostSeriesItem).where(PostSeriesItem.id == item_id, PostSeriesItem.status == "pending")
                             .with_for_update(skip_locked=True))
            if item is None:
                continue
            bind_workspace(db, item.workspace_id)
            series = db.get(PostSeries, item.series_id)
            window, min_ahead = (FB_WINDOW, FB_MIN_AHEAD) if series.platform == "facebook" else (IG_WINDOW, IG_MIN_AHEAD)
            if series.status != "active":
                item.status = "cancelled"
            elif item.scheduled_at < utcnow() + min_ahead:
                item.status, item.error_code = "failed", "missed"
                item.error_message = item.error_message or "This date passed before NADIA could schedule it on Meta."
            elif item.scheduled_at > utcnow() + window - timedelta(minutes=5):
                db.rollback()
                continue  # not inside the window yet
            elif integration_read_only() or not provider_writes_allowed(db, item.workspace_id):
                db.rollback()
                counts["waiting"] += 1
                continue
            elif (reason := _creator_ok(db, series)) is not None:
                item.status, item.error_code, item.error_message = "failed", "creator_lost_access", reason
            else:
                makers = makers_by_platform.get(series.platform)
                if makers is None:
                    makers = makers_factory(series.platform)
                    if makers is None:  # that platform is not configured
                        db.rollback()
                        counts["waiting"] += 1
                        continue
                    makers_by_platform[series.platform] = makers
                try:
                    _make(db, makers, series, item, raise_errors=False)
                except Exception as exc:  # noqa: BLE001 — one bad date never stops the others; class name only
                    db.rollback()
                    logger.error("series item crashed id=%s error=%s", item_id, exc.__class__.__name__)
                    continue
            _finish_series(db, series)
            db.commit()
            counts["scheduled" if item.status == "scheduled" else "failed" if item.status == "failed" else "waiting"] += 1
    for makers in makers_by_platform.values():
        for client in (makers.facebook_client, makers.instagram_client):
            close = getattr(client, "close", None)
            if close:
                close()
    return counts


def _finish_series(db: Session, series: PostSeries) -> None:
    if series.status != "active":
        return
    db.flush()
    left = db.scalar(select(PostSeriesItem.id).where(PostSeriesItem.series_id == series.id, PostSeriesItem.status == "pending").limit(1))
    if left is None:
        series.status = "finished"
