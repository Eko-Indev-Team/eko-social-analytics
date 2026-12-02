"""Event hook for later phases: ``agents.emit("lead.created", ref)`` from a sync, a webhook or a service.

Phase 0 only logs the event. Phase 1 will map events to the agents that listen to them (``lead_followup`` on new leads,
``engagement_responder`` on new comments, ``ops_watchdog`` on sync failures) and queue an ``event`` run with
``event_ref=ref`` through ``runner.enqueue_run``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("nadia.agents.events")

KNOWN_EVENTS = ("lead.created", "ads_lead.created", "instagram_comment.created", "facebook_comment.created", "sync.failed")


def emit(event: str, ref: str | None = None, *, workspace_id: str | None = None) -> None:
    """Never raises: an agent hook must not break the code that emits the event."""
    try:
        logger.info("agent event %s ref=%s workspace=%s (no listeners in Phase 0)", event, ref, workspace_id)
    except Exception:  # noqa: BLE001  pragma: no cover
        pass
