"""Event hook: ``agents.emit("instagram_comment.created", ref, workspace_id=…, db=session)`` from a webhook or a sync.

Each event wakes the agents that listen to it (``LISTENERS``): when such an agent is switched on and not paused, an
``event`` run is queued in the caller's transaction (``runner.enqueue_run``; the per-agent lock means a burst of 50
comments queues one run, not 50). The next ``nadia.agents.tick`` (every 5 minutes) dispatches queued event runs to the
worker, so the agent answers a new comment or lead within minutes instead of waiting for its schedule.

Until 2026-12-24 ``emit`` only logged the event, so the "New comment" / "New lead" triggers shown on the Agents page
never fired. Without ``db`` it still only logs. It never raises: an agent hook must not break the webhook.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("nadia.agents.events")

KNOWN_EVENTS = ("lead.created", "ads_lead.created", "instagram_comment.created", "facebook_comment.created", "sync.failed",
                "direct_message.received", "post.caption_needed")

# event → agents woken by it (the agent's own plan decides whether there is anything to do).
LISTENERS: dict[str, tuple[str, ...]] = {
    "lead.created": ("lead_followup",),
    "ads_lead.created": ("lead_followup",),
    "instagram_comment.created": ("engagement_responder", "lead_catcher"),
    "facebook_comment.created": ("engagement_responder", "lead_catcher"),
    # Saved only while the DM Responder is on (webhooks.intake.save_direct_messages).
    "direct_message.received": ("dm_responder",),
    # The Content scheduler has posts waiting for a caption (emitted after its run).
    "post.caption_needed": ("creative_studio",),
}


def emit(event: str, ref: str | None = None, *, workspace_id: str | None = None, db=None) -> list[str]:
    """Queue an event run for every enabled listener; returns the agent keys queued (or already queued)."""
    queued: list[str] = []
    try:
        listeners = LISTENERS.get(event, ())
        if db is None or not workspace_id or not listeners:
            logger.info("agent event %s ref=%s workspace=%s (no run queued)", event, ref, workspace_id)
            return queued
        from .registry import AGENTS
        from .runner import enqueue_run, ensure_agents

        with db.begin_nested():  # a failure here rolls back only this savepoint, never the webhook's own work
            rows = ensure_agents(db, workspace_id)
            for key in listeners:
                row, agent = rows.get(key), AGENTS.get(key)
                if row is None or agent is None or not agent.implemented or not row.enabled or row.paused_reason:
                    continue
                enqueue_run(db, workspace_id, key, trigger="event", event_ref=(f"{event}:{ref}" if ref else event)[:200])
                queued.append(key)
        logger.info("agent event %s workspace=%s queued=%s", event, workspace_id, ",".join(queued) or "-")
    except Exception:  # noqa: BLE001
        logger.exception("agent event %s could not queue runs", event)
    return queued
