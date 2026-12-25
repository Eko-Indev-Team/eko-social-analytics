"""Create (or reset) the Owner account of a workspace - admin-provisioned onboarding.

First-time setup on a server (fresh production database - migrations only, never demo data):

    docker compose exec api python -m scripts.create_owner --email you@eko.co.in --create-workspace "Eko India"

That creates a real, empty workspace (id ``ws-eko-india`` unless ``--workspace`` says otherwise; timezone Asia/Kolkata,
currency INR, reporting period = the current month, baseline = the previous month) and its Owner account.
Re-running it later only resets that Owner's password - an existing workspace is never changed.

Development database (seeded with ``python -m scripts.seed_demo_data``; the workspace already exists):

    python -m scripts.create_owner --email owner@eko.co.in --name "Mansi Kanchan"
    python -m scripts.create_owner --email workspace.owner@eko.co.in --member usr-mansi     # link the seeded owner

The password is read from a hidden prompt (or the NADIA_OWNER_PASSWORD environment variable for
automation). It is never accepted as a command-line argument, printed or logged.
Everyone else joins through invitations created in Settings -> Workspace & Team.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory
from app.core.errors import ApiError
from app.core.names import name_from_email
from app.models import Workspace
from app.services.auth import provision_owner


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default=None, help="display name (defaults to the linked member's name)")
    parser.add_argument("--workspace", default="ws-eko-india", help="workspace id (default: ws-eko-india)")
    parser.add_argument("--create-workspace", metavar="NAME", default=None,
                        help="if the workspace id does not exist yet, create it as a real, empty workspace with this display name")
    parser.add_argument("--member", default=None, help="existing team_members.id to link (default: the workspace's Owner member)")
    parser.add_argument("--platform-admin", action="store_true", help="also mark the account as a NADIA platform administrator")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.email_domain_allowed(args.email):
        from app.services.auth import domain_message

        print(domain_message(settings, "sign in") + " Use an allowed address or change ALLOWED_EMAIL_DOMAINS.", file=sys.stderr)
        return 1
    password = os.environ.get("NADIA_OWNER_PASSWORD")
    if not password:
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Repeat password: "):
            print("Passwords do not match.", file=sys.stderr)
            return 1

    factory = build_session_factory(build_engine(settings))
    try:
        with factory() as db, db.begin():  # one transaction: nothing is written unless every step succeeds
            existing = set(db.scalars(select(Workspace.id)))
            name = args.name
            if not name and args.member:
                from app.models import TeamMember

                member = db.get(TeamMember, args.member)
                name = member.name if member else None
            user, member = provision_owner(db, workspace_id=args.workspace, email=args.email, name=name or name_from_email(args.email),
                                           password=password, min_length=settings.min_password_length, member_id=args.member,
                                           create_workspace_name=args.create_workspace)
            if args.platform_admin:
                user.is_platform_admin = True
            workspace = db.get(Workspace, member.workspace_id)
            created = " (created now, empty)" if workspace.id not in existing else ""
            summary = f"Owner ready: {user.email} -> workspace '{workspace.name}' [{workspace.id}]{created} (member {member.id})."
    except ApiError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return 1
    print(summary + " Sign in at the web app.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
