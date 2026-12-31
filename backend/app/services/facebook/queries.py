"""Read side of the Facebook Page integration (tenant-filtered by the request session)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from app.core.config import Settings
from app.models import FacebookComment, FacebookPage, FacebookPost
from app.schemas import facebook as s
from app.services.auth import AuthContext

from . import connections as conn


def page_out(settings: Settings, page: FacebookPage) -> s.FacebookPageOut:
    from app.services.credentials.health import health_for

    from .jobs import page_sync_status

    db = object_session(page)
    extra = {}
    if db is not None and page.status != "disconnected":
        extra = {"credential_health": health_for(db, "facebook_page", {page.id: page.credential_generation or 0})[page.id], "sync": page_sync_status(db, page.id)}
    return s.FacebookPageOut(**extra,
        id=page.id, page_id=page.page_id, name=page.name, picture_url=page.picture_url, category=page.category,
        followers_count=page.followers_count, fan_count=page.fan_count, status=page.status, granted_scopes=list(page.granted_scopes or []),
        missing_scopes=conn.missing_scopes(settings, page.granted_scopes) if page.status != "disconnected" else [],
        connected_at=page.connected_at, last_synced_at=page.last_synced_at, last_error_code=page.last_error_code, last_error=page.last_error)


from . import business


def connected_business_page(db: Session, page_id: str) -> FacebookPage:
    page = db.scalar(select(FacebookPage).where(FacebookPage.page_id == page_id, FacebookPage.status.in_(conn.ACTIVE_STATUSES)))
    if page is None:
        raise business.BusinessAccessError("The selected Page needs to be reconnected.")
    return page


def business_out(row) -> s.FacebookBusinessOut:
    db = object_session(row)
    page = db.scalar(select(FacebookPage).where(FacebookPage.page_id == row.page_id)) if db is not None and row.page_id else None
    return s.FacebookBusinessOut(
        business_id=row.business_id, status=business.status(row), token_type=row.token_type,
        expires_at=row.expires_at, data_access_expires_at=row.data_access_expires_at,
        scopes=row.scopes, missing_scopes=sorted(business.FEATURE_SCOPES - set(row.scopes)),
        pages=row.pages, ad_accounts=row.ad_accounts, forms=row.forms, page_id=row.page_id, ad_account_id=row.ad_account_id,
        ads_available=bool(row.page_id and row.ad_account_id and business.ADS_SCOPE in row.scopes),
        selected_ad_accounts=selected_ad_accounts_out(db, row),
        selected_pages=selected_pages_out(db, row),
        instagram_identities=row.instagram_actors or [], instagram_actor_id=row.instagram_actor_id,
        pixels=row.pixels or [], pixel_id=row.pixel_id, pixel_verified_at=row.pixel_verified_at,
        page_webhook_status=page.webhook_status if page is not None else None,
        credential_health=_business_health(db, row),
        forms_status=_forms_status(db, row),
    )


def selected_ad_accounts_out(db, row) -> list[s.SelectedAdAccountOut]:
    if db is None:
        return []
    names = {str(a["id"]): str(a.get("name") or a["id"]) for a in row.ad_accounts or []}
    return [s.SelectedAdAccountOut(id=a.asset_id, name=names.get(a.asset_id, a.asset_id), environment=a.environment,
                                   is_default=a.asset_id == row.ad_account_id) for a in business.selected_ad_accounts(db, row)]


def selected_pages_out(db, row) -> list[s.SelectedAdAccountOut]:
    if db is None:
        return []
    names = {str(p["id"]): str(p.get("name") or p["id"]) for p in row.pages or []}
    return [s.SelectedAdAccountOut(id=a.asset_id, name=names.get(a.asset_id, a.asset_id), environment="unlabelled",
                                   is_default=a.asset_id == row.page_id) for a in business.selected_pages(db, row)]


def _forms_status(db, row):
    from app.services.ads import lead_forms

    return s.LeadFormsStatusOut(**lead_forms.status_out(db, row)) if db is not None and row.page_id else None


def _business_health(db, row):
    from app.services.credentials.health import health_for

    return health_for(db, "facebook_business", {row.workspace_id: row.credential_generation or 0})[row.workspace_id] if db is not None else None


def status(db: Session, settings: Settings, ctx: AuthContext) -> s.FacebookStatusOut:
    pages = db.scalars(select(FacebookPage).where(FacebookPage.status != "disconnected").order_by(FacebookPage.connected_at)) \
        if settings.facebook_configured else []
    row = business.connection(db, ctx.workspace_id)
    return s.FacebookStatusOut(
        business=business_out(row) if row else None, auth_token_type=settings.facebook_auth_token_type,
        configured=settings.facebook_configured, missing_config=settings.facebook_missing_config, api_version=settings.facebook_graph_api_version,
        requested_scopes=list(settings.facebook_oauth_scopes), can_manage=ctx.can("accounts:manage"), can_publish=ctx.can("facebook:publish"),
        pages=[page_out(settings, p) for p in pages])


def summary(db: Session, page: FacebookPage, *, days: int, now: datetime | None = None) -> s.SummaryOut:
    """The Page's KPIs over one explicit period (M-9): ``days`` complete days in the workspace timezone ending yesterday,
    with the live dashboard's rules: sums with missing days are ``partial``, nothing missing becomes 0 (M-5), daily
    unique reach is never added (M-2) and so no period engagement rate is derived from it (M-3), and media views are
    views (M-1). The daily series has one point per period day, dated by the day it covers (M-13)."""
    from app.services import dashboard_live as live

    now = now or live._now()
    p = live.period(db, days, now)
    rows = live._fb_days(db, page.id, p)
    with_followers = sorted((d for d, r in rows.items() if r.followers is not None), reverse=True)
    if with_followers:
        latest = rows[with_followers[0]]
        followers = live._reported(float(latest.followers), latest.captured_at, "facebook", now)
    elif page.followers_count is not None:
        followers = live._reported(float(page.followers_count), page.last_synced_at, "facebook", now)
    else:
        followers = live._unavailable("not_synced")
    new_f, unf = live._fb_sum(rows, "new_followers", p, page, now), live._fb_sum(rows, "unfollows", p, page, now)
    if new_f.status == "reported" and unf.status == "reported":
        net = live._reported(new_f.value - unf.value, max(filter(None, (new_f.captured_at, unf.captured_at)), default=None), "facebook", now)
    else:
        net = live._unavailable("not_synced")  # a delta needs every day of both counts
    metrics = s.FacebookSummaryMetricsOut(
        followers=followers, new_followers=new_f, unfollows=unf, net_followers=net, reach=live._unavailable("not_additive"),
        views=live._fb_sum(rows, "impressions", p, page, now), engagements=live._fb_sum(rows, "engagements", p, page, now),
        engagement_rate=live._unavailable("not_additive"), page_views=live._fb_sum(rows, "page_views", p, page, now))

    def flat(m) -> int | None:
        return int(m.value) if m.value is not None else None

    return s.SummaryOut(
        page_id=page.id, days=days, period=p.out(), metrics=metrics, followers=flat(followers), followers_delta=flat(net), reach=None,
        impressions=None, engagements=flat(metrics.engagements), engagement_rate=None, page_views=flat(metrics.page_views),
        last_synced_at=page.last_synced_at,
        daily=[s.DailyPointOut(date=d, followers=rows[d].followers if d in rows else None, reach=rows[d].reach if d in rows else None,
                               engagements=rows[d].engagements if d in rows else None) for d in p.dates()])


def post_out(post: FacebookPost) -> s.FacebookPostOut:
    return s.FacebookPostOut(
        id=post.id, page_id=post.page_id, fb_post_id=post.fb_post_id, message=post.message, link=post.link_url, permalink=post.permalink,
        created_time=post.created_time, type=post.type, media_url=post.media_url, likes=post.likes, comments=post.comments, shares=post.shares,
        reach=post.reach, impressions=post.impressions, engaged_users=post.engaged_users, status=post.status,
        scheduled_publish_time=post.scheduled_publish_time, last_synced_at=post.last_synced_at,
        created_in_nadia=post.created_by_member_id is not None, media_kind=post.media_kind)


def posts(db: Session, page: FacebookPage, *, status_filter: str | None, page_no: int, page_size: int) -> s.PostsPageOut:
    where = [FacebookPost.page_id == page.id]
    where.append(FacebookPost.status == status_filter if status_filter else FacebookPost.status != "deleted")
    total = db.scalar(select(func.count()).select_from(FacebookPost).where(*where)) or 0
    order = func.coalesce(FacebookPost.scheduled_publish_time, FacebookPost.created_time)
    rows = db.scalars(select(FacebookPost).where(*where).order_by(order.desc().nulls_last(), FacebookPost.id)
                      .offset((page_no - 1) * page_size).limit(page_size))
    return s.PostsPageOut(items=[post_out(p) for p in rows], total=total, page=page_no, page_size=page_size)


def comment_out(comment: FacebookComment, post: FacebookPost | None) -> s.FacebookCommentOut:
    return s.FacebookCommentOut(
        id=comment.id, page_id=comment.page_id, post_id=comment.post_id, fb_comment_id=comment.fb_comment_id, parent_id=comment.parent_id,
        author_name=comment.author_name, from_page=comment.from_page, message=comment.message, created_time=comment.created_time,
        like_count=comment.like_count, is_hidden=comment.is_hidden, replied_by_page=comment.replied_by_page, our_reply_id=comment.our_reply_id,
        post_message=(post.message[:280] if post and post.message else None), post_permalink=post.permalink if post else None)


def comments(db: Session, page: FacebookPage, *, status_filter: str, page_no: int, page_size: int,
             post_id: str | None = None) -> s.CommentsPageOut:
    where = [FacebookComment.page_id == page.id]
    if post_id:
        where.append(FacebookComment.post_id == post_id)
    if status_filter == "unreplied":
        where += [FacebookComment.parent_id.is_(None), FacebookComment.from_page.is_(False), FacebookComment.replied_by_page.is_(False)]
    total = db.scalar(select(func.count()).select_from(FacebookComment).where(*where)) or 0
    rows = list(db.scalars(select(FacebookComment).where(*where).order_by(FacebookComment.created_time.desc().nulls_last(), FacebookComment.id)
                           .offset((page_no - 1) * page_size).limit(page_size)))
    post_ids = {c.post_id for c in rows}
    posts_by_id = {p.id: p for p in db.scalars(select(FacebookPost).where(FacebookPost.id.in_(post_ids)))} if post_ids else {}
    return s.CommentsPageOut(items=[comment_out(c, posts_by_id.get(c.post_id)) for c in rows], total=total, page=page_no, page_size=page_size)
