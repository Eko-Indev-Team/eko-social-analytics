"""Re-apply deletion receipts: pending ones (hourly) and, after a database restore, completed ones (operator command).

Matching is by hash only: the identity columns NADIA stored from Meta are hashed and compared with the receipt's
``provider_user_hash``. A receipt is only ever applied to connections that existed when the request arrived
(connection time unknown or not after ``requested_at``): a grant given after a deletion request is a new grant, and a
pending receipt never erases it. Facebook business connections record their connection time in
``credential_attempt_at``.

Operator use after restoring a backup (docs/PRIVACY.md §9), before the application is reopened:

    python -m app.services.privacy.reapply --include-completed

The command prints counts only.
"""

from __future__ import annotations

import argparse
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import FacebookPage, InstagramConnection, InstagramDataDeletionRequest
from app.models.facebook_business import FacebookBusinessConnection
from app.services.common import utcnow

from . import classes, deletion

logger = logging.getLogger("nadia.privacy")
MAX_PER_RUN = 50


def _facebook(db: Session, receipt: InstagramDataDeletionRequest):
    limit = deletion.connected_not_after(receipt.requested_at)
    rows = [r for r in db.scalars(select(FacebookBusinessConnection).where(
        FacebookBusinessConnection.provider_user_id.is_not(None), limit(FacebookBusinessConnection.credential_attempt_at)))
        if deletion.digest(r.provider_user_id) == receipt.provider_user_hash]
    pages = [p for p in db.scalars(select(FacebookPage).where(FacebookPage.provider_user_id.is_not(None), limit(FacebookPage.connected_at)))
             if deletion.digest(p.provider_user_id) == receipt.provider_user_hash]
    return rows, pages


def _instagram(db: Session, receipt: InstagramDataDeletionRequest):
    limit = deletion.connected_not_after(receipt.requested_at)
    found = []
    for c in db.scalars(select(InstagramConnection).where(limit(InstagramConnection.connected_at),
                                                          InstagramConnection.status != "disconnected")):
        values = {c.app_scoped_user_id, c.ig_user_id, c.provider_user_id} - {None}
        if any(deletion.digest(v) == receipt.provider_user_hash for v in values):
            found.append(c)
    return found


def _merge(receipt: InstagramDataDeletionRequest, before: dict, before_ws: dict) -> None:
    """Add a re-application's counts to a receipt that was already completed (post-restore), keeping its history."""
    total, per_ws = receipt.outcome or {}, receipt.workspace_outcomes or {}
    for name, entry in (before or {}).items():
        if name in total:
            for key in ("deleted", "anonymised", "retained"):
                total[name][key] = total[name].get(key, 0) + entry.get(key, 0)
            total[name]["reasons"] = sorted(set(total[name].get("reasons", [])) | set(entry.get("reasons", [])))
    receipt.outcome = total
    receipt.workspace_outcomes = {**(before_ws or {}), **per_ws}
    retained = any(total.get(n, {}).get("retained") for n in classes.CONFIGURABLE_NAMES)
    receipt.state = "partially_retained" if retained else "completed"


def apply_one(db: Session, settings: Settings, receipt: InstagramDataDeletionRequest) -> bool:
    """Apply one receipt to what matches now. Returns whether anything matched. The caller commits."""
    from app.services.credentials import revocation

    was_open = deletion.state_of(receipt) in ("pending", "failed")
    before, before_ws, connections_before = receipt.outcome, receipt.workspace_outcomes, receipt.connections_affected or 0
    if receipt.provider == "facebook":
        from app.services.facebook import signed

        rows, pages = _facebook(db, receipt)
        if not rows and not pages:
            return False
        for user_id in sorted({r.provider_user_id for r in rows} | {p.provider_user_id for p in pages}):
            revocation.lock_grant(db, revocation.grant_hash(settings.facebook_app_id, user_id))
        rows, pages = _facebook(db, receipt)  # re-read under the grant lock
        signed.apply_deletion(db, settings, receipt, rows, pages)
    else:
        from app.services.instagram import connections as ig

        found = _instagram(db, receipt)
        if not found:
            return False
        for c in found:
            for value in sorted({c.app_scoped_user_id, c.ig_user_id, c.provider_user_id} - {None}):
                if deletion.digest(value) == receipt.provider_user_hash:
                    revocation.lock_grant(db, deletion.digest(f"instagram_user:{settings.instagram_app_id}:{value}"))
        found = _instagram(db, receipt)
        if not found:
            return False
        ig.apply_deletion(db, receipt, found)
    if not was_open:
        _merge(receipt, before, before_ws)
        receipt.connections_affected = connections_before + (receipt.connections_affected or 0)
    receipt.updated_at = utcnow()
    return True


def run(session_factory, settings: Settings, *, include_completed: bool = False, limit: int = MAX_PER_RUN) -> dict[str, int]:
    states = ("pending", "failed") + (("completed", "partially_retained") if include_completed else ())
    with session_factory() as db:
        codes = list(db.scalars(select(InstagramDataDeletionRequest.confirmation_code).where(
            (InstagramDataDeletionRequest.state.in_(states)) | (InstagramDataDeletionRequest.state.is_(None)))
            .order_by(InstagramDataDeletionRequest.last_checked_at.asc().nulls_first(),  # PRIV-1: rotate the backlog
                      InstagramDataDeletionRequest.requested_at).limit(limit)))
    summary = {"checked": 0, "applied": 0, "failed": 0}
    for code in codes:
        with session_factory() as db:
            receipt = db.get(InstagramDataDeletionRequest, code, with_for_update=True)
            if receipt is None or deletion.state_of(receipt) not in states:
                continue
            summary["checked"] += 1
            try:
                receipt.last_checked_at = utcnow()
                if apply_one(db, settings, receipt):
                    summary["applied"] += 1
                db.commit()
            except Exception as exc:  # noqa: BLE001 — recorded on the receipt; the others carry on
                db.rollback()
                logger.warning("deletion receipt re-application failed: %s", exc.__class__.__name__)
                failed = db.get(InstagramDataDeletionRequest, code)
                if failed is not None:
                    failed.last_checked_at = utcnow()
                    if deletion.state_of(failed) == "pending":
                        failed.state, failed.updated_at = "failed", utcnow()
                    db.commit()
                summary["failed"] += 1
    return summary


def main(argv: list[str] | None = None) -> int:
    from app.core.config import get_settings
    from app.core.database import build_engine, build_session_factory

    parser = argparse.ArgumentParser(description="Re-apply data-deletion receipts (counts only are printed).")
    parser.add_argument("--include-completed", action="store_true", help="also re-apply completed receipts (after a restore)")
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args(argv)
    settings = get_settings()
    print(run(build_session_factory(build_engine(settings)), settings, include_completed=args.include_completed, limit=max(1, args.limit)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
