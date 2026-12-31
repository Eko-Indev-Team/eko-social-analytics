"""The website link as the first comment of a post (Facebook Page posts and Instagram posts).

A post asks for it when it is created (composer option, a repeating series, or the content_scheduler agent's setting).
NADIA records a ``PostFirstComment`` row and adds the comment once the post is live:

* Facebook: ``POST /<POST_ID>/comments`` as the Page (needs ``pages_manage_engagement``;
  developers.facebook.com/docs/graph-api/reference/object/comments/).
* Instagram: ``POST /<IG_MEDIA_ID>/comments`` as the account (needs ``instagram_manage_comments`` or
  ``instagram_business_manage_comments``; developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-media/comments).
  Links in Instagram comments are not clickable; the composer says so and suggests "link in bio".

A missing permission, a demonstration or read-only workspace, or a post that never went live is recorded as
``skipped`` with a clear reason: the post itself never fails because of its comment. Every outcome is audited. The
calendar job (``tick``) handles comments of scheduled posts once they publish. Neither call is verified against the
live Graph API yet.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.tenancy import bind_workspace
from app.models import FacebookPage, FacebookPost, InstagramConnection, InstagramPublication, PostFirstComment
from app.models.enums import IgConnectionStatus
from app.services.audit import record_activity
from app.services.common import utcnow
from app.services.demo_policy import integration_read_only, provider_writes, provider_writes_allowed

from .links import render, tracking_link

logger = logging.getLogger("nadia.post_calendar.first_comment")

FB_SCOPE = "pages_manage_engagement"
IG_SCOPES = frozenset({"instagram_business_manage_comments", "instagram_manage_comments"})
RETRY_EVERY = timedelta(minutes=5)
GIVE_UP_AFTER = timedelta(hours=24)  # a post still not live a day after its time: the comment is skipped
MAX_ATTEMPTS = 5
FB_MISSING = ("The Facebook Page was connected without the pages_manage_engagement permission, so NADIA cannot comment as "
              "the Page. Reconnect the Page with that permission.")
IG_MISSING = ("The Instagram account was connected without the comments permission (instagram_business_manage_comments), so "
              "NADIA cannot comment. Reconnect the account with that permission.")


def facebook_warning(page: FacebookPage | None) -> str | None:
    """Why the first comment cannot be added on this Page (None = it can)."""
    if page is None:
        return None
    return None if FB_SCOPE in set(page.granted_scopes or []) else FB_MISSING


def instagram_warning(connection: InstagramConnection | None) -> str | None:
    if connection is None:
        return None
    return None if IG_SCOPES & set(connection.granted_scopes or []) else IG_MISSING


def queue_facebook(db: Session, post: FacebookPost, message: str, member_id: str | None) -> PostFirstComment:
    row = db.scalar(select(PostFirstComment).where(PostFirstComment.facebook_post_id == post.id))
    if row is None:
        row = PostFirstComment(id=f"pfc_{secrets.token_hex(8)}", platform="facebook", facebook_post_id=post.id, message=message,
                               status="pending", due_at=post.scheduled_publish_time or utcnow(), attempts=0, created_by_member_id=member_id)
        db.add(row)
        db.flush()
    return row


def queue_instagram(db: Session, publication: InstagramPublication, message: str, member_id: str | None) -> PostFirstComment:
    row = db.scalar(select(PostFirstComment).where(PostFirstComment.instagram_publication_id == publication.id))
    if row is None:
        row = PostFirstComment(id=f"pfc_{secrets.token_hex(8)}", platform="instagram", instagram_publication_id=publication.id,
                               message=message, status="pending", due_at=publication.scheduled_at or utcnow(), attempts=0,
                               created_by_member_id=member_id)
        db.add(row)
        db.flush()
    return row


def attach_facebook(db: Session, settings: Settings, post: FacebookPost, text: str, member_id: str | None, client, cipher) -> str | None:
    """Ask for the first comment on a post just made; a post published now gets it right away. Returns a warning to show
    (missing permission, or why it could not be added), never raises for the comment."""
    page = db.get(FacebookPage, post.page_id)
    row = queue_facebook(db, post, text, member_id)
    warning = facebook_warning(page)
    if warning:
        _done(db, row, "skipped", code="missing_permission", message=warning)
        return warning
    if post.status == "published":
        try:
            with db.begin_nested():
                process_facebook(db, settings, row, client, cipher)
        except Exception as exc:  # noqa: BLE001 — the post is made; the job tries the comment again
            logger.warning("first comment not added inline id=%s error=%s", row.id, exc.__class__.__name__)
    return row.error_message if row.status in ("skipped", "failed") else None


def attach_instagram(db: Session, publication: InstagramPublication, text: str, member_id: str | None) -> str | None:
    """Ask for the first comment on an Instagram post; the calendar job adds it after NADIA publishes the post."""
    connection = db.get(InstagramConnection, publication.connection_id)
    row = queue_instagram(db, publication, text, member_id)
    warning = instagram_warning(connection)
    if warning:
        _done(db, row, "skipped", code="missing_permission", message=warning)
    return warning


# ------------------------------------------------------------------------------------------------ outcomes
def _audit(db: Session, row: PostFirstComment, title: str, summary: str, *, warn: bool) -> None:
    record_activity(
        db, workspace_id=row.workspace_id, category="content", kind="Publishing", kind_icon="add_comment" if not warn else "error",
        kind_tone="warning" if warn else "neutral", kind_icon_class="text-text-secondary", title=title, summary=summary, narrative=summary,
        target={"label": row.platform.title(), "to": "/calendar", "module": "Publishing"}, actor_id=row.created_by_member_id,
        payload={"type": "POST_FIRST_COMMENT_" + row.status.upper(), "first_comment_id": row.id, "platform": row.platform,
                 "facebook_post_id": row.facebook_post_id, "instagram_publication_id": row.instagram_publication_id,
                 "error_code": row.error_code},
    )


def _done(db: Session, row: PostFirstComment, status: str, *, code: str | None = None, message: str | None = None,
          comment_id: str | None = None) -> None:
    row.status = status
    row.error_code, row.error_message = code, message
    platform = row.platform.title()
    if status == "posted":
        row.comment_id, row.posted_at = comment_id, utcnow()
        _audit(db, row, f"{platform} Website Link Comment Added", f"NADIA added the website link as the first comment on a {platform} post.",
               warn=False)
    elif status == "skipped":
        _audit(db, row, f"{platform} Website Link Comment Skipped", f"The website link comment was not added: {message}", warn=True)
    else:
        _audit(db, row, f"{platform} Website Link Comment Failed", f"The website link comment could not be added: {message}", warn=True)


def _later(row: PostFirstComment, now: datetime, reason: str, *, give_up_from: datetime) -> bool:
    """Try again later; False when it is time to give up."""
    if now - give_up_from > GIVE_UP_AFTER:
        return False
    row.due_at = now + RETRY_EVERY
    row.error_code = reason
    return True


def _write_block(db: Session, workspace_id: str) -> str | None:
    if integration_read_only():
        return "NADIA is in read-only mode, so nothing is written to Meta."
    if not provider_writes_allowed(db, workspace_id):
        return "This is a demonstration workspace, so nothing is written to Meta."
    return None


def process_facebook(db: Session, settings: Settings, row: PostFirstComment, client, cipher, *, now: datetime | None = None) -> str:
    from app.services.facebook import connections as fb_conn
    from app.services.facebook import sync as fb_sync
    from app.services.facebook.provider import FacebookError
    from app.services.instagram.crypto import TokenDecryptError

    now = now or utcnow()
    post = db.get(FacebookPost, row.facebook_post_id)
    if post is None or post.status == "deleted":
        _done(db, row, "skipped", code="post_gone", message="The post was deleted before it went live.")
        return row.status
    due = post.scheduled_publish_time
    if post.status == "scheduled" and (due is None or due > now):
        row.due_at = due or now + RETRY_EVERY
        return row.status
    blocked = _write_block(db, row.workspace_id)
    if blocked:
        if not _later(row, now, "writes_off", give_up_from=due or row.created_at or now):
            _done(db, row, "skipped", code="writes_off", message=blocked)
        return row.status
    page = db.get(FacebookPage, post.page_id)
    if page is None or page.status not in fb_conn.ACTIVE_STATUSES:
        _done(db, row, "skipped", code="page_unavailable", message="The Facebook Page is disconnected or must be reconnected.")
        return row.status
    warning = facebook_warning(page)
    if warning:
        _done(db, row, "skipped", code="missing_permission", message=warning)
        return row.status
    try:
        token = fb_conn.page_token(cipher, page)
    except TokenDecryptError:
        _done(db, row, "skipped", code="page_unavailable", message="The Facebook Page needs to be reconnected.")
        return row.status
    if post.status == "scheduled" and post.media_kind != "video":
        # Its time has passed: ask Facebook whether it is live (is_published) instead of waiting for the next Page sync.
        try:
            fb_sync.apply_post(post, client.post(token, post.fb_post_id), now=now)
        except FacebookError:
            pass
        if post.status == "scheduled":
            if not _later(row, now, "not_live_yet", give_up_from=due or row.due_at):
                _done(db, row, "skipped", code="not_published", message="The post did not go live on Facebook.")
            return row.status
    text = render(row.message, tracking_link(settings.post_first_comment_url, "facebook", post.id))
    row.attempts = (row.attempts or 0) + 1
    try:
        with provider_writes(db, row.workspace_id, "facebook.create_comment"):
            comment_id = client.create_comment(token, post.fb_post_id, text)
    except FacebookError as exc:
        if exc.kind == "permission_denied":
            _done(db, row, "skipped", code="missing_permission", message=FB_MISSING)
        elif post.media_kind == "video" and exc.kind in ("invalid_request", "not_found") and _later(row, now, exc.kind, give_up_from=due or row.due_at):
            pass  # a scheduled video may not be live yet: Meta documents no "is it live" check for a video (not verified live)
        elif exc.kind in ("rate_limited", "unavailable", "bad_response") and row.attempts < MAX_ATTEMPTS:
            row.due_at = now + RETRY_EVERY * row.attempts
            row.error_code = exc.kind
        else:
            _done(db, row, "failed", code=exc.kind, message=exc.safe_message)
        return row.status
    _done(db, row, "posted", comment_id=comment_id)
    return row.status


def process_instagram(db: Session, settings: Settings, row: PostFirstComment, client, cipher, *, now: datetime | None = None) -> str:
    from app.services.instagram import publishing as ig_pub
    from app.services.instagram.connections import client_for
    from app.services.instagram.provider import ProviderError

    now = now or utcnow()
    pub = db.get(InstagramPublication, row.instagram_publication_id)
    if pub is None or pub.status in ("failed", "cancelled"):
        _done(db, row, "skipped", code="post_not_published", message="The post was not published, so there is nothing to comment on.")
        return row.status
    if pub.status != "published" or not pub.ig_media_id:
        if not _later(row, now, "not_live_yet", give_up_from=pub.scheduled_at or row.due_at):
            _done(db, row, "skipped", code="not_published", message="The post did not go live on Instagram.")
        return row.status
    blocked = _write_block(db, row.workspace_id)
    if blocked:
        if not _later(row, now, "writes_off", give_up_from=pub.published_at or row.due_at):
            _done(db, row, "skipped", code="writes_off", message=blocked)
        return row.status
    connection = db.get(InstagramConnection, pub.connection_id)
    if connection is None or connection.status != IgConnectionStatus.connected:
        _done(db, row, "skipped", code="account_unavailable", message="The Instagram account is disconnected or must be reconnected.")
        return row.status
    warning = instagram_warning(connection)
    if warning:
        _done(db, row, "skipped", code="missing_permission", message=warning)
        return row.status
    try:
        token = ig_pub._token(db, cipher, connection)
    except ig_pub._Stop as stop:
        _done(db, row, "skipped", code=stop.code, message=stop.message)
        return row.status
    text = render(row.message, tracking_link(settings.post_first_comment_url, "instagram", pub.id))
    row.attempts = (row.attempts or 0) + 1
    try:
        with provider_writes(db, row.workspace_id, "instagram.create_comment"):
            comment_id = client_for(client, connection).create_comment(token, pub.ig_media_id, text)
    except ProviderError as exc:
        if exc.kind == "permission_denied":
            _done(db, row, "skipped", code="missing_permission", message=IG_MISSING)
        elif exc.kind in ("rate_limited", "unavailable", "bad_response") and row.attempts < MAX_ATTEMPTS:
            row.due_at = now + RETRY_EVERY * row.attempts
            row.error_code = exc.kind
        else:
            _done(db, row, "failed", code=exc.kind, message=exc.safe_message)
        return row.status
    _done(db, row, "posted", comment_id=comment_id)
    return row.status


def process_due(session_factory, settings: Settings, *, facebook_client: Callable[[], object] | None,
                instagram_client: Callable[[], object] | None, cipher_factory: Callable[[], object], limit: int = 50) -> dict[str, int]:
    """Add every first comment whose post is due (called by the calendar job). One commit per comment."""
    counts = {"posted": 0, "skipped": 0, "failed": 0, "waiting": 0}
    with session_factory() as db:
        ids = list(db.scalars(select(PostFirstComment.id).where(PostFirstComment.status == "pending", PostFirstComment.due_at <= utcnow())
                              .order_by(PostFirstComment.due_at).limit(limit)))
    if not ids:
        return counts
    clients: dict[str, object] = {}
    cipher = None
    try:
        for comment_id in ids:
            with session_factory() as db:
                row = db.scalar(select(PostFirstComment).where(PostFirstComment.id == comment_id, PostFirstComment.status == "pending")
                                .with_for_update(skip_locked=True))
                if row is None:
                    continue
                bind_workspace(db, row.workspace_id)
                factory = facebook_client if row.platform == "facebook" else instagram_client
                if factory is None:  # that platform is not configured: leave it for later
                    row.due_at = utcnow() + RETRY_EVERY
                    db.commit()
                    counts["waiting"] += 1
                    continue
                if row.platform not in clients:
                    clients[row.platform] = factory()
                cipher = cipher or cipher_factory()
                try:
                    process = process_facebook if row.platform == "facebook" else process_instagram
                    status = process(db, settings, row, clients[row.platform], cipher)
                except Exception as exc:  # noqa: BLE001 — one bad row must not stop the others; class name only
                    db.rollback()
                    logger.error("first comment crashed id=%s error=%s", comment_id, exc.__class__.__name__)
                    continue
                db.commit()
                counts["waiting" if status == "pending" else status] += 1
    finally:
        for client in clients.values():
            close = getattr(client, "close", None)
            if close:
                close()
    return counts
