"""P1-4: people reply to, hide and delete Instagram comments from NADIA (agents keep their own approval path).

Each action checks read-only and demo mode, the account's state and the comments permission, then calls Meta; the stored
row changes only after Meta confirms. A token Meta rejects marks the account for reconnection (only the grant that failed).
"""

from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError, ConflictError, NotFoundError, UnprocessableError
from app.models import InstagramComment, InstagramConnection, InstagramToken
from app.models.enums import IgConnectionStatus
from app.services.common import utcnow
from app.services.demo_policy import ensure_provider_writes_allowed, provider_writes

from .connections import client_for, mark_needs_reauth, still_current
from .crypto import TokenCipher, TokenDecryptError
from .provider import InstagramClient, ProviderError
from .sync import has_comments_scope

MAX_REPLY = 2200


class InstagramActionError(ApiError):
    STATUS = {"token_invalid": 409, "permission_denied": 403, "rate_limited": 429, "unavailable": 503, "not_found": 404,
              "invalid_request": 422, "bad_response": 502}

    def __init__(self, exc: ProviderError) -> None:
        super().__init__(exc.safe_message, details={"kind": exc.kind})
        self.status_code = self.STATUS.get(exc.kind, 502)
        self.code = "instagram_" + exc.kind


def get_comment(db: Session, comment_id: str) -> InstagramComment:
    comment = db.get(InstagramComment, comment_id)  # tenant-scoped session: another workspace's id is not found
    if comment is None:
        raise NotFoundError("Comment", comment_id)
    return comment


def _target(db: Session, comment: InstagramComment, operation: str) -> InstagramConnection:
    ensure_provider_writes_allowed(db, comment.workspace_id, operation)
    connection = db.get(InstagramConnection, comment.connection_id)
    if connection is None or connection.status != IgConnectionStatus.connected:
        raise ConflictError("The Instagram account is not connected. Reconnect it in Settings.", details={"reason": "connection_unavailable"})
    if not has_comments_scope(connection.granted_scopes):
        raise ConflictError(f"@{connection.username} was connected without the comments permission. Reconnect it with that permission.",
                            details={"reason": "scope_missing"})
    return connection


def _token(db: Session, cipher: TokenCipher, connection: InstagramConnection) -> str:
    row = db.get(InstagramToken, connection.id)
    if row is None or (row.expires_at is not None and row.expires_at <= utcnow()):
        raise ConflictError("The Instagram access token expired. Reconnect the account.", details={"reason": "token_expired"})
    try:
        return cipher.decrypt(row.ciphertext, row.key_version)
    except TokenDecryptError:
        raise ConflictError("The stored Instagram token cannot be read. Reconnect the account.", details={"reason": "token_unreadable"}) from None


def _call(db: Session, cipher: TokenCipher, client: InstagramClient, comment: InstagramComment, operation: str, fn):
    connection = _target(db, comment, operation)
    generation = connection.credential_generation or 0
    token = _token(db, cipher, connection)
    scoped = client_for(client, connection)
    try:
        with provider_writes(db, comment.workspace_id, operation):
            return connection, fn(scoped, token)
    except ProviderError as exc:
        if exc.kind == "token_invalid" and still_current(db, connection, generation):
            mark_needs_reauth(connection, "token_invalid", exc.safe_message)
            db.commit()
        raise InstagramActionError(exc) from None


def reply(db: Session, cipher: TokenCipher, client: InstagramClient, comment: InstagramComment, message: str) -> InstagramComment:
    text = message.strip()
    if not text or len(text) > MAX_REPLY:
        raise UnprocessableError(f"Write a reply of 1 to {MAX_REPLY} characters.", details={"field": "message"})
    if comment.parent_ig_comment_id:
        raise ConflictError("Instagram allows replies to top-level comments only.", details={"reason": "reply_to_reply"})
    connection, reply_id = _call(db, cipher, client, comment, "instagram.reply_to_comment",
                                 lambda c, token: c.reply_to_comment(token, comment.ig_comment_id, text))
    now = utcnow()
    row = InstagramComment(id=f"igcm_{secrets.token_hex(8)}", workspace_id=comment.workspace_id, connection_id=connection.id,
                           media_id=comment.media_id, ig_comment_id=reply_id, parent_ig_comment_id=comment.ig_comment_id, text=text,
                           username=connection.username, like_count=None, hidden=False, commented_at=now, first_seen_at=now, last_seen_at=now)
    db.add(row)
    db.flush()
    return row


def set_hidden(db: Session, cipher: TokenCipher, client: InstagramClient, comment: InstagramComment, hidden: bool) -> InstagramComment:
    _call(db, cipher, client, comment, "instagram.set_comment_hidden",
          lambda c, token: c.set_comment_hidden(token, comment.ig_comment_id, hidden))
    comment.hidden = hidden
    db.flush()
    return comment


def delete(db: Session, cipher: TokenCipher, client: InstagramClient, comment: InstagramComment) -> None:
    def _delete(c: InstagramClient, token: str) -> None:
        try:
            c.delete_comment(token, comment.ig_comment_id)
        except ProviderError as exc:
            if exc.kind != "not_found":  # already gone on Instagram: just record it
                raise

    _call(db, cipher, client, comment, "instagram.delete_comment", _delete)
    for reply_row in db.scalars(select(InstagramComment).where(InstagramComment.connection_id == comment.connection_id,
                                                               InstagramComment.parent_ig_comment_id == comment.ig_comment_id)):
        db.delete(reply_row)  # Instagram removes the replies with the comment
    db.delete(comment)
    db.flush()

