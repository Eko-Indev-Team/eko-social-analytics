"""Tools of the ``engagement_responder`` agent (docs/AGENTS_PLAN.md #2). They wrap NADIA's own comment services:

* ``reply_instagram_comment`` — a public reply through the Instagram Graph API (``POST /<comment>/replies``) on the
  connected account; the reply is stored in ``instagram_comments`` like a synced one. Needs approval. Refuses with
  ``not_configured`` when Instagram is not set up or the account lacks the manage-comments permission.
* ``reply_facebook_comment`` — a reply as the Page (the same Graph call and table updates as
  ``POST /facebook/comments/{id}/reply``). Needs approval and ``facebook:publish``; ``not_configured`` without
  ``pages_manage_engagement``. Undo deletes the reply on Facebook.
* ``hide_comment`` — hides an Instagram or Facebook comment (spam). Needs approval. Undo unhides it.
* ``convert_to_lead`` — the existing comment → lead conversion (``app.services.engagement.convert_comment_to_lead``,
  idempotent). Low risk.
* ``create_task`` — an internal task for the team (in-app notification). Shared with ``content_scheduler``: whichever
  module registers it first wins; both take ``title``, ``body``, ``href``, ``category``, ``meta``.

Replies are never sent twice: a comment that already has a reply from the account/Page (or a done reply action) is
refused, and a daily cap (``settings.daily_reply_cap`` of the agent) is enforced here as well as in the plan.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any

from sqlalchemy import delete, func, select

from app.core.config import Settings
from app.core.errors import ApiError
from app.models import AgentAction, Comment, FacebookComment, FacebookPage, InstagramComment, InstagramConnection, InstagramToken, Notification
from app.models.enums import IgConnectionStatus
from app.services.instagram.connections import client_for
from app.services.common import IST, utcnow
from app.services.instagram.crypto import TokenCipher, TokenDecryptError
from app.services.instagram.provider import ProviderError

from .base import AgentContext
from .tools import Tool, ToolError, agent_key_of, has_tool, register

IG_COMMENT_SCOPES = frozenset({"instagram_business_manage_comments", "instagram_manage_comments"})
FB_ENGAGEMENT_SCOPE = "pages_manage_engagement"
REPLY_KINDS = ("reply_instagram_comment", "reply_facebook_comment")
DEFAULT_DAILY_REPLY_CAP = 40
IG_MAX_REPLY = 2_200
FB_MAX_REPLY = 8_000


def _ig_client(settings: Settings):
    from app.services.instagram.provider import InstagramClient

    return InstagramClient(settings)


def _fb_client(settings: Settings):
    from app.services.facebook.provider import FacebookClient

    return FacebookClient(settings)


# Tests swap these for fakes (no network).
CLIENT_FACTORIES: dict[str, Callable[[Settings], Any]] = {"instagram": _ig_client, "facebook": _fb_client}


def ig_can_reply(connection: InstagramConnection) -> bool:
    return bool(IG_COMMENT_SCOPES & set(connection.granted_scopes or []))


def fb_can_reply(page: FacebookPage) -> bool:
    return FB_ENGAGEMENT_SCOPE in set(page.granted_scopes or [])


# ------------------------------------------------------------------------------------------------ shared
def _message(payload: dict[str, Any], limit: int) -> str:
    text = str(payload.get("message") or "").strip()
    if not text:
        raise ToolError("The reply is empty.")
    if len(text) > limit:
        raise ToolError(f"The reply is too long (max {limit} characters).")
    return text


def _ist_day_start(ctx: AgentContext):
    return ctx.now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)


def reply_cap(ctx: AgentContext) -> int:
    settings = (ctx.agent.settings if ctx.agent is not None else None) or {}
    try:
        return max(0, int(settings.get("daily_reply_cap", DEFAULT_DAILY_REPLY_CAP)))
    except (TypeError, ValueError):
        return DEFAULT_DAILY_REPLY_CAP


def replies_done_today(ctx: AgentContext) -> int:
    return ctx.db.scalar(select(func.count()).select_from(AgentAction).where(
        AgentAction.kind.in_(REPLY_KINDS), AgentAction.status == "done", AgentAction.executed_at >= _ist_day_start(ctx))) or 0


def _check_cap(ctx: AgentContext) -> int:
    cap, used = reply_cap(ctx), replies_done_today(ctx)
    if used >= cap:
        raise ToolError(f"The daily reply cap ({cap}) is reached. Raise it in the Engagement responder settings or reply tomorrow.")
    return cap - used


def _reply_action_done(ctx: AgentContext, comment_id: str) -> bool:
    return ctx.db.scalar(select(AgentAction.id).where(AgentAction.kind.in_(REPLY_KINDS), AgentAction.target_id == comment_id,
                                                      AgentAction.status == "done").limit(1)) is not None


def _provider_error(exc: ProviderError) -> ToolError:
    return ToolError(exc.safe_message)


# --------------------------------------------------------------------------------------------- Instagram
def _ig_target(ctx: AgentContext, payload: dict[str, Any]) -> tuple[InstagramComment, InstagramConnection]:
    if not ctx.settings.instagram_enabled:
        raise ToolError("not_configured: Instagram is not configured on this server.")
    comment = ctx.db.get(InstagramComment, str(payload.get("commentId") or ""))
    if comment is None:
        raise ToolError("This Instagram comment is no longer in NADIA (it may have been deleted).")
    connection = ctx.db.get(InstagramConnection, comment.connection_id)
    if connection is None or connection.status != IgConnectionStatus.connected:
        raise ToolError("not_configured: The Instagram account is not connected. Reconnect it in Settings.")
    if not ig_can_reply(connection):
        raise ToolError(f"not_configured: @{connection.username} was connected without the comments permission "
                        "(instagram_business_manage_comments). Reconnect it with that permission.")
    return comment, connection


def ig_already_replied(db, comment: InstagramComment, connection: InstagramConnection) -> bool:
    return db.scalar(select(InstagramComment.id).where(
        InstagramComment.connection_id == connection.id, InstagramComment.parent_ig_comment_id == comment.ig_comment_id,
        func.lower(InstagramComment.username) == (connection.username or "").lower()).limit(1)) is not None


def _ig_token(ctx: AgentContext, connection: InstagramConnection) -> str:
    row = ctx.db.get(InstagramToken, connection.id)
    if row is None:
        raise ToolError("not_configured: No Instagram access token is stored for this account. Reconnect it.")
    if row.expires_at and row.expires_at <= utcnow():
        raise ToolError("not_configured: The Instagram access token expired. Reconnect the account.")
    try:
        return TokenCipher.from_settings(ctx.settings).decrypt(row.ciphertext, row.key_version)
    except (TokenDecryptError, RuntimeError):
        raise ToolError("not_configured: The stored Instagram token cannot be read. Reconnect the account.") from None


def ig_reply_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    comment, connection = _ig_target(ctx, payload)
    text = _message(payload, IG_MAX_REPLY)
    return {"platform": "instagram", "account": f"@{connection.username}", "to": f"@{comment.username or 'unknown'}", "message": text,
            "alreadyReplied": ig_already_replied(ctx.db, comment, connection) or _reply_action_done(ctx, comment.id),
            "repliesLeftToday": max(0, reply_cap(ctx) - replies_done_today(ctx))}


def ig_reply_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    comment, connection = _ig_target(ctx, payload)
    text = _message(payload, IG_MAX_REPLY)
    if ig_already_replied(ctx.db, comment, connection) or _reply_action_done(ctx, comment.id):
        raise ToolError("@" + connection.username + " already replied to this comment; NADIA never replies twice.")
    _check_cap(ctx)
    token = _ig_token(ctx, connection)
    client = client_for(CLIENT_FACTORIES["instagram"](ctx.settings), connection)
    try:
        reply_id = client.reply_to_comment(token, comment.ig_comment_id, text)
    except ProviderError as exc:
        raise _provider_error(exc) from None
    finally:
        client.close()
    now = utcnow()
    ctx.db.add(InstagramComment(id=f"igcm_{secrets.token_hex(8)}", workspace_id=comment.workspace_id, connection_id=connection.id,
                                media_id=comment.media_id, ig_comment_id=reply_id, parent_ig_comment_id=comment.ig_comment_id, text=text,
                                username=connection.username, like_count=None, hidden=False, commented_at=now, first_seen_at=now, last_seen_at=now))
    ctx.db.flush()
    return {"platform": "instagram", "commentId": comment.id, "replyId": reply_id, "account": f"@{connection.username}"}


# ---------------------------------------------------------------------------------------------- Facebook
def _fb_target(ctx: AgentContext, payload: dict[str, Any]) -> tuple[FacebookComment, FacebookPage]:
    if not ctx.settings.facebook_configured:
        raise ToolError("not_configured: The Facebook Page integration is not configured on this server.")
    comment = ctx.db.get(FacebookComment, str(payload.get("commentId") or ""))
    if comment is None:
        raise ToolError("This Facebook comment is no longer in NADIA (it may have been deleted).")
    page = ctx.db.get(FacebookPage, comment.page_id)
    if page is None or page.status not in ("connected", "action_required"):
        raise ToolError("not_configured: The Facebook Page needs to be reconnected.")
    if not fb_can_reply(page):
        raise ToolError(f"not_configured: \"{page.name}\" was connected without {FB_ENGAGEMENT_SCOPE}. Reconnect the Page with that permission.")
    return comment, page


def _fb_token(ctx: AgentContext, page: FacebookPage) -> str:
    from app.services.facebook import connections as conn

    try:
        return conn.page_token(TokenCipher.from_settings(ctx.settings), page)
    except (TokenDecryptError, RuntimeError):
        raise ToolError("not_configured: The stored Page token cannot be read. Reconnect the Page.") from None


def _fb_fail(page: FacebookPage, exc: ProviderError) -> ToolError:
    from app.services.facebook import connections as conn

    if exc.kind == "token_invalid":
        conn.mark_expired(page)  # saved with the action result (no commit inside the runner's transaction)
    elif exc.kind == "permission_denied":
        conn.mark_action_required(page)
    return _provider_error(exc)


def fb_reply_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    comment, page = _fb_target(ctx, payload)
    text = _message(payload, FB_MAX_REPLY)
    return {"platform": "facebook", "page": page.name, "to": comment.author_name or "unknown", "message": text,
            "alreadyReplied": bool(comment.replied_by_page) or _reply_action_done(ctx, comment.id),
            "repliesLeftToday": max(0, reply_cap(ctx) - replies_done_today(ctx))}


def fb_reply_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    comment, page = _fb_target(ctx, payload)
    text = _message(payload, FB_MAX_REPLY)
    if comment.replied_by_page or _reply_action_done(ctx, comment.id):
        raise ToolError(f"\"{page.name}\" already replied to this comment; NADIA never replies twice.")
    _check_cap(ctx)
    token = _fb_token(ctx, page)
    client = CLIENT_FACTORIES["facebook"](ctx.settings)
    try:
        reply_id = client.reply_to_comment(token, comment.fb_comment_id, text)
    except ProviderError as exc:
        raise _fb_fail(page, exc) from None
    finally:
        client.close()
    # Same table updates as app.services.facebook.actions.reply.
    now = utcnow()
    comment.replied_by_page = True
    comment.our_reply_id = reply_id
    if ctx.db.scalar(select(FacebookComment.id).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == reply_id)) is None:
        ctx.db.add(FacebookComment(id=f"fbcm_{secrets.token_hex(8)}", workspace_id=page.workspace_id, page_id=page.id, post_id=comment.post_id,
                                   fb_comment_id=reply_id, parent_id=comment.parent_id or comment.fb_comment_id, author_name=page.name,
                                   from_page=True, message=text, created_time=now, like_count=None, is_hidden=False, replied_by_page=False))
    ctx.db.flush()
    return {"platform": "facebook", "commentId": comment.id, "replyId": reply_id, "page": page.name,
            "undo": {"replyId": reply_id, "commentId": comment.id}}


def fb_reply_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    comment, page = _fb_target(ctx, {"commentId": (undo or {}).get("commentId")})
    reply_id = (undo or {}).get("replyId")
    if not reply_id:
        raise ToolError("Nothing to undo: the reply id is unknown.")
    token = _fb_token(ctx, page)
    client = CLIENT_FACTORIES["facebook"](ctx.settings)
    try:
        client.delete_object(token, reply_id)
    except ProviderError as exc:
        if exc.kind != "not_found":
            raise _fb_fail(page, exc) from None
    finally:
        client.close()
    ctx.db.execute(delete(FacebookComment).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == reply_id))
    if comment.our_reply_id == reply_id:
        comment.our_reply_id, comment.replied_by_page = None, False
    ctx.db.flush()
    return {"replyDeleted": True}


# ------------------------------------------------------------------------------------------------- hide
def _hide(ctx: AgentContext, payload: dict[str, Any], hidden: bool, *, dry: bool = False) -> dict[str, Any]:
    platform = payload.get("platform")
    if platform == "instagram":
        comment, connection = _ig_target(ctx, payload)
        if dry:
            return {"platform": "instagram", "account": f"@{connection.username}", "hide": hidden, "alreadyHidden": bool(comment.hidden)}
        token = _ig_token(ctx, connection)
        client = client_for(CLIENT_FACTORIES["instagram"](ctx.settings), connection)
        try:
            client.set_comment_hidden(token, comment.ig_comment_id, hidden)
        except ProviderError as exc:
            raise _provider_error(exc) from None
        finally:
            client.close()
        comment.hidden = hidden
    elif platform == "facebook":
        comment, page = _fb_target(ctx, payload)
        if dry:
            return {"platform": "facebook", "page": page.name, "hide": hidden, "alreadyHidden": bool(comment.is_hidden)}
        token = _fb_token(ctx, page)
        client = CLIENT_FACTORIES["facebook"](ctx.settings)
        try:
            client.set_comment_hidden(token, comment.fb_comment_id, hidden)
        except ProviderError as exc:
            raise _fb_fail(page, exc) from None
        finally:
            client.close()
        comment.is_hidden = hidden
    else:
        raise ToolError("Only Instagram and Facebook comments can be hidden.")
    ctx.db.flush()
    return {"platform": platform, "commentId": comment.id, "hidden": hidden, **({"undo": {"commentId": comment.id, "platform": platform}} if hidden else {})}


def hide_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    return _hide(ctx, payload, True, dry=True)


def hide_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    return _hide(ctx, payload, True)


def hide_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    result = _hide(ctx, {**payload, **(undo or {})}, False)
    return {"unhidden": True, "commentId": result["commentId"]}


# ------------------------------------------------------------------------------------- convert to lead
def _workspace_comment(ctx: AgentContext, payload: dict[str, Any]) -> Comment:
    comment = ctx.db.get(Comment, str(payload.get("commentId") or ""))
    if comment is None:
        raise ToolError("This comment is no longer in NADIA.")
    return comment


def convert_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    comment = _workspace_comment(ctx, payload)
    return {"commentId": comment.id, "handle": comment.handle, "alreadyLead": bool(comment.lead_id), "campaignAttributed": bool(comment.campaign_id)}


def convert_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.engagement import convert_comment_to_lead

    comment = _workspace_comment(ctx, payload)
    try:
        out = convert_comment_to_lead(ctx.db, comment.id, audit=False)  # the runner audits the action itself
    except ApiError as exc:
        raise ToolError(str(exc.message if hasattr(exc, "message") else exc)) from None
    return {"leadId": out.lead.id, "created": out.created, "commentId": comment.id, "handle": comment.handle}


# ------------------------------------------------------------------------------------------- create_task
def _task_fields(payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("body") or "").strip()
    if not title or not body:
        raise ToolError("A task needs a title and a description.")
    href = payload.get("href") if isinstance(payload.get("href"), str) and str(payload.get("href")).startswith("/") else "/agents/inbox"
    category = payload.get("category") if payload.get("category") in ("campaigns", "leads", "content", "account", "ai", "reports") else "leads"
    return {"title": title[:300], "body": body[:4000], "href": href, "category": category}


def task_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    fields = _task_fields(payload)
    return {"inApp": True, "title": fields["title"], "href": fields["href"]}


def task_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    fields = _task_fields(payload)
    agent_title = str(payload.get("agentTitle") or "NADIA agent")
    local = ctx.now.astimezone(IST)
    note = Notification(
        id=f"ntf_task_{secrets.token_hex(8)}", workspace_id=ctx.workspace_id, category=fields["category"], priority="standard",
        title=f"Task: {fields['title']}"[:300], body=fields["body"], time_label="Just now", timestamp_label=local.strftime("%b %d, %Y • %H:%M IST"),
        group="today", read=False, href=fields["href"], icon="task_alt", tone="slate",
        badge={"label": agent_title, "tone": "slate", "dot": False}, tags=[{"label": "Team task"}, {"label": f"Agent: {agent_title}"}],
        primary_action={"label": "Open", "href": fields["href"]}, secondary_action={"label": "Dismiss", "kind": "dismiss"},
        meta=[{"label": str(m.get("label")), "value": str(m.get("value", ""))} for m in payload.get("meta") or [] if isinstance(m, dict)][:8],
        position=-(int(ctx.now.timestamp()) % 2_000_000_000), agent_key=agent_key_of(ctx),
    )
    ctx.db.add(note)
    ctx.db.flush()
    return {"taskId": note.id, "notificationId": note.id, "undo": {"notificationId": note.id}}


def task_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    notification_id = (undo or {}).get("notificationId")
    removed = ctx.db.execute(delete(Notification).where(Notification.id == notification_id)).rowcount if notification_id else 0
    return {"taskRemoved": bool(removed)}


# --------------------------------------------------------------------------------------------- register
register(Tool(
    name="reply_instagram_comment", risk="medium", permission="write", requires_approval=True,
    description="Posts a public reply to an Instagram comment from the connected account (never twice to the same comment).",
    run=ig_reply_run, dry_run=ig_reply_dry_run, editable_fields=("message",), content_fields=("message",), content_channel="public_reply",
))
register(Tool(
    name="reply_facebook_comment", risk="medium", permission="facebook:publish", requires_approval=True,
    description="Posts a public reply to a Facebook Page comment as the Page (never twice to the same comment). Undo deletes the reply.",
    run=fb_reply_run, dry_run=fb_reply_dry_run, undo=fb_reply_undo, editable_fields=("message",), content_fields=("message",),
    content_channel="public_reply",
))
register(Tool(
    name="hide_comment", risk="medium", permission="write", requires_approval=True,
    description="Hides an Instagram or Facebook comment (spam). Undo unhides it.",
    run=hide_run, dry_run=hide_dry_run, undo=hide_undo,
))
register(Tool(
    name="convert_to_lead", risk="low", permission="write", requires_approval=False,
    description="Turns a comment into a lead with NADIA's comment → lead conversion (idempotent; nothing is posted).",
    run=convert_run, dry_run=convert_dry_run,
))
# content_scheduler registers a compatible create_task too; the first registration wins.
if not has_tool("create_task"):
    register(Tool(
        name="create_task", risk="low", permission="write", requires_approval=False,
        description="Creates an internal task for the team (an in-app notification with a link). Nothing is sent outside NADIA.",
        run=task_run, dry_run=task_dry_run, undo=task_undo, editable_fields=("title", "body"),
    ))
