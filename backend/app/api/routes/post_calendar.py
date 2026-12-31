"""Content calendar and repeating posts (Facebook Page + Instagram together).

Authenticated (mounted with ``require_auth``; tenant-scoped):
    GET   /publishing/calendar?from=&to=&platform=          read · posts in the range (scheduled, published, failed)
    POST  /publishing/series                                facebook:publish / instagram:publish · a repeating post
    GET   /publishing/series/{id}                           read
    POST  /publishing/series/{id}/cancel                    the platform's publish permission · cancel every date to come
    PATCH /publishing/calendar/items/{ref}                  the platform's publish permission · { message?, scheduledAt? }
    POST  /publishing/calendar/items/{ref}/cancel           the platform's publish permission · cancel one scheduled post

``ref`` is ``fbpo_…`` (Facebook post), ``igp_…`` (NADIA Instagram post) or ``psi_…`` (a repeat date not on Meta yet).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request

from app.api.deps import DB, Ctx, commit
from app.api.routes import facebook as fb_routes
from app.api.routes.integrations import make_cipher as ig_cipher
from app.api.routes.integrations import make_client as ig_client
from app.core.errors import ConflictError, UnprocessableError
from app.models import FacebookPost, InstagramPublication, PostFirstComment, PostSeries, PostSeriesItem
from app.schemas import post_calendar as s
from app.services.auth import ForbiddenError
from app.services.common import utcnow
from app.services.post_calendar import calendar as cal
from app.services.post_calendar import series as series_service

router = APIRouter(prefix="/publishing", tags=["content calendar"])

SeriesId = Annotated[str, Path(min_length=6, max_length=64, pattern=r"^pser_[a-f0-9]+$")]
ItemRef = Annotated[str, Path(min_length=6, max_length=64, pattern=r"^(fbpo|igp|psi)_[a-f0-9]+$")]
PERMISSION = {"facebook": "facebook:publish", "instagram": "instagram:publish"}


def _need(ctx, platform: str) -> None:
    if not ctx.can(PERMISSION[platform]):
        raise ForbiddenError(f"You are not allowed to publish on {platform.title()}.")


class _Makers:
    """Provider clients for one request, opened only for the platform used (closed afterwards)."""

    def __init__(self, request: Request, platform: str) -> None:
        settings = request.app.state.settings
        self.makers = series_service.Makers(settings=settings)
        if platform == "facebook":
            self.makers.facebook_client = fb_routes.make_client(request)
            self.makers.cipher = fb_routes.make_cipher(request)
        else:
            self.makers.instagram_client = ig_client(request)
            self.makers.cipher = ig_cipher(request)

    def __enter__(self) -> series_service.Makers:
        return self.makers

    def __exit__(self, *_exc) -> None:
        for client in (self.makers.facebook_client, self.makers.instagram_client):
            close = getattr(client, "close", None)
            if close:
                close()


@router.get("/calendar", response_model=s.CalendarOut, summary="Facebook and Instagram posts in a date range")
def calendar(db: DB, ctx: Ctx, start: Annotated[datetime, Query(alias="from")], end: Annotated[datetime, Query(alias="to")],
             platform: Literal["facebook", "instagram"] | None = None):
    from app.services.ads.write_policy import external_control

    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
    can_fb, can_ig = ctx.can("facebook:publish"), ctx.can("instagram:publish")
    data = cal.entries(db, start=start, end=end, platform=platform, can_fb=can_fb, can_ig=can_ig,
                       external_full=external_control(db, ctx.workspace_id) == "full")
    return s.CalendarOut(**data, can_publish_facebook=can_fb, can_publish_instagram=can_ig)


def _series_out(db, series: PostSeries, *, warning: str | None = None) -> s.SeriesOut:
    items = series_service.series_items(db, series.id)
    return s.SeriesOut(
        id=series.id, platform=series.platform, target_id=series.target_id, kind=series.kind, status=series.status, rule=series.rule or {},
        first_comment=series.first_comment or {}, created_at=series.created_at, first_comment_warning=warning,
        items=[s.SeriesItemOut(id=i.id, occurrence=i.occurrence, scheduled_at=i.scheduled_at, status=i.status,
                               post_ref=i.facebook_post_id or i.instagram_publication_id, error_code=i.error_code,
                               error_message=i.error_message) for i in items])


@router.post("/series", response_model=s.SeriesOut, status_code=201, summary="Schedule a repeating Facebook or Instagram post")
def create_series(request: Request, db: DB, ctx: Ctx, body: s.SeriesCreateIn):
    _need(ctx, body.platform)
    settings = request.app.state.settings
    if body.platform == "facebook":
        if body.facebook is None or not body.page_id:
            raise UnprocessableError("Choose the Facebook Page and write the post.")
        post = body.facebook
        if post.scheduled_at is None:
            raise UnprocessableError("Pick the date and time of the first post.", details={"field": "scheduledAt"})
        content = {"message": post.message, "link": post.link, "imageAssetId": post.image_asset_id,
                   "photoAssetIds": list(post.photo_asset_ids or []), "videoAssetId": post.video_asset_id}
        target, first = body.page_id, post.scheduled_at
    else:
        from app.services.instagram import connections as ig_conn

        ig_conn.ensure_enabled(settings)
        if body.instagram is None:
            raise UnprocessableError("Choose the Instagram account and make the post.")
        if getattr(request.app.state, "job_dispatcher", None) is None:
            from app.services.instagram.publishing import PublishingUnavailableError

            raise PublishingUnavailableError("Background jobs are not configured (REDIS_URL), so posts cannot be published.")
        pub = body.instagram
        if pub.scheduled_at is None:
            raise UnprocessableError("Pick the date and time of the first post.", details={"field": "scheduledAt"})
        content = {"kind": pub.kind, "caption": pub.caption, "items": [{"type": i.type, "url": i.url, "assetId": i.asset_id} for i in pub.items],
                   "shareToFeed": pub.share_to_feed, "altText": pub.alt_text, "coverUrl": pub.cover_url}
        target, first = pub.account_id, pub.scheduled_at
    first_comment = body.first_comment.model_dump() if body.first_comment else None
    with _Makers(request, body.platform) as makers:
        series = series_service.create_series(db, makers, platform=body.platform, member_id=ctx.member_id, target_id=target, content=content,
                                              first=first, rule_raw=body.repeat.model_dump(), first_comment=first_comment)
    warning = None
    first_item = series_service.series_items(db, series.id)[0]
    ref = first_item.facebook_post_id or first_item.instagram_publication_id
    if ref:
        row = db.query(PostFirstComment).filter((PostFirstComment.facebook_post_id == ref) | (PostFirstComment.instagram_publication_id == ref)).first()
        warning = row.error_message if row is not None and row.status == "skipped" else None
    return commit(db, _series_out(db, series, warning=warning))


@router.get("/series/{series_id}", response_model=s.SeriesOut)
def get_series(db: DB, series_id: SeriesId):
    return _series_out(db, series_service.get_series(db, series_id))


@router.post("/series/{series_id}/cancel", response_model=s.SeriesCancelOut, summary="Cancel every date of a repeating post still to come")
def cancel_series(request: Request, db: DB, ctx: Ctx, series_id: SeriesId):
    series = series_service.get_series(db, series_id)
    _need(ctx, series.platform)
    with _Makers(request, series.platform) as makers:
        counts = series_service.cancel_series(db, makers, series, member_id=ctx.member_id)
    return commit(db, s.SeriesCancelOut(id=series.id, status=series.status, **counts))


def _platform_of(row) -> str:
    if isinstance(row, FacebookPost):
        return "facebook"
    if isinstance(row, InstagramPublication):
        return "instagram"
    return db_series_platform(row)


def db_series_platform(item: PostSeriesItem) -> str:
    from sqlalchemy.orm import object_session

    series = object_session(item).get(PostSeries, item.series_id)
    return series.platform if series else "facebook"


@router.patch("/calendar/items/{ref}", response_model=s.CalendarItemActionOut, summary="Move or re-word a scheduled post")
def update_item(request: Request, db: DB, ctx: Ctx, ref: ItemRef, body: s.CalendarItemUpdateIn):
    row = cal.find_ref(db, ref)
    platform = _platform_of(row)
    _need(ctx, platform)
    if body.message is None and body.scheduled_at is None:
        raise UnprocessableError("Nothing to change.")
    if body.scheduled_at is not None and body.scheduled_at.tzinfo is None:
        raise UnprocessableError("The scheduled time needs a time zone.")
    if isinstance(row, PostSeriesItem):
        item = cal.update_series_item(db, row, message=body.message, scheduled_at=body.scheduled_at)
        return commit(db, s.CalendarItemActionOut(ref=item.id, status=item.status, scheduled_at=item.scheduled_at, message=item.message))
    if isinstance(row, InstagramPublication):
        pub = cal.update_instagram(db, request.app.state.settings, row, message=body.message, scheduled_at=body.scheduled_at)
        _sync_series_time(db, instagram_publication_id=pub.id, scheduled_at=body.scheduled_at)
        return commit(db, s.CalendarItemActionOut(ref=pub.id, status=pub.status, scheduled_at=pub.scheduled_at, message=pub.caption))
    from app.services.facebook import actions

    post: FacebookPost = row
    if body.message is not None:
        series_service.ensure_compliant(db, body.message)
    with fb_routes._Provider(request) as p:
        if post.status == "published":
            if body.scheduled_at is not None:
                raise ConflictError("A published post cannot be moved.", details={"reason": "published"})
            actions.edit_post(db, p.client, p.cipher, post, body.message or "")
        else:
            actions.reschedule_post(db, p.client, p.cipher, post, scheduled_at=body.scheduled_at or post.scheduled_publish_time or utcnow(),
                                    message=body.message)
    if body.scheduled_at is not None:
        _sync_series_time(db, facebook_post_id=post.id, scheduled_at=body.scheduled_at)
        comment = db.query(PostFirstComment).filter(PostFirstComment.facebook_post_id == post.id, PostFirstComment.status == "pending").first()
        if comment is not None:
            comment.due_at = body.scheduled_at
    return commit(db, s.CalendarItemActionOut(ref=post.id, status=post.status, scheduled_at=post.scheduled_publish_time, message=post.message))


def _sync_series_time(db, *, facebook_post_id: str | None = None, instagram_publication_id: str | None = None,
                      scheduled_at: datetime | None) -> None:
    if scheduled_at is None:
        return
    item = cal.item_for(db, facebook_post_id=facebook_post_id, instagram_publication_id=instagram_publication_id)
    if item is not None:
        clash = db.query(PostSeriesItem.id).filter(PostSeriesItem.series_id == item.series_id, PostSeriesItem.scheduled_at == scheduled_at,
                                                    PostSeriesItem.id != item.id).first()
        if not clash:
            item.scheduled_at = scheduled_at


@router.post("/calendar/items/{ref}/cancel", response_model=s.CalendarItemActionOut, summary="Cancel one scheduled post")
def cancel_item(request: Request, db: DB, ctx: Ctx, ref: ItemRef):
    row = cal.find_ref(db, ref)
    platform = _platform_of(row)
    _need(ctx, platform)
    if isinstance(row, PostSeriesItem):
        if row.status != "pending" or row.facebook_post_id or row.instagram_publication_id:
            raise ConflictError("This date can no longer be cancelled here.")
        row.status = "cancelled"
        return commit(db, s.CalendarItemActionOut(ref=row.id, status=row.status, scheduled_at=row.scheduled_at))
    if isinstance(row, InstagramPublication):
        from app.services.instagram import publishing as ig

        pub = ig.cancel(db, row.id)
        item = cal.item_for(db, instagram_publication_id=pub.id)
        if item is not None:
            item.status = "cancelled"
        return commit(db, s.CalendarItemActionOut(ref=pub.id, status=pub.status, scheduled_at=pub.scheduled_at))
    from app.services.facebook import actions

    post: FacebookPost = row
    if post.status != "scheduled":
        raise ConflictError("Only a scheduled post can be cancelled. Delete a published post from the Facebook page.")
    with fb_routes._Provider(request) as p:
        actions.delete_post(db, p.client, p.cipher, post)
    item = cal.item_for(db, facebook_post_id=post.id)
    if item is not None:
        item.status = "cancelled"
    return commit(db, s.CalendarItemActionOut(ref=post.id, status="cancelled", scheduled_at=post.scheduled_publish_time))
