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
(``messaging_events``); the webhook log itself never holds message text. Separately (phase 3): while the DM Responder
agent is on, it is woken (``processing.saved_direct_message``) and reads the one stored copy: the inbox's when
MESSAGING_ENABLED is on, else the minimal copy intake keeps for it (answered ``dm_saved``). Reach, views, impressions, watch time and audience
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
from app.models import InstagramComment, InstagramConnection, InstagramMedia, InstagramMention, InstagramToken
from app.models.enums import IgConnectionStatus
from app.services.common import utcnow
from app.services.instagram import jobs as ig_jobs
from app.services.instagram.crypto import TokenCipher, TokenDecryptError
from app.services.instagram.provider import InstagramClient, ProviderError

from .processing import Context, Outcome, PermanentFailure, RetryLater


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
            agent_events.emit("instagram_comment.created", str(comment_id), workspace_id=connection.workspace_id, db=ctx.db)
        codes.append("comment_saved")
    status = "ignored" if all(c == "connection_needs_reauth" for c in codes) else "processed"
    return Outcome(status, codes[0], connections[0].workspace_id)


def handle_messaging(ctx: Context) -> Outcome:
    from .messaging_events import handle_instagram_message
    from .processing import saved_direct_message

    # The inbox (P1-1, off by default) stores the message when MESSAGING_ENABLED is on; then the DM Responder is woken
    # from wherever the one copy is (the inbox, or intake's direct_messages copy when the inbox is off).
    outcome = handle_instagram_message(ctx)
    saved = saved_direct_message(ctx) if _connections(ctx) and ctx.event.field == "messages" else None
    return saved if saved is not None and outcome.status == "ignored" else outcome


def handle_mentions(ctx: Context) -> Outcome:
    """Fetch media/comment references named by the event and store one tenant-scoped row per mention."""
    connections = _connections(ctx)
    if not connections:
        return Outcome("ignored", "unknown_account")
    value = ctx.event.payload or {}
    media_id = str(value.get("media_id") or "")
    comment_id = str(value.get("comment_id") or "")
    if not media_id:
        return Outcome("ignored", "malformed_event")
    codes: list[str] = []
    for connection in connections:
        bind_workspace(ctx.db, connection.workspace_id)
        if connection.status != IgConnectionStatus.connected:
            codes.append("connection_needs_reauth")
            continue
        if not {"instagram_business_manage_comments", "instagram_manage_comments"} & set(connection.granted_scopes or []):
            codes.append("permission_missing")
            continue
        token_row = ctx.db.get(InstagramToken, connection.id)
        try:
            if token_row is None:
                raise TokenDecryptError("no token")
            cipher = (ctx.clients.get("cipher") or (lambda: TokenCipher.from_settings(ctx.settings)))()
            token = cipher.decrypt(token_row.ciphertext, token_row.key_version)
        except Exception:  # noqa: BLE001 — missing or unreadable credentials require reconnect
            raise PermanentFailure("token_missing", "The Instagram token could not be read; reconnect the account.") from None
        factory = ctx.clients.get("instagram")
        client = factory(ctx.settings) if factory else InstagramClient(ctx.settings)
        try:
            client.use_flow(connection.auth_mode)
            media = client.mentioned_media(token, connection.ig_user_id, media_id)
            comment = client.mentioned_comment(token, connection.ig_user_id, comment_id) if comment_id else None
        except ProviderError as exc:
            if exc.kind == "token_invalid":
                raise PermanentFailure("token_expired", "Meta rejected the Instagram token; reconnect the account.") from None
            if exc.kind == "permission_denied":
                raise PermanentFailure("permission_denied", "The Instagram account cannot read mention details.") from None
            if exc.kind in ("rate_limited", "unavailable", "bad_response"):
                raise RetryLater("provider_unavailable", exc.safe_message, retry_after=exc.retry_after) from None
            codes.append("mention_unavailable")
            continue
        finally:
            client.close()
        mentioned_at = _mention_time((comment or media).get("timestamp"))
        mention_key = f"comment:{comment_id}" if comment_id else f"caption:{media_id}"
        values = {"workspace_id": connection.workspace_id, "connection_id": connection.id, "mention_key": mention_key,
                  "kind": "comment" if comment else "caption", "ig_media_id": media_id,
                  "ig_comment_id": comment_id or None, "media_type": media.get("media_type"),
                  "caption": media.get("caption"), "comment_text": comment.get("text") if comment else None,
                  "permalink": media.get("permalink"), "mentioned_at": mentioned_at}
        ctx.db.execute(insert(InstagramMention).values(id=f"igm_{secrets.token_hex(8)}", **values)
                       .on_conflict_do_update(index_elements=["connection_id", "mention_key"],
                                              set_={k: v for k, v in values.items() if k not in ("workspace_id", "connection_id", "mention_key")}))
        codes.append("mention_saved")
    ctx.db.flush()
    if "mention_saved" in codes:
        return Outcome("processed", "mention_saved", connections[0].workspace_id)
    return Outcome("ignored", codes[0] if codes else "unknown_account", connections[0].workspace_id)


def _mention_time(value: object):
    if not isinstance(value, str):
        return None
    from datetime import datetime

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.utcoffset() is not None else parsed.replace(tzinfo=utcnow().tzinfo)
    except ValueError:
        return None


HANDLERS = {
    ("instagram", "instagram", "comments"): handle_comment,
    ("instagram", "instagram", "live_comments"): handle_comment,
    ("instagram", "instagram", "mentions"): handle_mentions,
    ("instagram", "instagram", "messages"): handle_messaging,
    **{("instagram", "instagram", f"messaging_{kind}"): handle_messaging
       for kind in ("reaction", "read", "postback", "referral", "optin", "message_edit", "other")},
}
