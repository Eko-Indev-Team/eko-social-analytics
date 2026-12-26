"""The ``Agent`` base class and the small value types the runner passes around.

An agent is three steps:

* ``collect(ctx)`` gathers the **context snapshot**: plain JSON (ids, numbers, timestamps as ISO strings) read from
  NADIA's own tables. The runner stores it on the run unchanged — it is the immutable record of what the agent saw.
* ``plan(ctx, snapshot)`` turns the snapshot into ``ProposedAction`` objects. It should only read the snapshot (not the
  database), so the same snapshot always gives the same plan; that is what makes golden-set evaluation possible.
* ``execute(ctx, action, payload)`` performs one approved action through a registered **tool** (``app.agents.tools``).

Agents never make numbers up: when a source is missing the runner skips the run with ``skipped_not_configured``.

AI is an **exception handler only**: ``plan`` always produces the rule/template result. When a rule cannot handle a
case, ``plan`` sets ``ai_request`` (``{"reason": ..., ...context}``) on that proposal; for proposals that survive dedupe
and limits the runner then calls ``ai_assist`` (``app.ai.agent_ai.AgentAI``), which may improve the proposal or leave the
template in place (AI off, limit reached, error, or output that fails the guardrails/compliance).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar

from sqlalchemy.orm import Session

from app.core.config import Settings

if TYPE_CHECKING:  # pragma: no cover
    from app.models import Agent as AgentRow
    from app.models import AgentRun

# Default limits every agent starts with (an agent may override any of them in ``default_limits``).
BASE_LIMITS: dict[str, Any] = {
    "max_actions_per_run": 20,      # proposals beyond this in one run are dropped (counted as overLimit)
    "daily_action_cap": 100,        # actions created per IST day
    "monthly_action_cap": 2000,     # actions created per IST month
    "dedupe_hours": 24,             # the same fingerprint is not raised again inside this window
    "action_ttl_hours": 72,         # proposals expire if nobody decides
    "quiet_hours": None,            # {"start": "22:00", "end": "07:00"} IST: no email/messages, in-app only
}


# AI-capable agents: AI calls per IST day for this agent (on top of the workspace's hourly / daily limits).
AI_LIMITS: dict[str, Any] = {"aiDailyLimit": 20}


class NotImplementedYet(Exception):
    """``plan`` of an agent that is defined (Phase 1+) but not built yet."""


@dataclass
class ProposedAction:
    kind: str                        # tool name
    payload: dict[str, Any]
    rationale: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    confidence: float | None = None
    risk: str = "low"
    target_type: str | None = None
    target_id: str | None = None
    fingerprint: str | None = None   # same issue → same fingerprint (dedupe)
    expires_in: timedelta | None = None
    # Set by ``plan`` only when the rules cannot handle the case: {"reason": "intent unknown", ...context}. Never stored.
    ai_request: dict[str, Any] | None = field(default=None, repr=False)
    ai_model: str | None = None      # set by ``ai_assist`` when AI output was used


@dataclass
class AgentContext:
    db: Session
    settings: Settings
    workspace_id: str
    now: datetime
    agent: AgentRow | None = None
    run: AgentRun | None = None
    member_id: str | None = None     # the human who triggered or decided, when there is one
    action_id: str | None = None     # the action being executed (its notifications are keyed by it: retries never duplicate)
    limits: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The agent's OWN knowledge base (``app.agents.knowledge.Knowledge``), bound by the runner; read it through
    # ``knowledge.for_agent(ctx, agent)``, which falls back to the in-memory seed without a database.
    knowledge: Any = None
    action_id: str | None = None     # the action a tool is executing (set by the runner's tool context)


class Agent:
    key: ClassVar[str]
    title: ClassVar[str]
    description: ClassVar[str]
    required_sources: ClassVar[tuple[str, ...]] = ()
    optional_sources: ClassVar[tuple[str, ...]] = ()
    tools: ClassVar[tuple[str, ...]] = ()
    default_limits: ClassVar[dict[str, Any]] = {}
    default_schedule: ClassVar[str | None] = None
    default_autonomy: ClassVar[int] = 1
    default_enabled: ClassVar[bool] = False
    default_settings: ClassVar[dict[str, Any]] = {}
    # An agent class that is listed but not built yet keeps False: it cannot be enabled until implemented.
    implemented: ClassVar[bool] = False
    trigger_label: ClassVar[str] = ""
    prompt_version: ClassVar[str | None] = None
    # Rough minutes a person spends on one completed action (shown as an *estimate* on the metrics page).
    minutes_saved_per_action: ClassVar[float] = 5.0
    # True for agents with an AI fallback (``ai_assist``); they get the ``ai`` settings toggle and the ``aiDailyLimit`` limit.
    ai_capable: ClassVar[bool] = False
    # Settings keys whose content moved to the agent's knowledge base (phase 2): hidden from the settings API and refused
    # on save; the seed still reads them once from the saved row so day one behaves as before.
    knowledge_settings_keys: ClassVar[tuple[str, ...]] = ()
    # Settings keys whose job moved to ANOTHER agent (phase 3): {key: new owner agent key}. Hidden from the settings API
    # and refused on save; the agent may still read its old saved value as a fallback while the new owner is off.
    moved_settings_keys: ClassVar[dict[str, str]] = {}

    def limits(self) -> dict[str, Any]:
        return {**BASE_LIMITS, **(AI_LIMITS if self.ai_capable else {}), **self.default_limits}

    def ai_assist(self, ai: Any, proposal: ProposedAction, snapshot: dict[str, Any]) -> None:
        """Handle ``proposal.ai_request`` with ``ai`` (``AgentAI``). Leave the proposal unchanged to keep the template."""
        return None

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """The agent's own knowledge base on day one: ``[{"kind", "key", "body": {...}}]`` (``app.agents.knowledge``).

        ``saved_settings`` is the agent's saved settings row, so an entry that used to be edited in settings starts from
        the value the agent used until now (the saved override, else the code default)."""
        return []

    def seed_inputs(self, db: Session, workspace_id: str, saved_settings: dict[str, Any]) -> dict[str, Any]:
        """The settings ``knowledge_seed`` starts from (default: the agent's own saved row). An agent that took over a
        job from another agent overrides this to copy that agent's saved values ONCE, when its knowledge is first seeded
        (``ensure_seeded`` adds only keys the workspace never had), so nothing the owner saved is lost."""
        return saved_settings

    def after_run_events(self, snapshot: dict[str, Any]) -> list[str]:
        """Events (``app.agents.events``) to emit after a successful run, from the published snapshot. Default: none."""
        return []

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        return {}

    def plan(self, ctx: AgentContext, snapshot: dict[str, Any]) -> list[ProposedAction]:
        raise NotImplementedYet(self.key)

    def execute(self, ctx: AgentContext, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        from .tools import get_tool

        return get_tool(kind).run(ctx, payload)

    def golden_cases(self) -> list[dict[str, Any]]:
        """Built-in evaluation cases: ``{"name", "input": snapshot, "expected": assertions}``."""
        return []
