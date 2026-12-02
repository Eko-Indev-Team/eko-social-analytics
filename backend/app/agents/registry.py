"""All ten agents of docs/AGENTS_PLAN.md section 2. Only ``ops_watchdog`` is built (Phase 0); the others are listed with
their metadata so the Agents page, the sources check and the settings work, but their ``plan`` raises
``NotImplementedYet`` (runs end ``skipped_not_configured`` / ``not_implemented_yet``) and they cannot be enabled.

To add an agent: subclass ``Agent`` in its own module, set ``implemented = True``, and replace its entry below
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


# Order = the plan's table order.
AGENTS: dict[str, Agent] = {a.key: a for a in (
    LeadFollowup(), EngagementResponder(), AdsWatchdog(), CampaignPlanner(), CreativeStudio(), ComplianceGuard(), ContentScheduler(),
    Reporter(), FunnelRoi(), OpsWatchdog(),
)}


def get_agent(key: str) -> Agent | None:
    return AGENTS.get(key)


def register_agent(agent: Agent) -> Agent:
    """Replace or add an agent (used by later phases and by tests)."""
    AGENTS[agent.key] = agent
    return agent
