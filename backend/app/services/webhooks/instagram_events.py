"""Instagram app webhook handlers (``/webhooks/instagram``; object ``instagram``).

Works with Instagram API with Instagram Login (no Facebook Page link needed) and with Unified login: ``entry.id`` is
the Instagram professional account id, which NADIA stores as ``instagram_connections.ig_user_id``. Only accounts
connected in NADIA (and not disconnected) are processed; any other id is ignored.

``comments`` / ``live_comments`` — stored in ``instagram_comments`` when the media is already synced (Comments
Intelligence reads that table); for media NADIA has not stored yet, a normal background sync is queued (trigger
``webhook``, deduplicated with any queued sync). Accounts that need reconnection are skipped, so a revoked token never
causes repeated calls. Nothing is replied to automatically.

``messages`` and other messaging events — matched to the account; with MESSAGING_ENABLED off they are only recorded
(``messaging_not_enabled``) and no text is stored. With it on, ``messages`` are fetched by id and stored in the inbox
(``messaging_events``); the webhook log itself never holds message text. Reach, views, impressions, watch time and audience
metrics are not delivered by webhooks: the scheduled Insights sync keeps providing them.
"""

from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.services.demo_policy import DemoWorkspaceRefused
from app.agents import events as agent_events
from app.core.errors import ConflictError
from app.core.tenancy import bind_workspace
from app.models import InstagramComment, InstagramConnection, InstagramMedia
from app.models.enums import IgConnectionStatus
from app.services.common import utcnow
from app.services.instagram import jobs as ig_jobs

from .processing import Context, Outcome


def _connections(ctx: Context) -> list[InstagramConnection]:
    if not ctx.event.account_id:
        return []
    return list(ctx.db.scalars(select(InstagramConnection).where(
        InstagramConnection.ig_user_id == ctx.event.account_id, InstagramConnection.status != IgConnectionStatus.disconnected)))


def _request_sync(ctx: Context, connection: InstagramConnection) -> str:
    if not ctx.settings.instagram_enabled:
        return "sync_on_schedule"
    try:
        result = ig_jobs.enqueue(ctx.db, ctx.settings, connection, trigger="webhook", member_id=None)
    except DemoWorkspaceRefused:
        return "demo_workspace"  # recorded; no Meta call for a demonstration workspace
    except ConflictError:
        return "connection_needs_reauth"
    ctx.db.flush()
    if result.created:
        ctx.after_commit.append((result.job.id, 0.0))  # sent once the job row is committed
    return "sync_requested" if result.created else "sync_pending"


def handle_comment(ctx: Context) -> Outcome:
    value = ctx.event.payload or {}
    comment_id = value.get("id")
    media_id = (value.get("media") or {}).get("id") if isinstance(value.get("media"), dict) else None
    if not comment_id or not media_id:
        return Outcome("ignored", "malformed_event")
    connections = _connections(ctx)
    if not connections:
        return Outcome("ignored", "unknown_account")
    codes: list[str] = []
    for connection in connections:
        bind_workspace(ctx.db, connection.workspace_id)
        if connection.status == IgConnectionStatus.needs_reauth:
            codes.append("connection_needs_reauth")
            continue
        media = ctx.db.scalar(select(InstagramMedia).where(InstagramMedia.connection_id == connection.id, InstagramMedia.ig_media_id == str(media_id)))
        if media is None:
            codes.append(_request_sync(ctx, connection))
            continue
        exists = ctx.db.scalar(select(InstagramComment.id).where(InstagramComment.connection_id == connection.id,
                                                                 InstagramComment.ig_comment_id == str(comment_id)))
        now = utcnow()
        author = value.get("from") if isinstance(value.get("from"), dict) else {}
        values = {"media_id": media.id, "parent_ig_comment_id": value.get("parent_id"), "last_seen_at": now}
        if "text" in value:
            values["text"] = value.get("text")
        if author.get("username"):
            values["username"] = str(author["username"])[:64]
        ctx.db.execute(insert(InstagramComment).values(
            id=f"igcm_{secrets.token_hex(8)}", workspace_id=connection.workspace_id, connection_id=connection.id,
            ig_comment_id=str(comment_id), first_seen_at=now, **values,
        ).on_conflict_do_update(index_elements=["connection_id", "ig_comment_id"], set_=values))
        if exists is None and not author.get("is_self"):
            agent_events.emit("instagram_comment.created", str(comment_id), workspace_id=connection.workspace_id)
        codes.append("comment_saved")
    status = "ignored" if all(c == "connection_needs_reauth" for c in codes) else "processed"
    return Outcome(status, codes[0], connections[0].workspace_id)


def handle_messaging(ctx: Context) -> Outcome:
    from .messaging_events import handle_instagram_message

    return handle_instagram_message(ctx)


def handle_mentions(ctx: Context) -> Outcome:
    """Facebook-login setups only (Instagram Login folds mentions into ``comments``): refresh through a normal sync."""
    connections = _connections(ctx)
    if not connections:
        return Outcome("ignored", "unknown_account")
    codes = []
    for connection in connections:
        bind_workspace(ctx.db, connection.workspace_id)
        codes.append(_request_sync(ctx, connection))
    return Outcome("processed", codes[0], connections[0].workspace_id)


HANDLERS = {
    ("instagram", "instagram", "comments"): handle_comment,
    ("instagram", "instagram", "live_comments"): handle_comment,
    ("instagram", "instagram", "mentions"): handle_mentions,
    ("instagram", "instagram", "messages"): handle_messaging,
    **{("instagram", "instagram", f"messaging_{kind}"): handle_messaging
       for kind in ("reaction", "read", "postback", "referral", "optin", "message_edit", "other")},
}
