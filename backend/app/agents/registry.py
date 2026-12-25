"""The ten agents of docs/AGENTS_PLAN.md section 2, plus three added on 2026-12-24 (lead catcher, content calendar, follow-through)
and four on 2026-12-25 (goal keeper, link keeper, ad launcher, DM responder; §2b phase 3). Every agent listed here is implemented (``implemented = True``).
Only ``ops_watchdog`` is enabled by default; the others are switched on per workspace from the Agents page.

An agent whose class keeps ``implemented = False`` is listed but cannot be enabled; its ``plan`` raises
``NotImplementedYet`` (runs end ``skipped_not_configured`` / ``not_implemented_yet``).

To add an agent: subclass ``Agent`` in its own module, set ``implemented = True``, and add it below
(see "How to add an agent" in docs/AGENTS_PLAN.md).
"""

from __future__ import annotations

from .base import Agent
from .funnel_roi import FunnelRoi  # Team A
from .lead_followup import LeadFollowup  # Team A
from .ads_watchdog import AdsWatchdog  # Team C
from .campaign_planner import CampaignPlanner  # Team C
from .creative_studio import CreativeStudio  # Team C
from .content_scheduler import ContentScheduler  # Team D
from .reporter import Reporter  # Team D
from .ops_watchdog import OpsWatchdog
from .engagement_responder import EngagementResponder  # Team B
from .compliance_guard import ComplianceGuard  # Team B
from .lead_catcher import LeadCatcher  # added 2026-12-24
from .content_calendar import ContentCalendar  # added 2026-12-24
from .follow_through import FollowThrough  # added 2026-12-24
from .goal_keeper import GoalKeeper  # added 2026-12-25
from .link_keeper import LinkKeeper  # added 2026-12-25
from .ad_launcher import AdLauncher  # added 2026-12-25
from .dm_responder import DmResponder  # added 2026-12-25
from .knowledge import KB_TOOL  # registers propose_kb_change (every agent's own knowledge base)


# Order = the plan's table order.
AGENTS: dict[str, Agent] = {a.key: a for a in (
    LeadFollowup(), EngagementResponder(), AdsWatchdog(), CampaignPlanner(), CreativeStudio(), ComplianceGuard(), ContentScheduler(),
    Reporter(), FunnelRoi(), OpsWatchdog(), LeadCatcher(), ContentCalendar(), FollowThrough(),
    GoalKeeper(), LinkKeeper(), AdLauncher(), DmResponder(),
)}


# One owner per job (docs/AGENTS_PLAN.md §2b): every tool kind belongs to exactly one agent, read from each agent's
# ``tools``. Only these generic tools are shared: ``notify`` (an in-app alert + email to admins) and ``create_task``
# (an in-app task for a person) only tell people, and ``propose_kb_change`` changes the proposing agent's OWN
# knowledge base (entry-level ownership is checked by the tool, and it always waits for a person). None of them acts
# on Meta, a lead or a post.
SHARED_TOOLS = frozenset({"notify", "create_task", KB_TOOL})
# Every agent may propose changes to its own knowledge base without listing the tool in ``tools``.
EVERY_AGENT_TOOLS = frozenset({KB_TOOL})


class ToolOwnershipError(ValueError):
    pass


def tool_owners(agents: dict[str, Agent] | None = None) -> dict[str, str]:
    """{tool kind: owning agent key} for every non-shared tool. Raises when two agents declare the same tool."""
    owners: dict[str, str] = {}
    for key, agent in (agents if agents is not None else AGENTS).items():
        for kind in agent.tools:
            if kind in SHARED_TOOLS:
                continue
            if kind in owners and owners[kind] != key:
                raise ToolOwnershipError(f"Tool '{kind}' is declared by both {owners[kind]} and {key}; a tool belongs to one agent.")
            owners[kind] = key
    return owners


def owner_check(agent: Agent, kind: str) -> str | None:
    """None when ``agent`` may propose ``kind``; else the reason it may not (``not_owner``)."""
    if kind not in agent.tools and kind not in EVERY_AGENT_TOOLS:
        return "not_owner"
    if kind not in SHARED_TOOLS and any(k != agent.key and kind in other.tools for k, other in AGENTS.items()):
        return "not_owner"  # another agent declares it too: neither may use it until the overlap is fixed
    return None


def get_agent(key: str) -> Agent | None:
    return AGENTS.get(key)


def register_agent(agent: Agent) -> Agent:
    """Replace or add an agent (used by later phases and by tests)."""
    AGENTS[agent.key] = agent
    return agent
