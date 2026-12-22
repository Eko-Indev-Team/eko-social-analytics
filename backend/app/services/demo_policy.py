"""Demo-workspace provider policy (Unit 4).

A demonstration workspace (``workspaces.is_demo = true``) shows sample data only. It never starts real Meta work:

* no Facebook Page sync, Instagram sync or Meta Ads sync is queued for it (manual, sync-all, scheduled, post-connect,
  webhook or agent trigger alike): :func:`ensure_live` refuses with ``demo_workspace``;
* the schedulers and the scheduled credential revalidation select live workspaces only (:func:`live_workspace`);
* every worker re-checks the workspace when it claims a job (:func:`is_demo_workspace`), so a job queued before the
  policy, or by any other path, ends without calling Meta;
* stored credentials and connection rows are left exactly as they are (nothing is deleted or revoked by this
  policy), and sample data keeps working. Demo workspaces never send e-mail (``services.notifications``).

Production workspaces are created live (``auth.create_workspace``); the seed that creates the demo workspace is never
run against production (docs/OPERATIONS.md). A missing workspace counts as demo here: fail closed.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, exists, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.models import Workspace

MESSAGE = "The demonstration workspace shows sample data only: NADIA does not sync it with Meta or check its credentials."


class DemoWorkspaceRefused(ConflictError):
    code = "demo_workspace"

    def __init__(self) -> None:
        super().__init__(MESSAGE, details={"reason": "demo_workspace"})


def is_demo_workspace(db: Session, workspace_id: str | None) -> bool:
    """True for a demo workspace, and for an unknown one (fail closed). Works on bound and unbound sessions."""
    if not workspace_id:
        return True
    return db.scalar(select(Workspace.is_demo).where(Workspace.id == workspace_id)) is not False


def ensure_live(db: Session, workspace_id: str | None) -> None:
    if is_demo_workspace(db, workspace_id):
        raise DemoWorkspaceRefused()


def live_workspace(workspace_column) -> ColumnElement[bool]:
    """``EXISTS`` clause: the row's workspace is a live (non-demo) workspace. For scheduler / due-check queries."""
    return exists(select(Workspace.id).where(Workspace.id == workspace_column, Workspace.is_demo.is_(False)))
