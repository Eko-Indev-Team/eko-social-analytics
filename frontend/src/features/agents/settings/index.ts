import type { ComponentType } from 'react';
import { AdsWatchdogSettings } from './AdsWatchdogSettings';
import { CampaignPlannerSettings } from './CampaignPlannerSettings';
import { ComplianceGuardSettings } from './ComplianceGuardSettings';
import { ContentSchedulerSettings } from './ContentSchedulerSettings';
import { CreativeStudioSettings } from './CreativeStudioSettings';
import { EngagementResponderSettings } from './EngagementResponderSettings';
import { FunnelRoiSettings } from './FunnelRoiSettings';
import { ContentCalendarSettings, FollowThroughSettings, LeadCatcherSettings } from './GrowthAgentsSettings';
import { LeadFollowupSettings } from './LeadFollowupSettings';
import { AdLauncherSettings, DmResponderSettings, GoalKeeperSettings, LinkKeeperSettings } from './Phase3AgentsSettings';
import { ReporterSettings } from './ReporterSettings';
import type { AgentSettingsPanelProps } from './types';

export type { AgentSettingsPanelProps } from './types';

/** Agent-specific settings panels for the settings drawer, by agent key. Add one line per agent. */
export const AGENT_SETTINGS_PANELS: Record<string, ComponentType<AgentSettingsPanelProps>> = {
  lead_followup: LeadFollowupSettings,
  funnel_roi: FunnelRoiSettings,
  ads_watchdog: AdsWatchdogSettings,
  campaign_planner: CampaignPlannerSettings,
  creative_studio: CreativeStudioSettings,
  content_scheduler: ContentSchedulerSettings,
  reporter: ReporterSettings,
  engagement_responder: EngagementResponderSettings,
  compliance_guard: ComplianceGuardSettings,
  lead_catcher: LeadCatcherSettings,
  content_calendar: ContentCalendarSettings,
  follow_through: FollowThroughSettings,
  goal_keeper: GoalKeeperSettings,
  link_keeper: LinkKeeperSettings,
  ad_launcher: AdLauncherSettings,
  dm_responder: DmResponderSettings,
};
