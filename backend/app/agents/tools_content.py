"""Tools of the ``content_scheduler`` agent (docs/AGENTS_PLAN.md #7). Each wraps NADIA's own publishing services:

* ``schedule_instagram_post`` — ``app.services.instagram.publishing.create_publication`` with a schedule (the worker
  publishes it at that time). Needs approval and ``instagram:publish``. Undo = cancel the publication while it is still
  scheduled.
* ``schedule_facebook_post`` — ``app.services.facebook.actions.create_post`` with ``scheduled_at`` (Facebook holds the
  post until then). Needs approval and ``facebook:publish``. Undo = delete the scheduled post on Facebook.
* ``write_post_caption`` — tool of ``creative_studio`` (since 2026-12-25 it writes the post captions): approving it
  records the caption a person approved (edited or not). Nothing is posted; the Content scheduler later schedules a post
  with it. Always needs approval. Undo withdraws the caption while no post uses it yet.
* ``create_task`` — an internal task for the team, written as an in-app notification (there is no tasks table). Used when
  a post cannot be scheduled automatically (no picture available, no publishing permission).

A tool refuses with ``not_configured: …`` when its account or Page is not connected; nothing is sent then.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any


from app.core.config import Settings
from app.core.errors import ApiError
from app.models import FacebookPage, FacebookPost, InstagramConnection
from app.models.enums import IgConnectionStatus
from app.services.common import IST

from .base import AgentContext
from .tools import Tool, ToolError, agent_notify, get_tool, has_tool, register, remove_notifications

# Schedules closer than this are refused at execution time: an approval that arrives after the slot must not turn into an
# immediate post (Instagram publishes "now" for a time in the past; Facebook needs at least 10 minutes).
MIN_LEAD = timedelta(minutes=15)
IG_MAX_AHEAD = timedelta(days=75)
FB_MAX_AHEAD = timedelta(days=30)
FB_PUBLISH_SCOPE = "pages_manage_posts"


def _default_facebook_client(settings: Settings):
    from app.services.facebook.provider import FacebookClient

    return FacebookClient(settings)


# Tests replace this with a fake Graph client (same methods as ``FacebookClient``).
FACEBOOK_CLIENT_FACTORY: Callable[[Settings], Any] = _default_facebook_client


def _when(payload: dict[str, Any], ctx: AgentContext, *, max_ahead: timedelta) -> datetime:
    raw = str(payload.get("scheduledAt") or "").strip()
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ToolError("The scheduled time is not a valid date and time.") from None
    if when.tzinfo is None:
        when = when.replace(tzinfo=IST)
    if when < ctx.now + MIN_LEAD:
        raise ToolError("The scheduled time has already passed (or is less than 15 minutes away). Pick a later time and approve again.")
    if when > ctx.now + max_ahead:
        raise ToolError(f"The post can be scheduled at most {max_ahead.days} days ahead.")
    return when.astimezone(timezone.utc)


def _caption(payload: dict[str, Any]) -> str:
    caption = str(payload.get("caption") or "").strip()
    if not caption:
        raise ToolError("The caption is empty.")
    return caption


def _api_error(exc: ApiError) -> ToolError:
    return ToolError(getattr(exc, "message", None) or str(exc))


# ------------------------------------------------------------------------------------- Instagram
def _ig_connection(ctx: AgentContext, payload: dict[str, Any]) -> InstagramConnection:
    from app.services.instagram.publishing import has_publish_scope

    conn = ctx.db.get(InstagramConnection, str(payload.get("connectionId") or ""))
    if conn is None or conn.status == IgConnectionStatus.disconnected:
        raise ToolError("not_configured: the Instagram account is not connected.")
    if conn.status != IgConnectionStatus.connected:
        raise ToolError("not_configured: reconnect the Instagram account before scheduling posts.")
    if not has_publish_scope(conn.granted_scopes):
        raise ToolError("not_configured: the Instagram account was connected without the content publishing permission.")
    return conn


def _ig_item(payload: dict[str, Any]) -> tuple[str, str, str]:
    from app.services.instagram.publishing import _check_url

    media_type = "video" if payload.get("mediaType") == "video" else "image"
    url = str(payload.get("mediaUrl") or "").strip()
    if not url:
        raise ToolError("An Instagram post needs a picture or video link.")
    try:
        url = _check_url(url, "picture" if media_type == "image" else "video")
    except ApiError as exc:
        raise _api_error(exc) from None
    return ("reel" if media_type == "video" else "image"), media_type, url


def _first_comment(ctx: AgentContext, *, instagram=None, facebook=None, client=None, cipher=None) -> str | None:
    """The content scheduler's "website link as first comment" setting: ask for the comment on the post just scheduled.
    A comment problem never fails the post (it comes back as a warning)."""
    from app.agents.content_scheduler import first_comment_setting
    from app.services.post_calendar import first_comment as fc
    from app.services.post_calendar.links import clean_comment

    setting = first_comment_setting(ctx.db)
    if setting is None:
        return None
    try:
        text = clean_comment(ctx.db, setting.get("text"))
    except ApiError as exc:
        return f"The website link comment was not added: {exc.message}"
    if instagram is not None:
        return fc.attach_instagram(ctx.db, instagram, text, ctx.member_id)
    return fc.attach_facebook(ctx.db, ctx.settings, facebook, text, ctx.member_id, client, cipher)


def ig_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.instagram.publishing import _check_caption

    conn = _ig_connection(ctx, payload)
    kind, _media_type, url = _ig_item(payload)
    when = _when(payload, ctx, max_ahead=IG_MAX_AHEAD)
    try:
        _check_caption(_caption(payload), kind)
    except ApiError as exc:
        raise _api_error(exc) from None
    return {"account": f"@{conn.username}", "kind": kind, "mediaUrl": url, "scheduledAt": when.isoformat(), "wouldSchedule": True}


def ig_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.instagram import publishing as pub

    conn = _ig_connection(ctx, payload)
    kind, media_type, url = _ig_item(payload)
    when = _when(payload, ctx, max_ahead=IG_MAX_AHEAD)
    try:
        created = pub.create_publication(ctx.db, ctx.settings, member_id=ctx.member_id, connection_id=conn.id, kind=kind,  # type: ignore[arg-type]
                                         caption=_caption(payload), items=[pub.ItemIn(type=media_type, url=url)], scheduled_at=when)
    except ApiError as exc:
        raise _api_error(exc) from None
    if created.status != "scheduled":  # never publish immediately from an agent action
        raise ToolError("The post was not scheduled.")
    warning = _first_comment(ctx, instagram=created)
    return {**({"firstCommentWarning": warning} if warning else {}), "publicationId": created.id, "status": created.status, "scheduledAt": when.isoformat(), "account": f"@{conn.username}",
            "undo": {"publicationId": created.id}}


def ig_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    from app.services.instagram import publishing as pub

    publication_id = (undo or {}).get("publicationId")
    if not publication_id:
        raise ToolError("Nothing to undo.")
    try:
        cancelled = pub.cancel(ctx.db, publication_id)
    except ApiError as exc:
        raise _api_error(exc) from None
    return {"publicationId": cancelled.id, "status": cancelled.status}


# -------------------------------------------------------------------------------------- Facebook
def _fb_page(ctx: AgentContext, payload: dict[str, Any]) -> FacebookPage:
    if not ctx.settings.facebook_configured:
        raise ToolError("not_configured: the Facebook app is not configured (FACEBOOK_APP_ID / FACEBOOK_APP_SECRET).")
    page = ctx.db.get(FacebookPage, str(payload.get("pageId") or ""))
    if page is None or page.status == "disconnected":
        raise ToolError("not_configured: the Facebook Page is not connected.")
    if page.status not in ("connected", "action_required"):
        raise ToolError("not_configured: the Facebook Page needs to be reconnected.")
    if FB_PUBLISH_SCOPE not in set(page.granted_scopes or []):
        raise ToolError(f"not_configured: the Facebook Page was connected without {FB_PUBLISH_SCOPE}.")
    return page


def _fb_body(ctx: AgentContext, payload: dict[str, Any]):
    from app.services.facebook.actions import NewPost, validate_post

    body = NewPost(message=_caption(payload), link=(payload.get("link") or None), image_asset_id=(payload.get("imageAssetId") or None),
                   scheduled_at=_when(payload, ctx, max_ahead=FB_MAX_AHEAD))
    try:
        validate_post(ctx.db, body, now=ctx.now)
    except ApiError as exc:
        raise _api_error(exc) from None
    return body


def fb_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    page = _fb_page(ctx, payload)
    body = _fb_body(ctx, payload)
    return {"page": page.name, "scheduledAt": body.scheduled_at.isoformat() if body.scheduled_at else None,
            "withPicture": bool(body.image_asset_id), "link": body.link, "wouldSchedule": True}


def fb_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.facebook import actions
    from app.services.instagram.crypto import TokenCipher

    page = _fb_page(ctx, payload)
    body = _fb_body(ctx, payload)
    client = FACEBOOK_CLIENT_FACTORY(ctx.settings)
    try:
        cipher = TokenCipher.from_settings(ctx.settings)
        post = actions.create_post(ctx.db, client, cipher, page=page, member_id=ctx.member_id,  # type: ignore[arg-type]
                                   body=body)
        warning = _first_comment(ctx, facebook=post, client=client, cipher=cipher)
    except ApiError as exc:
        raise _api_error(exc) from None
    finally:
        close = getattr(client, "close", None)
        if close:
            close()
    return {**({"firstCommentWarning": warning} if warning else {}), "postId": post.id, "fbPostId": post.fb_post_id, "status": post.status, "page": page.name,
            "scheduledAt": post.scheduled_publish_time.isoformat() if post.scheduled_publish_time else None, "undo": {"postId": post.id}}


def fb_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    from app.services.facebook import actions
    from app.services.instagram.crypto import TokenCipher

    post = ctx.db.get(FacebookPost, str((undo or {}).get("postId") or ""))
    if post is None:
        raise ToolError("The Facebook post was not found.")
    client = FACEBOOK_CLIENT_FACTORY(ctx.settings)
    try:
        actions.delete_post(ctx.db, client, TokenCipher.from_settings(ctx.settings), post)
    except ApiError as exc:
        raise _api_error(exc) from None
    finally:
        close = getattr(client, "close", None)
        if close:
            close()
    return {"postId": post.id, "status": post.status}


# -------------------------------------------------------------------------------- write_post_caption
CAPTION_PLATFORMS = ("instagram", "facebook")


def _caption_fields(payload: dict[str, Any]) -> dict[str, Any]:
    caption = _caption(payload)
    if len(caption) > 2200:
        raise ToolError("The caption is longer than 2,200 characters (Instagram's limit).")
    platform = payload.get("platform")
    if platform not in CAPTION_PLATFORMS:
        raise ToolError("The caption needs a platform (instagram or facebook).")
    return {"caption": caption, "platform": platform, "language": payload.get("language"), "sourceMediaId": payload.get("sourceMediaId"),
            "connectionId": payload.get("connectionId"), "pageId": payload.get("pageId")}


def caption_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    fields = _caption_fields(payload)
    return {"wouldRecord": True, "platform": fields["platform"], "characters": len(fields["caption"]), "posted": False}


def caption_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    fields = _caption_fields(payload)
    return {**fields, "approvedCaption": True, "posted": False, "undo": {"withdraw": True}}


def caption_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    from sqlalchemy import select

    from app.models import AgentAction

    action_id = getattr(ctx, "action_id", None)
    if action_id:
        used = ctx.db.scalar(select(AgentAction.id).where(
            AgentAction.agent_key == "content_scheduler", AgentAction.payload["captionActionId"].astext == action_id,
            AgentAction.status.in_(("proposed", "approved", "modified", "executing", "done"))).limit(1))
        if used:
            raise ToolError("A scheduled post already uses this caption: undo or reject that post first.")
    return {"withdrawn": True}


# ------------------------------------------------------------------------------------- create_task
def _task_fields(payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("body") or "").strip()
    if not title or not body:
        raise ToolError("A task needs a title and a description.")
    href = payload.get("href") if isinstance(payload.get("href"), str) and str(payload.get("href")).startswith("/") else "/agents/inbox"
    return {"title": title[:300], "body": body[:4000], "href": href, "category": payload.get("category") or "content"}


def task_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    fields = _task_fields(payload)
    return {"inApp": True, "title": fields["title"], "href": fields["href"]}


def task_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    """An internal team task: an in-app notification (never e-mail) through the core notification service, for the
    members who can act on it (``write``)."""
    fields = _task_fields(payload)
    category = fields["category"] if fields["category"] in ("campaigns", "leads", "content", "account", "ai", "reports") else "content"
    agent_title = str(payload.get("agentTitle") or "NADIA agent")
    result = agent_notify(ctx, event_type="agent.task", category=category, title=f"Task: {fields['title']}", body=fields["body"],
                          href=fields["href"], action_label="Open", icon="task_alt", source=agent_title,
                          meta=[m for m in payload.get("meta") or [] if isinstance(m, dict)][:8], permission="write", email=False)
    ids = list(result.created)
    return {"taskId": ids[0] if ids else None, "notificationId": ids[0] if ids else None, "notificationIds": ids,
            "undo": {"notificationIds": ids}}


def task_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    return {"taskRemoved": bool(remove_notifications(ctx, undo))}


register(Tool(
    name="schedule_instagram_post", provider_mutation=True, risk="medium", permission="instagram:publish", requires_approval=True,
    description="Schedules an Instagram post through NADIA's publishing service (the worker publishes it at the scheduled time).",
    run=ig_run, dry_run=ig_dry_run, undo=ig_undo, editable_fields=("caption", "scheduledAt"),
    content_fields=("caption",), content_channel="post",
))
register(Tool(
    name="schedule_facebook_post", provider_mutation=True, risk="medium", permission="facebook:publish", requires_approval=True,
    description="Schedules a Facebook Page post (Facebook publishes it at the scheduled time).",
    run=fb_run, dry_run=fb_dry_run, undo=fb_undo, editable_fields=("caption", "scheduledAt"),
    content_fields=("caption",), content_channel="post",
))
register(Tool(
    name="write_post_caption", risk="medium", permission="write", requires_approval=True,
    description=("Records a post caption a person approved, for the Content scheduler to schedule with. Nothing is posted by "
                 "this tool; the post itself needs its own approval."),
    run=caption_run, dry_run=caption_dry_run, undo=caption_undo, editable_fields=("caption",),
    content_fields=("caption",), content_channel="post",
))
# Another team may register a create_task of its own; the first registration wins so the two never fight.
if not has_tool("create_task"):
    register(Tool(
        name="create_task", risk="low", permission="write", requires_approval=False,
        description="Creates an internal task for the team (an in-app notification with a link). Nothing is sent outside NADIA.",
        run=task_run, dry_run=task_dry_run, undo=task_undo, editable_fields=("title", "body"),
    ))
assert get_tool("create_task")
