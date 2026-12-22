"""Per-request context for the audit trail.

``RequestContextMiddleware`` sets an :class:`AuditRequestContext` for every HTTP request. It carries the client IP,
user agent and request id, plus the ids of audit rows the request wrote. ``app.services.audit.record_activity``
reads it, so a row says where the change came from. After the response is sent, the middleware stores the real
HTTP status on those rows; until then they say ``Pending response``.

Code outside a request (Celery workers, webhook processing, scheduled agents) has no context. Its rows are marked as
background work and carry no IP or user agent.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass, field

PENDING_RESPONSE = "Pending response"
BACKGROUND_STATUS = "Not applicable (background job)"


@dataclass
class AuditRequestContext:
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    app_env: str | None = None
    event_ids: list[str] = field(default_factory=list)


audit_context_var: contextvars.ContextVar[AuditRequestContext | None] = contextvars.ContextVar("audit_context", default=None)


def current_audit_context() -> AuditRequestContext | None:
    return audit_context_var.get()
