import { fromSource } from '@/lib/api/source';

/**
 * Campaign planner: `GET /agents/campaign_planner/lead-target` — the weekly lead target it plans towards and where it
 * comes from (Goal Keeper's latest run, else the planner's old saved value, else the default 70).
 * Demo mode returns a clearly-labelled sample (the panel shows "Sample data"); api mode only shows real numbers.
 */
export type LeadTargetSource = 'goal_keeper' | 'campaign_planner_saved' | 'default';

export interface PlannerLeadTarget {
  weeklyLeads: number;
  source: LeadTargetSource;
  sourceLabel: string;
  asOf: string | null;
  /** Why there is no target to plan towards: Goal Keeper's own reason (e.g. the goal period ended), or that the goal is
   *  reached (target 0, no new drafts); null otherwise. */
  reason: string | null;
}

/** Sample data (demo mode only). */
const demoLeadTarget = (): PlannerLeadTarget => ({
  weeklyLeads: 84,
  source: 'goal_keeper',
  sourceLabel: 'Goal Keeper targets.weeklyLeads (latest run)',
  asOf: new Date(Date.now() - 26 * 3_600_000).toISOString(),
  reason: null,
});

export const plannerService = {
  leadTarget: () => fromSource<PlannerLeadTarget>(demoLeadTarget, '/agents/campaign_planner/lead-target'),
};
