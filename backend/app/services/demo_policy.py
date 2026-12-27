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

Provider mutations (Unit 5, DEMO-2)
-----------------------------------
A demonstration workspace never changes anything at Meta, even when a genuine connection and credential are stored in
it: no Facebook or Instagram post, scheduled post, comment reply / hide / delete, webhook (un)subscription, ad
campaign / ad set / ad / creative / lead form creation, activation, pause, resume, budget or name change, ad
duplication, from a person, an agent, a worker, a retry or a webhook. Enforced twice:

* **initiating side**: every service, route, agent tool and worker that starts a provider mutation opens
  :func:`provider_writes` (or calls :func:`ensure_provider_writes_allowed`), which refuses a demo workspace with
  ``409 demo_workspace`` before anything else happens;
* **provider boundary**: every mutating method of the Meta clients (``FacebookClient``, ``InstagramClient``,
  ``MetaStudioClient``) calls :func:`assert_provider_write`, which refuses unless it runs inside a live workspace's
  :func:`provider_writes` scope. A mutation reached by a path that never opened a scope is refused too (fail closed),
  so a forgotten check cannot fall through to Meta.

Integration mode (Wave 0 B5)
----------------------------
``NADIA_INTEGRATION_MODE=read_only`` (the default) refuses every provider mutation for **every** workspace, live ones included,
at both checks above: :func:`ensure_provider_writes_allowed` raises ``409 integration_read_only`` before any work starts, and
:func:`assert_provider_write` refuses at the provider boundary even inside an open :func:`provider_writes` scope, so no
caller (person, agent, worker, scheduled task, retry, webhook handler or direct client call) can reach Meta with a change.
:func:`provider_writes_allowed` is False too, so best-effort steps (unsubscribing on disconnect) are skipped, not
attempted. The mode is configured once per process (:func:`configure_integration_mode`, from the API app and the Celery
worker); an unconfigured process reads the settings, and if that fails it stays read-only (fail closed). Only ``live``
lifts it. OAuth token exchange and reads are unaffected.

Reads (sync, insights, reconciliation lookups) and OAuth token exchange are not mutations of the customer's assets and
are governed by the Unit 4 rules above. Nothing here touches stored credentials, connection rows or sample data, and a
demo workspace never falls back to a server-level credential (the scope is decided by the workspace alone).
"""

from __future__ import annotations

import contextvars
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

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


# ------------------------------------------------------------------------------------- provider mutations (DEMO-2)
logger = logging.getLogger("nadia.demo_policy")

WRITE_MESSAGE = ("This is the demonstration workspace: NADIA never sends changes to Meta from it (nothing is published, "
                 "replied to, created, started, paused or changed there). Use a live workspace for real changes.")


class DemoProviderWriteRefused(ConflictError):
    code = "demo_workspace"

    def __init__(self, operation: str) -> None:
        super().__init__(WRITE_MESSAGE, details={"reason": "demo_workspace", "operation": operation, "simulated": False})


class ProviderWriteUnscoped(ConflictError):
    """A provider mutation was reached without a live workspace scope: refused (fail closed). A programming error."""

    code = "provider_write_refused"

    def __init__(self, operation: str) -> None:
        super().__init__("NADIA refused to send this change to Meta: it was not authorized for a live workspace.",
                         details={"reason": "no_live_workspace_scope", "operation": operation})


READ_ONLY_MESSAGE = ("NADIA is in read-only integration mode: it reads from Meta but does not change anything there "
                     "(ads, posts, comments, messages or webhook subscriptions). An administrator can lift this on the server.")


class IntegrationReadOnlyRefused(ConflictError):
    code = "integration_read_only"

    def __init__(self, operation: str) -> None:
        super().__init__(READ_ONLY_MESSAGE, details={"reason": "integration_read_only", "operation": operation})


_mode: str | None = None


def configure_integration_mode(settings: object) -> None:
    """Set this process's integration mode from its settings (API app and worker start-up)."""
    global _mode
    _mode = "live" if getattr(settings, "nadia_integration_mode", "read_only") == "live" else "read_only"


def integration_read_only() -> bool:
    """True unless this process is explicitly configured (or set) to ``live``. Fails closed."""
    mode = _mode
    if mode is None:
        try:
            from app.core.config import get_settings

            mode = get_settings().nadia_integration_mode
        except Exception:  # noqa: BLE001 — unreadable settings must never open the door
            logger.warning("integration mode unreadable: staying read-only")
            return True
    return mode != "live"


@dataclass(frozen=True)
class ProviderWriteScope:
    workspace_id: str
    operation: str


_scope: contextvars.ContextVar[ProviderWriteScope | None] = contextvars.ContextVar("nadia_provider_write_scope", default=None)


def ensure_provider_writes_allowed(db: Session, workspace_id: str | None, operation: str) -> None:
    """Initiating-side check: refuse a provider mutation for a demo (or unknown) workspace, or in read-only mode."""
    if is_demo_workspace(db, workspace_id):
        raise DemoProviderWriteRefused(operation)
    if integration_read_only():
        raise IntegrationReadOnlyRefused(operation)


def provider_writes_allowed(db: Session, workspace_id: str | None) -> bool:
    return not is_demo_workspace(db, workspace_id) and not integration_read_only()


@contextmanager
def provider_writes(db: Session, workspace_id: str | None, operation: str) -> Iterator[ProviderWriteScope]:
    """Authorize provider mutations for one live workspace for the duration of the block (re-checked on entry)."""
    ensure_provider_writes_allowed(db, workspace_id, operation)
    scope = ProviderWriteScope(workspace_id or "", operation)
    token = _scope.set(scope)
    try:
        yield scope
    finally:
        _scope.reset(token)


def current_provider_scope() -> ProviderWriteScope | None:
    return _scope.get()


def assert_provider_write(operation: str) -> None:
    """Provider-boundary check, called by every mutating Meta client method before the request is built."""
    if integration_read_only():
        logger.warning("provider mutation refused: read-only integration mode (operation=%s)", operation)
        raise IntegrationReadOnlyRefused(operation)
    if _scope.get() is None:
        logger.error("provider mutation refused: no live workspace scope (operation=%s)", operation)
        raise ProviderWriteUnscoped(operation)
