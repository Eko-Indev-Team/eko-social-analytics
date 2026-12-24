"""NADIA agents harness (docs/AGENTS_PLAN.md, Phase 0).

* ``base``      — the ``Agent`` class, ``ProposedAction`` and ``AgentContext``;
* ``tools``     — the tool registry (risk, permission, dry_run / run / undo); ``notify`` lives here;
* ``runner``    — runs, autonomy decisions, limits, dedupe, idempotent execution, audit, tick;
* ``registry``  — the ten agents (only ``ops_watchdog`` is implemented);
* ``service``   — what the ``/agents`` API reads and writes;
* ``events``    — ``emit(event, ref)`` hook: new comments and leads queue runs of the agents that listen (see LISTENERS).
"""

from .events import emit

__all__ = ["emit"]
