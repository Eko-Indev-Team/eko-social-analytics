"""Forgot-password flow.

* ``request_reset``: always answers the same way. When the account exists (and is active), a 256-bit random token is
  created, only its SHA-256 is stored, it expires after PASSWORD_RESET_TTL_MINUTES (30) and earlier unused tokens of
  that user are deleted. Rate-limited per email and per IP.
* ``reset_password``: checks the token (unknown / used / expired all look the same), applies the normal password
  policy, marks the token used (atomically, so it works once), sets the password and revokes every session.
  The user is NOT signed in; they sign in again with the new password.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError, UnprocessableError
from app.core.security import RateLimiter, hash_password, new_token, password_problems, token_digest
from app.models import PasswordResetToken, TeamMember, User

from . import auth as svc
from .common import utcnow

FORGOT_MESSAGE = "If an account exists for that email, we've sent a link to reset the password. It expires in 30 minutes."
RESET_MESSAGE = "Your password was changed. Sign in with your new password."
INVALID_TOKEN = "This reset link is invalid or has expired. Request a new one."


class ResetTokenInvalidError(ApiError):
    status_code = 400
    code = "reset_token_invalid"


@dataclass
class ResetRequest:
    """What the route needs to send the email (None fields = nothing to send)."""

    email: str | None = None
    link: str | None = None
    user: User | None = None


def _hit(limiter: RateLimiter, key: str, limit: int, window: int) -> None:
    allowed, retry = limiter.hit(key, limit=limit, window_seconds=window)
    if not allowed:
        raise svc.RateLimitedError(retry)


def reset_link(settings: Settings, token: str) -> str:
    return f"{settings.frontend_url.rstrip('/')}/reset-password?{urlencode({'token': token})}"


def request_reset(db: Session, settings: Settings, limiter: RateLimiter, *, email: str, ip: str | None) -> ResetRequest:
    svc.ensure_rate_limit_ok(limiter, settings, ip)
    _hit(limiter, f"pwreset-ip:{ip}", settings.password_reset_per_ip_per_hour, 3600)
    email_key = email.strip().lower()
    _hit(limiter, f"pwreset-email:{email_key}", settings.password_reset_per_email_per_hour, 3600)
    if not settings.email_domain_allowed(email_key):
        return ResetRequest()
    user = svc.find_user_by_email(db, email_key)
    if user is None or not user.is_active:
        return ResetRequest()
    now = utcnow()
    # Earlier links stop working as soon as a new one is requested (also clears used / expired rows).
    db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
    token = new_token()
    db.add(PasswordResetToken(id=f"prt_{secrets.token_hex(8)}", user_id=user.id, token_hash=token_digest(token), created_at=now,
                              expires_at=now + timedelta(minutes=settings.password_reset_ttl_minutes), requested_ip=(ip or "")[:64] or None))
    db.flush()
    return ResetRequest(email=user.email, link=reset_link(settings, token), user=user)


def _valid_token(db: Session, token: str) -> PasswordResetToken | None:
    row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token_digest(token)))
    if row is None or row.used_at is not None or utcnow() >= row.expires_at:
        return None
    return row


def check_token(db: Session, settings: Settings, limiter: RateLimiter, *, token: str, ip: str | None) -> bool:
    svc.ensure_rate_limit_ok(limiter, settings, ip)
    row = _valid_token(db, token)
    if row is None:
        return False
    user = db.get(User, row.user_id)
    return bool(user and user.is_active)


def reset_password(db: Session, settings: Settings, limiter: RateLimiter, *, token: str, new_password: str, ip: str | None) -> tuple[User, int]:
    """Returns (user, revoked session count). Raises ResetTokenInvalidError / UnprocessableError."""
    svc.ensure_rate_limit_ok(limiter, settings, ip)
    row = _valid_token(db, token)
    user = db.get(User, row.user_id) if row else None
    if row is None or user is None or not user.is_active:
        raise ResetTokenInvalidError(INVALID_TOKEN)
    # Policy first, so a rejected password does not burn the link.
    problems = password_problems(new_password, min_length=settings.min_password_length, email=user.email, name=user.name)
    if problems:
        raise UnprocessableError(problems[0], details={"field": "newPassword", "problems": problems})
    password_hash = hash_password(new_password)
    now = utcnow()
    claimed = db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.id == row.id, PasswordResetToken.used_at.is_(None), PasswordResetToken.expires_at > now)
        .values(used_at=now)
        .returning(PasswordResetToken.id)
    ).first()
    if claimed is None:  # used concurrently
        raise ResetTokenInvalidError(INVALID_TOKEN)
    user.password_hash, user.password_changed_at = password_hash, now
    db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id, PasswordResetToken.id != row.id))
    revoked = svc.revoke_sessions(db, user_id=user.id, reason="password_reset")
    return user, revoked


def audit_workspaces(db: Session, user_id: str) -> list[TeamMember]:
    """Active memberships of a user (where security events about the account are recorded)."""
    return list(db.scalars(select(TeamMember).where(TeamMember.user_id == user_id, TeamMember.status == "active")))
