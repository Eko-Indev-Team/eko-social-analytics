"""Meta signed callbacks for the Facebook app (Kiosk_ad_maker): deauthorization and data deletion.

Both requests carry a ``signed_request`` (HMAC-SHA256 with the Facebook app secret) naming a ``user_id`` and no workspace.
NADIA matches that ID only against identities it recorded from Meta itself:

* legacy User flow: the app-scoped user ID of the person whose login produced the Page token (``facebook_pages.provider_user_id``);
* Facebook Login for Business: debug_token's ``user_id`` of the stored credential (``facebook_business_connections.provider_user_id``).

Whether Meta's signed callback for a Business Integration carries that same ID is NOT verified. An unmatched request is
answered with a pending receipt that says so; NADIA never guesses a Page, ad account or portfolio from the request.

Retention boundary (pending Eko legal approval, D-1): a deletion always removes the credentials and the identifiers that link
them to the person (mandatory classes, R1.2-7). The matched Pages' comments and posts / insights follow each affected
workspace's own policy (``audience_content``, ``platform_content``; absent ⇒ retain) and legal holds. Leads submitted to the
business are not the requesting person's data and are not covered. See app.services.privacy and docs/PRIVACY.md.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import FacebookPage, InstagramDataDeletionRequest
from app.models.facebook_business import FacebookBusinessConnection
from app.services.instagram.connections import parse_signed_request

from . import business

PROVIDER = "facebook"
ISSUED_SKEW = timedelta(minutes=5)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _verified(settings: Settings, signed_request: str | None) -> dict:
    secret = settings.facebook_app_secret.get_secret_value() if settings.facebook_app_secret else ""
    return parse_signed_request(signed_request, secret)


def _verified_user(settings: Settings, signed_request: str | None) -> str:
    return str(_verified(settings, signed_request)["user_id"])


def _issued_limit(data: dict):
    """Connections made after the request was issued (plus clock skew) are a new grant: a deletion request never removes
    them, so a replayed or delayed request cannot erase a later reconnection."""
    issued = data.get("issued_at")
    if isinstance(issued, bool) or not isinstance(issued, int | float) or issued <= 0:
        return None
    return datetime.fromtimestamp(issued, tz=UTC) + ISSUED_SKEW


def _matches(db: Session, user_id: str, *, not_after=None) -> tuple[list[FacebookBusinessConnection], list[FacebookPage]]:
    # Called without a bound workspace: Meta's request names none, so every workspace's matching rows are affected.
    from app.services.privacy.deletion import connected_not_after

    before = connected_not_after(not_after)
    rows = list(db.scalars(select(FacebookBusinessConnection).where(
        FacebookBusinessConnection.provider_user_id == user_id, before(FacebookBusinessConnection.credential_attempt_at))
        .with_for_update()))
    pages = list(db.scalars(select(FacebookPage).where(FacebookPage.provider_user_id == user_id, before(FacebookPage.connected_at))
                            .with_for_update()))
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
    """Delete the credentials and identifiers linked to the person (mandatory), then the linked Page content as each
    affected workspace's policy says (absent ⇒ retain); return a receipt (pending when nothing matched)."""
    from app.services.credentials import revocation
    from app.services.privacy import deletion

    data = _verified(settings, signed_request)
    user_id = str(data["user_id"])
    request_hash = deletion.request_digest(signed_request or "")
    revocation.lock_grant(db, revocation.grant_hash(settings.facebook_app_id, user_id))
    replay = deletion.replayed(db, request_hash)
    if replay is not None:
        return replay  # the same signed request again: nothing new is deleted
    rows, pages = _matches(db, user_id, not_after=_issued_limit(data))
    if not rows and not pages:
        earlier = deletion.previous(db, PROVIDER, _digest(user_id))
        if earlier is not None:
            return earlier  # a retried request after its records were removed (or one still unmatched)
        return deletion.new_receipt(db, PROVIDER, _digest(user_id), request_hash)
    receipt = deletion.new_receipt(db, PROVIDER, _digest(user_id), request_hash)
    return apply_deletion(db, settings, receipt, rows, pages)


def apply_deletion(db: Session, settings: Settings, receipt: InstagramDataDeletionRequest,
                   rows: list[FacebookBusinessConnection], pages: list[FacebookPage]) -> InstagramDataDeletionRequest:
    """Apply one deletion to matched rows (the callback, or ``privacy.reapply`` for a pending receipt)."""
    from app.services.privacy import deletion, policies
    from app.services.privacy.classes import CONFIGURABLE_NAMES

    outcome = deletion.Outcome()
    for workspace_id in sorted({r.workspace_id for r in rows} | {p.workspace_id for p in pages}):
        for name in CONFIGURABLE_NAMES:  # same order as purges and hold placement
            policies.take_class_lock(db, workspace_id, name, wait=True)
    for row in rows:
        business.disconnect_business(db, row.workspace_id)
        row.provider_user_id = None
        outcome.add(row.workspace_id, "provider_credentials", deleted=1)
        outcome.add(row.workspace_id, "provider_identity_links", deleted=1)
    for page in pages:
        _revoke_page(page, "data_deleted", "The Facebook account that connected this Page asked Meta to delete its data.")
        page.provider_user_id = None
        outcome.add(page.workspace_id, "provider_credentials", deleted=1)
        outcome.add(page.workspace_id, "provider_identity_links", deleted=1)
        _page_content(db, page, outcome)
    _retire_jobs(db, pages)
    return deletion.finish(receipt, outcome, len(rows) + len(pages))


def _page_content(db: Session, page: FacebookPage, outcome) -> None:
    """Configurable classes for one matched Page: comments (audience_content) and posts / daily insights (platform_content).

    Deleting a post cascades to its comments, so posts whose comments are kept stay too (reason ``dependency``)."""
    from sqlalchemy import delete, func

    from app.models import FacebookComment, FacebookPageDaily, FacebookPost
    from app.services.privacy import deletion

    ws = page.workspace_id
    comments_out, comments_reason = deletion.configurable_decision(db, ws, "audience_content", mandatory_for_provider=False)
    content_out, content_reason = deletion.configurable_decision(db, ws, "platform_content", mandatory_for_provider=False)
    plan = ((FacebookComment, "audience_content", comments_out, comments_reason),
            (FacebookPageDaily, "platform_content", content_out, content_reason),
            (FacebookPost, "platform_content", content_out and comments_out, content_reason if not content_out else "dependency"))
    for model, data_class, remove, reason in plan:
        scope = (model.workspace_id == ws, model.page_id == page.id)
        if remove:
            outcome.add(ws, data_class, deleted=db.execute(delete(model).where(*scope)).rowcount or 0)
        else:
            outcome.add(ws, data_class, retained=db.scalar(select(func.count()).select_from(model).where(*scope)) or 0, reason=reason)
