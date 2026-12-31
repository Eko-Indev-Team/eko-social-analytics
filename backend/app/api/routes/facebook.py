"""Facebook Page routes (Part B of docs/UNIFIED_PLATFORM_PLAN.md).

Authenticated (mounted with ``require_auth``; tenant-scoped):
    GET    /facebook/status                         read             · { configured, pages: FacebookPage[], … }
    GET    /facebook/connect-url                    accounts:manage  · Facebook Login for Business dialog URL (single-use state)
    DELETE /facebook/pages/{id}                     accounts:manage  · disconnect: deletes the token and fetched data
    GET    /facebook/pages/{id}/summary?days=30     read
    GET    /facebook/pages/{id}/posts?status=&page=&pageSize=      read
    POST   /facebook/pages/{id}/posts               facebook:publish · { message, link?, imageAssetId?, photoAssetIds?, videoAssetId?,
                                                                       thumbnailAssetId?, title?, scheduledAt?, firstComment? } → 201
    POST   /facebook/pages/{id}/sync                facebook:publish · queue a background Page sync → 202
    DELETE /facebook/posts/{postId}                 facebook:publish
    POST   /facebook/posts/{postId}/sync            facebook:publish · refresh one post (fields, insights, comments) now
    GET    /facebook/pages/{id}/comments?status=unreplied|all&page=&pageSize=&postId=   read
    POST   /facebook/comments/{id}/reply            facebook:publish · { message }
    POST   /facebook/comments/{id}/hide             facebook:publish · { hidden }
    DELETE /facebook/comments/{id}                  facebook:publish
    PUT    /facebook/assets                         facebook:publish · raw JPEG body (≤ 8 MB) → { id, previewUrl, … }
    PUT    /facebook/videos                         facebook:publish · raw MP4/MOV body (≤ FACEBOOK_VIDEO_MAX_MB) → { id, byteSize }

    PUT    /facebook/business/assets                accounts:manage  · { pageId, adAccountId? } (no ad account = Page only)
    GET    /facebook/business/instagram-identities  accounts:manage  · Instagram account linked to the selected Page (live)
    PUT    /facebook/business/instagram-identity    accounts:manage  · { instagramActorId | null } identity for Kiosk ads
    POST   /facebook/business/subscribe             accounts:manage  · subscribe the selected Page (feed, leadgen)
    DELETE /facebook/business/subscribe             accounts:manage  · remove the Page subscription

Public (Facebook's redirect, validated by the single-use state + the initiating session cookie):
    GET    /integrations/facebook/callback
Public (Meta, signed with the Facebook app secret):
    POST   /integrations/facebook/deauthorize
    POST   /integrations/facebook/data-deletion
    GET    /integrations/facebook/data-deletion/{code}
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Path, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import object_session
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse

from app.api.routes import revocations as grants
from app.api.deps import DB, Ctx, commit, require
from app.api.routes.integrations import SignedRequest
from app.api.routes.publishing import PayloadTooLargeError
from app.core.errors import ApiError, NotFoundError
from app.models import InstagramDataDeletionRequest
from app.schemas import facebook as s
from app.services.auth import ensure_rate_limit_ok
from app.services.common import utcnow
from app.services.demo_policy import ensure_provider_writes_allowed, provider_writes, provider_writes_allowed
from app.services.facebook import actions, business, signed
from app.services.facebook import connections as conn
from app.services.facebook import queries as q
from app.services.facebook.provider import FacebookClient, FacebookError
from app.services.instagram import publishing as ig_publishing
from app.services.instagram.crypto import TokenCipher, TokenDecryptError
from app.schemas.instagram import DataDeletionOut

router = APIRouter(prefix="/facebook", tags=["facebook page"])
public = APIRouter(prefix="/integrations/facebook", tags=["facebook page"])

PageId = Annotated[str, Path(min_length=6, max_length=64, pattern=r"^fbpg_[a-f0-9]+$")]
PostId = Annotated[str, Path(min_length=6, max_length=64, pattern=r"^fbpo_[a-f0-9]+$")]
CommentId = Annotated[str, Path(min_length=6, max_length=64, pattern=r"^fbcm_[a-f0-9]+$")]


def make_client(request: Request) -> FacebookClient:
    """Provider client; tests inject an ``httpx.MockTransport`` via ``app.state.facebook_transport``."""
    settings = request.app.state.settings
    conn.ensure_configured(settings)
    return FacebookClient(settings, transport=getattr(request.app.state, "facebook_transport", None),
                          sleep=getattr(request.app.state, "facebook_sleep", None) or __import__("time").sleep)


def make_cipher(request: Request) -> TokenCipher:
    return TokenCipher.from_settings(request.app.state.settings)


class _Provider:
    """Client + cipher for one request (client closed afterwards)."""

    def __init__(self, request: Request) -> None:
        self.client = make_client(request)
        self.cipher = make_cipher(request)

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.client.close()


# ---------------------------------------------------------------------------- status / connect
@router.get("/status", response_model=s.FacebookStatusOut, summary="Is the Facebook Page integration configured, and which Pages are connected?")
def facebook_status(request: Request, db: DB, ctx: Ctx):
    return q.status(db, request.app.state.settings, ctx)


@router.get("/connect-url", response_model=s.ConnectUrlOut, summary="Start Facebook Login for Business (returns the dialog URL)")
def connect_url(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    settings = request.app.state.settings
    conn.ensure_configured(settings)
    ensure_rate_limit_ok(request.app.state.rate_limiter, settings, request.client.host if request.client else None)
    client = make_client(request)
    try:
        url = conn.begin_connect(db, settings, client, ctx)
    finally:
        client.close()
    return commit(db, s.ConnectUrlOut(url=url, authorization_url=url, expires_in_seconds=conn.STATE_TTL_SECONDS))


DISCONNECT_LOCK_WAIT = "10s"


class ConnectionBusyError(ApiError):
    status_code = 409
    code = "connection_busy"


@contextmanager
def bounded_lock_wait(db):
    """Row locks taken inside wait at most DISCONNECT_LOCK_WAIT (a sync in progress holds the Page row for its duration).
    On timeout the transaction is rolled back and nothing has changed; Meta is never asked to undo anything."""
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    db.execute(text(f"SET LOCAL lock_timeout = '{DISCONNECT_LOCK_WAIT}'"))
    try:
        yield
    except OperationalError as exc:
        if getattr(getattr(exc, "orig", None), "sqlstate", None) != "55P03":  # lock_not_available
            raise
        db.rollback()
        raise ConnectionBusyError("A sync of this Facebook connection is running right now. Nothing was changed: try again in a "
                                  "minute.") from None
    db.execute(text("SET LOCAL lock_timeout = DEFAULT"))


def _unsubscribe_quietly(request: Request, page) -> None:
    """Best effort before a token is deleted: stop Meta's delivery. Disconnecting never depends on Meta answering."""
    if page.webhook_status not in ("subscribed", "resubscribe_required") or not request.app.state.settings.facebook_configured:
        return
    if conn.shared_with_another_workspace(object_session(page), page):
        return  # Meta's subscription is per Page: another workspace still relies on it
    session = object_session(page)
    if not provider_writes_allowed(session, page.workspace_id):
        return  # DEMO-2: a demonstration workspace never changes Meta, not even to unsubscribe (documented)
    try:
        with _Provider(request) as provider, provider_writes(session, page.workspace_id, "facebook.unsubscribe_page"):
            provider.client.unsubscribe_page(conn.page_token(provider.cipher, page), page.page_id)
    except (FacebookError, TokenDecryptError):
        return


@router.delete("/pages/{page_id}", response_model=s.FacebookPageOut, summary="Disconnect a Page (deletes its token, posts, comments and insights)")
def disconnect_page(request: Request, db: DB, ctx: Ctx, page_id: PageId, revoke: bool = False, generation: int | None = None, acknowledge_ads: bool = False, _perm=require("accounts:manage")):
    """Waits at most DISCONNECT_LOCK_WAIT for a running sync of the Page (which holds its row), else 409 ``connection_busy``
    with nothing changed. Locks the business row before the Page, like every other credential path (no lock inversion)."""
    with bounded_lock_wait(db):
        grant = grants.service.lock_for_disconnect(db, request.app.state.settings, "facebook_page", page_id)
        business.connection(db, ctx.workspace_id, lock=True)
        page = conn.get_page(db, page_id, lock=True)
        if revoke and generation != page.credential_generation:
            raise grants.service.RevocationNotAllowed("Preview this connection again.", details={"reason": "credential_changed"})
        journal = grants.prepare(request, db, ctx, "facebook_page", page, grant, revoke, acknowledge_ads)
    _unsubscribe_quietly(request, page)
    page = conn.disconnect(db, ctx, page_id)
    journal.credential_generation = page.credential_generation
    out = q.page_out(request.app.state.settings, page)
    out.revocation = grants.finish(request, db, journal)
    return out


@router.put("/business/assets", response_model=s.FacebookBusinessOut)
def select_business_assets(request: Request, db: DB, ctx: Ctx, body: s.FacebookBusinessAssetsIn,
                           _perm=require("accounts:manage")):
    settings = request.app.state.settings
    try:
        with _Provider(request) as provider:
            business.select_assets(db, settings, provider.client, ctx, body.page_id, body.ad_account_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


AdAccountId = Annotated[str, Path(pattern=r"^[0-9]{1,32}$")]
MetaPageId = Annotated[str, Path(min_length=1, max_length=32, pattern=r"^[0-9]{1,32}$")]


@router.put("/business/pages/{page_id}", response_model=s.FacebookBusinessOut,
            summary="Add one more authorized Facebook Page to this workspace")
def add_business_page(request: Request, db: DB, ctx: Ctx, page_id: MetaPageId, _perm=require("accounts:manage")):
    """Add a Page already granted to this business connection. D-3 refuses an asset selected by another workspace."""
    try:
        with _Provider(request) as provider:
            business.add_page(db, request.app.state.settings, provider.client, provider.cipher, ctx, page_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


@router.put("/business/ad-accounts/{ad_account_id}", response_model=s.FacebookBusinessOut,
            summary="Select one more ad account for the workspace, or relabel one (production / sandbox)")
def select_business_ad_account(request: Request, db: DB, ctx: Ctx, ad_account_id: AdAccountId, body: s.SelectedAdAccountIn,
                               _perm=require("accounts:manage")):
    """P1-24. GET only at Meta (the account must still be listed); D-3: refused (409) when another workspace selected it."""
    try:
        with _Provider(request) as provider:
            business.add_ad_account(db, request.app.state.settings, provider.client, ctx, ad_account_id, body.environment)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


@router.delete("/business/ad-accounts/{ad_account_id}", response_model=s.FacebookBusinessOut,
               summary="Stop using an additional ad account (the default cannot be removed here)")
def remove_business_ad_account(db: DB, ctx: Ctx, ad_account_id: AdAccountId, _perm=require("accounts:manage")):
    business.remove_ad_account(db, ctx, ad_account_id)
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


@router.post("/business/validate", response_model=s.FacebookBusinessOut)
def validate_business(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    try:
        with _Provider(request) as provider:
            business.revalidate(db, request.app.state.settings, provider.client, ctx.workspace_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


@router.post("/business/forms/refresh", response_model=s.FacebookBusinessOut,
             summary="Read the selected Page's lead forms again (Admin; GET at Meta only, at most once a minute)")
def refresh_business_forms(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    """ADS-OAUTH-3. Allowed in read-only mode: it only reads from Meta. A demonstration workspace never calls Meta."""
    from app.services.ads import lead_forms
    from app.services.demo_policy import ensure_live

    ensure_live(db, ctx.workspace_id)
    row = business.connection(db, ctx.workspace_id)
    if row is None or not row.page_id:
        raise business.BusinessAccessError("Select a Facebook Page first.")
    transport = getattr(request.app.state, "lead_forms_meta_transport", None)  # tests only; None in a deployment
    factory = (lambda page_settings: lead_forms.MetaAdsClient(page_settings, transport=transport, sleep=lambda _s: None)) if transport else None
    lead_forms.refresh(db, request.app.state.settings, ctx.workspace_id, trigger="manual", min_interval=lead_forms.MANUAL_INTERVAL,
                       client_factory=factory)
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


@router.get("/business/instagram-identities", response_model=list[s.InstagramIdentityOut])
def instagram_identities(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    try:
        with _Provider(request) as provider:
            identities = business.instagram_actor_candidates(db, request.app.state.settings, provider.client, ctx.workspace_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, identities)


@router.put("/business/instagram-identity", response_model=s.FacebookBusinessOut)
def select_instagram_identity(request: Request, db: DB, ctx: Ctx, body: s.InstagramIdentityIn, _perm=require("accounts:manage")):
    try:
        with _Provider(request) as provider:
            business.select_instagram_actor(db, request.app.state.settings, provider.client, ctx.workspace_id, body.instagram_actor_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


@router.get("/business/pixels", response_model=list[s.PixelOut])
def pixels(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    """ADS-OAUTH-2: read (GET only) the Pixels / Datasets the selected ad account can use."""
    try:
        with _Provider(request) as provider:
            found = business.discover_pixels(db, request.app.state.settings, provider.client, ctx.workspace_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, found)


@router.put("/business/pixel", response_model=s.FacebookBusinessOut)
def select_pixel(request: Request, db: DB, ctx: Ctx, body: s.PixelIn, _perm=require("accounts:manage")):
    try:
        with _Provider(request) as provider:
            business.select_pixel(db, request.app.state.settings, provider.client, ctx.workspace_id, body.pixel_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    return commit(db, q.business_out(business.connection(db, ctx.workspace_id)))


def _selected_page(request: Request, db, ctx):
    row = business.connection(db, ctx.workspace_id, lock=True)
    if row is None or not row.page_id:
        raise business.BusinessAccessError("Select a Facebook Page before changing its subscription.")
    business.credential(row, request.app.state.settings, "pages_manage_metadata")
    page = q.connected_business_page(db, row.page_id)
    if "pages_manage_metadata" not in page.granted_scopes:
        raise business.BusinessAccessError("The selected Page lacks pages_manage_metadata.")
    return row, page


@router.post("/business/subscribe")
def subscribe_business_page(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    ensure_provider_writes_allowed(db, ctx.workspace_id, "facebook.subscribe_page")
    row, page = _selected_page(request, db, ctx)
    leads = "leads_retrieval" in page.granted_scopes
    # P1-1: the messages field only when messaging is enabled on this server and the Page granted pages_messaging.
    messages = request.app.state.settings.messaging_enabled and "pages_messaging" in page.granted_scopes
    fields = ["feed", *(["leadgen"] if leads else []), *(["messages"] if messages else [])]
    try:
        with _Provider(request) as provider, provider_writes(db, ctx.workspace_id, "facebook.subscribe_page"):
            provider.client.subscribe_page(conn.page_token(provider.cipher, page), row.page_id, include_leads=leads,
                                           include_messages=messages)
    except FacebookError as exc:
        page.webhook_status, page.webhook_checked_at = "failed", utcnow()
        db.commit()
        raise business.BusinessAccessError(exc.safe_message) from None
    page.webhook_status, page.webhook_fields, page.webhook_checked_at = "subscribed", fields, utcnow()
    return commit(db, {"ok": True, "subscribedFields": fields, "webhookStatus": "subscribed"})


@router.delete("/business/subscribe")
def unsubscribe_business_page(request: Request, db: DB, ctx: Ctx, _perm=require("accounts:manage")):
    ensure_provider_writes_allowed(db, ctx.workspace_id, "facebook.unsubscribe_page")
    row, page = _selected_page(request, db, ctx)
    if conn.shared_with_another_workspace(db, page):
        raise business.BusinessAccessError("Another workspace also receives this Page's webhooks, so NADIA leaves Meta's "
                                           "subscription in place.")
    try:
        with _Provider(request) as provider, provider_writes(db, ctx.workspace_id, "facebook.unsubscribe_page"):
            provider.client.unsubscribe_page(conn.page_token(provider.cipher, page), row.page_id)
    except FacebookError as exc:
        raise business.BusinessAccessError(exc.safe_message) from None
    page.webhook_status, page.webhook_fields, page.webhook_checked_at = "unsubscribed", [], utcnow()
    return commit(db, {"ok": True, "subscribedFields": [], "webhookStatus": "unsubscribed"})


@router.delete("/business")
def disconnect_business(request: Request, db: DB, ctx: Ctx, acknowledge_ads: bool = False, _perm=require("accounts:manage")):
    with bounded_lock_wait(db):  # the business row, then its Page (a running sync of that Page holds the Page row)
        row = business.connection(db, ctx.workspace_id, lock=True)
        if row is None or row.status == "disconnected":
            return {"ok": True}
        journal = grants.prepare(request, db, ctx, "facebook_business", row, None, False, acknowledge_ads)
        business.disconnect_business(db, ctx.workspace_id)
    return {"ok": True, "revocation": grants.finish(request, db, journal)}


# ---------------------------------------------------------------------------- reads
@router.get("/pages/{page_id}/summary", response_model=s.SummaryOut, summary="Followers, reach and engagement over the last N days")
def page_summary(db: DB, page_id: PageId, days: Annotated[int, Query(ge=1, le=90)] = 30):
    return q.summary(db, conn.get_page(db, page_id), days=days)


@router.get("/pages/{page_id}/posts", response_model=s.PostsPageOut, summary="Page posts (newest first; deleted posts only with status=deleted)")
def list_posts(db: DB, page_id: PageId, status_filter: Annotated[Literal["published", "scheduled", "deleted"] | None, Query(alias="status")] = None,
               page: Annotated[int, Query(ge=1, le=10_000)] = 1, page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20):
    return q.posts(db, conn.get_page(db, page_id), status_filter=status_filter, page_no=page, page_size=page_size)


@router.get("/pages/{page_id}/comments", response_model=s.CommentsPageOut, summary="Comments on the Page's posts")
def list_comments(db: DB, page_id: PageId, status_filter: Annotated[Literal["unreplied", "all"], Query(alias="status")] = "all",
                  page: Annotated[int, Query(ge=1, le=10_000)] = 1, page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
                  post_id: Annotated[str | None, Query(alias="postId", max_length=64, pattern=r"^fbpo_[a-f0-9]+$")] = None):
    return q.comments(db, conn.get_page(db, page_id), status_filter=status_filter, page_no=page, page_size=page_size, post_id=post_id)


# ---------------------------------------------------------------------------- posts
@router.post("/pages/{page_id}/posts", response_model=s.FacebookPostOut, status_code=status.HTTP_201_CREATED,
             summary="Publish a post now, or schedule it on Facebook (published=false + scheduled_publish_time)")
def create_post(request: Request, db: DB, ctx: Ctx, page_id: PageId, body: s.CreatePostIn, _perm=require("facebook:publish")):
    from app.services.post_calendar import first_comment as fc
    from app.services.post_calendar.links import clean_comment

    page = conn.usable_page(db, page_id)
    comment = clean_comment(db, body.first_comment.text) if body.first_comment and body.first_comment.enabled else None
    warning = None
    with _Provider(request) as p:
        post = actions.create_post(db, p.client, p.cipher, page=page, member_id=ctx.member_id, body=actions.NewPost(
            message=body.message, link=body.link, image_asset_id=body.image_asset_id, scheduled_at=body.scheduled_at,
            photo_asset_ids=list(body.photo_asset_ids or []), video_asset_id=body.video_asset_id,
            thumbnail_asset_id=body.thumbnail_asset_id, title=body.title))
        if comment is not None:
            warning = fc.attach_facebook(db, request.app.state.settings, post, comment, ctx.member_id, p.client, p.cipher)
    out = q.post_out(post)
    out.first_comment_warning = warning
    return commit(db, out)


@router.put("/videos", response_model=s.VideoAssetOut, status_code=status.HTTP_201_CREATED,
            openapi_extra={"requestBody": {"content": {"video/mp4": {"schema": {"type": "string", "format": "binary"}}}}},
            summary="Upload an MP4 or MOV for a Facebook video post (raw body, at most FACEBOOK_VIDEO_MAX_MB)")
async def upload_video(request: Request, db: DB, ctx: Ctx, _perm=require("facebook:publish")):
    limit_mb = request.app.state.settings.facebook_video_max_mb
    limit = limit_mb * 1024 * 1024
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        raise PayloadTooLargeError(f"The video is too large (max {limit_mb} MB).")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise PayloadTooLargeError(f"The video is too large (max {limit_mb} MB).")

    def _store() -> s.VideoAssetOut:
        video = actions.store_video(db, member_id=ctx.member_id, data=bytes(data), declared_type=request.headers.get("content-type"),
                                    max_bytes=limit)
        return commit(db, s.VideoAssetOut(id=video.id, byte_size=video.byte_size, content_type=video.content_type))

    return await run_in_threadpool(_store)


@router.delete("/posts/{post_id}", response_model=s.OkOut, summary="Delete a post on Facebook")
def delete_post(request: Request, db: DB, post_id: PostId, _perm=require("facebook:publish"),
                confirm: str | None = Query(default=None, max_length=20)):
    post = actions.get_post(db, post_id)
    conn.ensure_configured(request.app.state.settings)
    with _Provider(request) as p:
        actions.delete_post(db, p.client, p.cipher, post, confirm_text=confirm)
    return commit(db, s.OkOut(id=post_id))


@router.patch("/posts/{post_id}", response_model=s.FacebookPostOut, summary="Edit a published post's text on Facebook")
def edit_post(request: Request, db: DB, post_id: PostId, body: s.EditPostIn, _perm=require("facebook:publish")):
    post = actions.get_post(db, post_id)
    conn.ensure_configured(request.app.state.settings)
    with _Provider(request) as p:
        actions.edit_post(db, p.client, p.cipher, post, body.message)
    return commit(db, q.post_out(post))


@router.post("/posts/{post_id}/sync", response_model=s.FacebookPostOut, summary="Refresh one post (fields, insights, comments) now")
def sync_post(request: Request, db: DB, post_id: PostId, _perm=require("facebook:publish")):
    post = actions.get_post(db, post_id)
    with _Provider(request) as p:
        actions.refresh_post(db, p.client, p.cipher, post)
    return commit(db, q.post_out(post))


class SyncUnavailableError(ApiError):
    status_code = 503
    code = "sync_unavailable"


@router.post("/pages/{page_id}/sync", response_model=s.SyncQueuedOut, status_code=status.HTTP_202_ACCEPTED,
             summary="Queue a background sync of the Page (posts, comments and insights)")
def sync_page(request: Request, db: DB, ctx: Ctx, page_id: PageId, _perm=require("facebook:publish")):
    """A durable job (SYNC-1): a Page that already has a queued or running sync returns that job (``deduplicated``)."""
    from app.services.facebook import jobs as fb_jobs

    settings = request.app.state.settings
    conn.ensure_configured(settings)
    page = conn.usable_page(db, page_id)
    dispatcher = getattr(request.app.state, "job_dispatcher", None)
    if dispatcher is None:
        raise SyncUnavailableError("Background jobs are not configured (REDIS_URL), so a sync cannot be queued.")
    result = fb_jobs.enqueue(db, settings, page, trigger="manual", member_id=ctx.member_id)
    db.commit()  # the job row exists before any worker can pick it up
    if result.created:
        fb_jobs.dispatch(db, dispatcher, [result.job.id])
    return s.SyncQueuedOut(queued=True, page_id=page.id, job_id=result.job.id, status=result.job.status, deduplicated=not result.created)


@router.put("/assets", response_model=s.AssetOut, status_code=status.HTTP_201_CREATED,
            openapi_extra={"requestBody": {"content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}}}},
            summary="Upload a JPEG for a Facebook photo post (raw body, ≤ 8 MB)")
async def upload_asset(request: Request, db: DB, ctx: Ctx, _perm=require("facebook:publish")):
    limit = ig_publishing.MAX_IMAGE_BYTES
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        raise PayloadTooLargeError("The picture is too large (max 8 MB).")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise PayloadTooLargeError("The picture is too large (max 8 MB).")

    def _store() -> s.AssetOut:
        asset = ig_publishing.store_asset(db, member_id=ctx.member_id, data=bytes(data), declared_type=request.headers.get("content-type"))
        width, height = asset.__dict__.get("_dimensions") or (None, None)
        return commit(db, s.AssetOut(id=asset.id, byte_size=asset.byte_size, width=width, height=height,
                                     preview_url=f"/api/v1/integrations/instagram/publish-assets/{asset.id}"))

    return await run_in_threadpool(_store)


# ---------------------------------------------------------------------------- comments
@router.post("/comments/{comment_id}/reply", response_model=s.FacebookCommentOut, summary="Reply to a comment as the Page")
def reply_comment(request: Request, db: DB, comment_id: CommentId, body: s.ReplyIn, _perm=require("facebook:publish")):
    comment = actions.get_comment(db, comment_id)
    with _Provider(request) as p:
        actions.reply(db, p.client, p.cipher, comment, body.message)
    return commit(db, q.comment_out(comment, actions.get_post(db, comment.post_id)))


@router.post("/comments/{comment_id}/hide", response_model=s.FacebookCommentOut, summary="Hide or unhide a comment")
def hide_comment(request: Request, db: DB, comment_id: CommentId, body: s.HideIn, _perm=require("facebook:publish")):
    comment = actions.get_comment(db, comment_id)
    with _Provider(request) as p:
        actions.set_hidden(db, p.client, p.cipher, comment, body.hidden)
    return commit(db, q.comment_out(comment, actions.get_post(db, comment.post_id)))


@router.delete("/comments/{comment_id}", response_model=s.OkOut, summary="Delete a comment on Facebook")
def delete_comment(request: Request, db: DB, comment_id: CommentId, _perm=require("facebook:publish")):
    comment = actions.get_comment(db, comment_id)
    with _Provider(request) as p:
        actions.delete_comment(db, p.client, p.cipher, comment)
    return commit(db, s.OkOut(id=comment_id))


# ----------------------------------------------------------------------------------- public
@public.get("/callback", summary="OAuth redirect target registered in the Meta App Dashboard (Facebook Login for Business)")
def oauth_callback(request: Request, db: DB, state: str | None = Query(None, max_length=200), code: str | None = Query(None, max_length=2048),
                   error: str | None = Query(None, max_length=100)):
    settings = request.app.state.settings
    result = conn.complete_callback(
        db, settings, lambda: make_client(request), lambda: make_cipher(request),
        state=state, code=code, error=error, session_token=request.cookies.get(settings.session_cookie_name),
    )
    if result.page_ids and (dispatcher := getattr(request.app.state, "job_dispatcher", None)):
        from app.services.facebook import jobs as fb_jobs

        fb_jobs.queue_first_syncs(db, settings, dispatcher, result.page_ids)  # first sync right away, in the background
    params = {"facebook": "connected" if result.outcome == "connected" else "error"}
    if result.outcome != "connected":
        params["reason"] = result.outcome if result.outcome in conn.CALLBACK_REASONS else "authorization_failed"
    else:
        params["pages"] = str(len(result.page_ids))
    response = RedirectResponse(f"{settings.frontend_url.rstrip('/')}/accounts?{urlencode(params)}", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@public.post("/deauthorize", summary="Meta deauthorization callback (the person removed the Facebook app)")
def deauthorize(request: Request, db: DB, signed_request: str | None = SignedRequest):
    conn.ensure_configured(request.app.state.settings)
    affected = signed.handle_deauthorize(db, request.app.state.settings, signed_request)
    return commit(db, {"ok": True, "connections": affected})


@public.post("/data-deletion", response_model=DataDeletionOut, summary="Meta data-deletion callback (Facebook app)")
def data_deletion(request: Request, db: DB, signed_request: str | None = SignedRequest):
    settings = request.app.state.settings
    conn.ensure_configured(settings)
    receipt = signed.handle_data_deletion(db, settings, signed_request)
    base = str(settings.facebook_redirect_uri).rsplit("/callback", 1)[0]
    return commit(db, DataDeletionOut(url=f"{base}/data-deletion/{receipt.confirmation_code}", confirmation_code=receipt.confirmation_code))


@public.get("/data-deletion/{code}", summary="Status of a Facebook data-deletion request")
def data_deletion_status(db: DB, code: str = Path(min_length=8, max_length=64, pattern=r"^[a-f0-9]+$")):
    receipt = db.scalar(select(InstagramDataDeletionRequest).where(InstagramDataDeletionRequest.confirmation_code == code,
                                                                   InstagramDataDeletionRequest.provider == signed.PROVIDER))
    if receipt is None:
        raise NotFoundError("Data deletion request", code)  # same answer for any unknown code: nothing about who exists
    from app.services.privacy.deletion import public_view

    return public_view(receipt, "facebook")
