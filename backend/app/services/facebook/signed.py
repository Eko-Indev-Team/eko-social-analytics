"""Meta signed callbacks for the Facebook app (Kiosk_ad_maker): deauthorization and data deletion.

Both requests carry a ``signed_request`` (HMAC-SHA256 with the Facebook app secret) naming a ``user_id`` and no workspace.
NADIA matches that ID only against identities it recorded from Meta itself:

* legacy User flow: the app-scoped user ID of the person whose login produced the Page token (``facebook_pages.provider_user_id``);
* Facebook Login for Business: debug_token's ``user_id`` of the stored credential (``facebook_business_connections.provider_user_id``).

Whether Meta's signed callback for a Business Integration carries that same ID is NOT verified. An unmatched request is
answered with a pending receipt that says so; NADIA never guesses a Page, ad account or portfolio from the request.

Retention boundary (pending Eko legal approval): a deletion removes the credentials and the identifiers that link them to
the person. Workspace business records (Page posts and insights, Ads data and leads submitted to the business) are not the
requesting person's data and are kept; erasure of those follows the workspace's own disconnect and retention process.
"""

from __future__ import annotations

import hashlib
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import FacebookPage, InstagramDataDeletionRequest
from app.models.facebook_business import FacebookBusinessConnection
from app.services.common import utcnow
from app.services.instagram.connections import parse_signed_request

from . import business

PROVIDER = "facebook"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _verified_user(settings: Settings, signed_request: str | None) -> str:
    secret = settings.facebook_app_secret.get_secret_value() if settings.facebook_app_secret else ""
    return str(parse_signed_request(signed_request, secret)["user_id"])


def _matches(db: Session, user_id: str) -> tuple[list[FacebookBusinessConnection], list[FacebookPage]]:
    # Called without a bound workspace: Meta's request names none, so every workspace's matching rows are affected.
    rows = list(db.scalars(select(FacebookBusinessConnection).where(FacebookBusinessConnection.provider_user_id == user_id)
                           .with_for_update()))
    pages = list(db.scalars(select(FacebookPage).where(FacebookPage.provider_user_id == user_id).with_for_update()))
    return rows, pages


def _revoke_page(page: FacebookPage, code: str, message: str) -> None:
    page.token_ciphertext = page.token_key_version = None
    page.credential_generation = (page.credential_generation or 0) + 1
    if page.status != "disconnected":
        page.status = "expired"
        page.last_error_code, page.last_error = code, message
    if page.webhook_status in ("subscribed", "resubscribe_required"):
        page.webhook_status = "resubscribe_required"


def _retire_jobs(db: Session, pages: list[FacebookPage]) -> None:
    """Queued syncs of revoked Page tokens end without running (a running one is fenced by the credential generation)."""
    from . import jobs

    if pages:
        db.flush()
        jobs.retire_stale(db, [page.id for page in pages])


def handle_deauthorize(db: Session, settings: Settings, signed_request: str | None) -> int:
    """The person removed the app: every credential issued through them stops working now; data is kept."""
    from app.services.credentials import revocation

    user_id = _verified_user(settings, signed_request)
    revocation.lock_grant(db, revocation.grant_hash(settings.facebook_app_id, user_id))
    rows, pages = _matches(db, user_id)
    for row in rows:
        business.mark_expired(db, row)
        revocation.deauthorized(db, settings, user_id, "facebook_business", row)
    for page in pages:
        _revoke_page(page, "app_removed", "NADIA was removed from the Facebook account that connected this Page. Reconnect to resume.")
        revocation.deauthorized(db, settings, user_id, "facebook_page", page)
    _retire_jobs(db, pages)
    return len(rows) + len(pages)


def handle_data_deletion(db: Session, settings: Settings, signed_request: str | None) -> InstagramDataDeletionRequest:
    """Delete the credentials and identifiers linked to the person; return a receipt (pending when nothing matched)."""
    from app.services.credentials import revocation

    user_id = _verified_user(settings, signed_request)
    revocation.lock_grant(db, revocation.grant_hash(settings.facebook_app_id, user_id))
    rows, pages = _matches(db, user_id)
    if not rows and not pages:
        previous = db.scalar(select(InstagramDataDeletionRequest).where(
            InstagramDataDeletionRequest.provider == PROVIDER, InstagramDataDeletionRequest.provider_user_hash == _digest(user_id),
            InstagramDataDeletionRequest.completed_at.is_not(None),
        ).order_by(InstagramDataDeletionRequest.completed_at.desc()).limit(1))
        if previous is not None:
            return previous  # a retried request after its records were removed
    for row in rows:
        business.disconnect_business(db, row.workspace_id)
        row.provider_user_id = None
    for page in pages:
        _revoke_page(page, "data_deleted", "The Facebook account that connected this Page asked Meta to delete its data.")
        page.provider_user_id = None
    _retire_jobs(db, pages)
    now = utcnow()
    receipt = InstagramDataDeletionRequest(confirmation_code=secrets.token_hex(12), provider_user_hash=_digest(user_id),
                                           requested_at=now, completed_at=now if rows or pages else None,
                                           connections_affected=len(rows) + len(pages), provider=PROVIDER)
    db.add(receipt)
    return receipt
