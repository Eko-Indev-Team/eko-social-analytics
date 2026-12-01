"""Facebook Page routes (Part B of docs/UNIFIED_PLATFORM_PLAN.md).

Authenticated (mounted with ``require_auth``; tenant-scoped):
    GET    /facebook/status                         read             · { configured, pages: FacebookPage[], … }
    GET    /facebook/connect-url                    accounts:manage  · Facebook Login for Business dialog URL (single-use state)
    DELETE /facebook/pages/{id}                     accounts:manage  · disconnect: deletes the token and fetched data
    GET    /facebook/pages/{id}/summary?days=30     read
    GET    /facebook/pages/{id}/posts?status=&page=&pageSize=      read
    POST   /facebook/pages/{id}/posts               facebook:publish · { message, link?, imageAssetId?, scheduledAt? } → 201
    POST   /facebook/pages/{id}/sync                facebook:publish · queue a background Page sync → 202
    DELETE /facebook/posts/{postId}                 facebook:publish
    POST   /facebook/posts/{postId}/sync            facebook:publish · refresh one post (fields, insights, comments) now
    GET    /facebook/pages/{id}/comments?status=unreplied|all&page=&pageSize=&postId=   read
    POST   /facebook/comments/{id}/reply            facebook:publish · { message }
    POST   /facebook/comments/{id}/hide             facebook:publish · { hidden }
    DELETE /facebook/comments/{id}                  facebook:publish
    PUT    /facebook/assets                         facebook:publish · raw JPEG body (≤ 8 MB) → { id, previewUrl, … }

Public (Facebook's redirect, validated by the single-use state + the initiating session cookie):
    GET    /integrations/facebook/callback
"""

from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Path, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse

from app.api.deps import DB, Ctx, commit, require
from app.api.routes.publishing import PayloadTooLargeError
from app.core.errors import ApiError
from app.schemas import facebook as s
from app.services.auth import ensure_rate_limit_ok
from app.services.facebook import actions
from app.services.facebook import connections as conn
from app.services.facebook import queries as q
from app.services.facebook.provider import FacebookClient
from app.services.instagram import publishing as ig_publishing
from app.services.instagram.crypto import TokenCipher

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


@router.delete("/pages/{page_id}", response_model=s.FacebookPageOut, summary="Disconnect a Page (deletes its token, posts, comments and insights)")
def disconnect_page(request: Request, db: DB, ctx: Ctx, page_id: PageId, _perm=require("accounts:manage")):
    page = conn.disconnect(db, ctx, page_id)
    return commit(db, q.page_out(request.app.state.settings, page))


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
    page = conn.usable_page(db, page_id)
    with _Provider(request) as p:
        post = actions.create_post(db, p.client, p.cipher, page=page, member_id=ctx.member_id, body=actions.NewPost(
            message=body.message, link=body.link, image_asset_id=body.image_asset_id, scheduled_at=body.scheduled_at))
    return commit(db, q.post_out(post))


@router.delete("/posts/{post_id}", response_model=s.OkOut, summary="Delete a post on Facebook")
def delete_post(request: Request, db: DB, post_id: PostId, _perm=require("facebook:publish")):
    post = actions.get_post(db, post_id)
    conn.ensure_configured(request.app.state.settings)
    with _Provider(request) as p:
        actions.delete_post(db, p.client, p.cipher, post)
    return commit(db, s.OkOut(id=post_id))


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
def sync_page(request: Request, db: DB, page_id: PageId, _perm=require("facebook:publish")):
    conn.ensure_configured(request.app.state.settings)
    page = conn.usable_page(db, page_id)
    dispatcher = getattr(request.app.state, "job_dispatcher", None)
    if dispatcher is None:
        raise SyncUnavailableError("Background jobs are not configured (REDIS_URL), so a sync cannot be queued.")
    dispatcher(page.id, 0.0)
    return s.SyncQueuedOut(queued=True, page_id=page.id)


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
        for page_id in result.page_ids:  # first sync right away, in the background
            dispatcher(page_id, 0.0)
    params = {"facebook": "connected" if result.outcome == "connected" else "error"}
    if result.outcome != "connected":
        params["reason"] = result.outcome if result.outcome in conn.CALLBACK_REASONS else "authorization_failed"
    else:
        params["pages"] = str(len(result.page_ids))
    response = RedirectResponse(f"{settings.frontend_url.rstrip('/')}/accounts?{urlencode(params)}", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
