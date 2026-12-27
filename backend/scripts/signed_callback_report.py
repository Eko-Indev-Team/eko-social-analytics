"""X-11: read-only report of the signed Meta callbacks NADIA recorded since a given time (no changes, prints no identifiers).

AC-X-11 asks for the recorded result of one Meta App Dashboard test request per app. On staging, after the operator sends
the Dashboard's deauthorize or data-deletion test request, this report shows what NADIA did with it:

* data deletion: one receipt per request with its state; ``matched`` when it affected connections NADIA had recorded for
  that Meta user, ``unmatched`` when none matched (a pending receipt, never a guessed deletion);
* deauthorization: one confirmed revocation per matched connection. An unmatched deauthorization changes nothing and so
  leaves no row: if a test request was sent and nothing appears, the user ID did not match a stored identity.

It never prints confirmation codes, user hashes, workspace IDs or connection labels, and it never commits. It is not live
verification by itself: the operator records the date, app, test user and outcome in docs/META_LIVE_VERIFICATION_CHECKLIST.md.

Usage (from backend/): ``python -m scripts.signed_callback_report --since 2026-12-20T10:00:00Z [--env-file FILE]``.
Locally, always pass ``--env-file`` with synthetic values: without it Settings reads backend/.env.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models import InstagramDataDeletionRequest
from app.models.credentials import CredentialRevocation

KINDS = {"facebook_business": "facebook", "facebook_page": "facebook", "instagram": "instagram"}


def report(db: Session, since: datetime, provider: str | None = None) -> list[str]:
    """Lines describing each signed callback recorded since ``since`` (read-only)."""
    lines: list[str] = []
    receipts = db.scalars(select(InstagramDataDeletionRequest).where(InstagramDataDeletionRequest.requested_at >= since)
                          .order_by(InstagramDataDeletionRequest.requested_at)).all()
    for r in receipts:
        app = r.provider or "instagram"
        if provider and app != provider:
            continue
        matched = "matched" if (r.connections_affected or 0) > 0 else "unmatched"
        lines.append(f"data_deletion  app={app:<9} at={r.requested_at.isoformat()} state={r.state or 'legacy'} "
                     f"{matched} connections={r.connections_affected or 0}")
    revocations = db.scalars(select(CredentialRevocation).where(CredentialRevocation.reason == "deauthorization_callback",
                                                                CredentialRevocation.created_at >= since)
                             .order_by(CredentialRevocation.created_at)).all()
    for v in revocations:
        app = KINDS.get(v.connection_kind, v.connection_kind)
        if provider and app != provider:
            continue
        lines.append(f"deauthorize    app={app:<9} at={v.created_at.isoformat()} state={v.state} matched "
                     f"kind={v.connection_kind} contract={v.contract}")
    if not lines:
        lines.append("none           no signed callback recorded in this period (an unmatched deauthorization leaves no row)")
    return lines


def _since(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def main(argv: list[str] | None = None) -> int:
    from app.core.config import Settings
    from app.core.database import build_engine, build_session_factory

    parser = argparse.ArgumentParser(description="Signed Meta callbacks recorded since a time (read-only, no identifiers)")
    parser.add_argument("--since", required=True, type=_since, help="ISO time, e.g. 2026-12-20T10:00:00Z")
    parser.add_argument("--provider", choices=("facebook", "instagram"))
    parser.add_argument("--env-file", help="read this file instead of backend/.env (process environment still applies)")
    args = parser.parse_args(argv if argv is not None else [])
    try:
        settings = Settings(_env_file=args.env_file) if args.env_file else Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        for error in exc.errors(include_input=False, include_url=False):
            print(f"FAIL settings refused: {'.'.join(str(p) for p in error['loc']).upper()}: {error['msg']}")
        return 2
    factory = build_session_factory(build_engine(settings))
    with factory() as db:
        try:
            lines = report(db, args.since, args.provider)
        except OperationalError:
            print("FAIL the database could not be reached (check DATABASE_URL); nothing was read")  # no URL: it holds a password
            return 1
        finally:
            db.rollback()
    for line in lines:
        print(line)
    print("Report only; record the Dashboard test result in docs/META_LIVE_VERIFICATION_CHECKLIST.md (AC-X-11).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
