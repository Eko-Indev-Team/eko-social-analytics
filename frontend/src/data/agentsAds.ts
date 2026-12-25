import type { AgentAction, AgentInfo, AgentSource } from '@/types/agents';

/**
 * DEMO DATA — the ads agents (Team C: ads_watchdog, campaign_planner, creative_studio). Merged into `data/agents.ts`
 * (sample agents and inbox items, shown with the "Sample data" badge in demo mode; api mode never reads this file).
 */
const now = Date.now();
const ago = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
const ahead = (minutes: number) => new Date(now + minutes * 60_000).toISOString();
const day = (days: number) => new Date(now + days * 86_400_000).toISOString().slice(0, 10);

const metaAds: AgentSource = { key: 'meta_ads', label: 'Meta ads', ok: true, detail: 'Meta ads token configured', freshAt: ago(12), required: true };
const metaAdsOptional: AgentSource = { ...metaAds, required: false };

/** Overrides for the stub entries of `demoAgents` (the agents are built, enabled at L1 for the sample). */
export const ADS_DEMO_AGENTS: Record<string, Partial<AgentInfo>> = {
  ads_watchdog: {
    implemented: true,
    status: 'active',
    enabled: true,
    triggerLabel: 'Daily 08:00 IST + after each ads sync',
    tools: ['pause_ad', 'resume_ad', 'change_budget', 'notify'],
    limits: { max_actions_per_run: 10, daily_action_cap: 100, monthly_action_cap: 2000, dedupe_hours: 72, action_ttl_hours: 72, quiet_hours: null, max_budget_change_pct: 20 },
    settings: { cplThresholdPct: 150, cplDays: 3, minSpendForCpl: 500, frequencyMax: 3.5, ctrDropPct: 30, budgetMovePct: 20, budgetMarginPct: 25, pacingMinPct: 80, spendSpikeFactor: 1.5, zeroLeadFreshHours: 6 },
    requiredSources: [metaAds],
    lastRunAt: ago(140),
    metrics7d: { runs: 31, proposed: 9, accepted: 5, rejected: 1, done: 5 },
  },
  campaign_planner: {
    implemented: true,
    status: 'active',
    enabled: true,
    description:
      'Weekly: ranks districts with SBI coverage by expected leads per rupee (past cost per lead by district, state and platform, plus a bonus for districts not tried recently) and creates draft campaigns (dry run) towards the lead goal.',
    limits: { max_actions_per_run: 3, daily_action_cap: 100, monthly_action_cap: 2000, dedupe_hours: 168, action_ttl_hours: 72, quiet_hours: null },
    settings: { weeklyLeadGoal: 70, minDailyBudget: 300, maxDailyBudget: 2000, maxTotalDailyBudget: 5000, durationDays: 14, excludeDistricts: ['Kheri'] },
    requiredSources: [],
    optionalSources: [metaAdsOptional],
    lastRunAt: ago(60 * 26),
    metrics7d: { runs: 2, proposed: 3, accepted: 1, done: 1 },
  },
  creative_studio: {
    implemented: true,
    status: 'active',
    enabled: true,
    description:
      'Ad copy variants per angle and language from an editable template library, inside the Ad Studio guardrails. Learns from past results which angle wins and proposes A/B variants for live and planned campaigns. Also writes the caption for every post the Content scheduler waits on (templates first, AI only when none fits); every caption waits for approval.',
    limits: { max_actions_per_run: 20, daily_action_cap: 100, monthly_action_cap: 2000, dedupe_hours: 168, action_ttl_hours: 72, quiet_hours: null },
    settings: { variantsPerDraft: 2, minResultsForAngle: 10 },
    requiredSources: [],
    optionalSources: [metaAdsOptional],
    lastRunAt: ago(60 * 30),
    metrics7d: { runs: 3, proposed: 4, accepted: 2, done: 2 },
  },
};

const base = (
  id: string,
  agentKey: string,
  agentTitle: string,
  kind: string,
  minutesAgo: number,
  payload: Record<string, unknown>,
  rationale: string,
  evidence: AgentAction['evidence'],
  extra: Partial<AgentAction> = {},
): AgentAction => ({
  id,
  runId: `agr_demo_${agentKey}`,
  agentKey,
  agentTitle,
  kind,
  target: null,
  payload,
  finalPayload: null,
  rationale,
  evidence,
  confidence: 0.75,
  risk: 'low',
  status: 'proposed',
  requiresApproval: true,
  autonomyLevel: 1,
  suggestionOnly: false,
  fingerprint: `${kind}:${id}`,
  decidedBy: null,
  decidedAt: null,
  result: null,
  canUndo: false,
  editableFields: [],
  permission: 'write',
  createdAt: ago(minutesAgo),
  executedAt: null,
  expiresAt: ahead(72 * 60 - minutesAgo),
  ...extra,
});

const SRC = 'ads_meta_ads + ads_leads';

export const adsDemoActions: AgentAction[] = [
  base(
    'aga_demo_pause',
    'ads_watchdog',
    'Ads watchdog',
    'pause_ad',
    140,
    { title: 'Pause "SBI CSP – Deoria – Women (sample)"', adId: '120210000000007', adName: 'SBI CSP – Deoria – Women (sample)', campaignName: 'Deoria women Nov', cpl: 612.5, medianCpl: 214.3, spend: 4900, leads: 8, basis: 'last 3 days' },
    '"SBI CSP – Deoria – Women (sample)" costs ₹612.50 per lead over the last 3 days, above 150% of the account median of ₹214.30. Pausing it stops the spend; Undo resumes it.',
    [
      { label: 'CPL (last 3 days)', value: '₹612.50', source: SRC },
      { label: 'Account median CPL', value: 214.3, source: SRC },
      { label: 'This ad on Facebook', value: '₹3,100 spend, 5 leads, CPL ₹620', source: SRC },
      { label: 'This ad on Instagram', value: '₹1,800 spend, 3 leads, CPL ₹600', source: SRC },
      { label: 'Facebook CPL (spend / leads)', value: '₹198.40 (₹61,500 / 310)', source: 'ads_meta_ads.breakdowns.platform + ads_leads.platform' },
    ],
    { risk: 'medium', confidence: 0.8, permission: 'ads:manage' },
  ),
  base(
    'aga_demo_budget',
    'ads_watchdog',
    'Ads watchdog',
    'change_budget',
    140,
    { title: 'Raise budget of "Gorakhpur shop owners" ₹1,500 → ₹1,800', campaignId: '120210000000010', campaignName: 'Gorakhpur shop owners (sample)', previousDailyBudget: 1500, newDailyBudget: 1800, changePct: 20, cpl: 142.1, medianCpl: 214.3 },
    'Raise the daily budget of "Gorakhpur shop owners (sample)" by 20%: its CPL ₹142.10 is 34% under the median of ₹214.30 and it spends 96% of its budget, so it is held back by the budget. Instagram is the cheaper platform overall.',
    [
      { label: 'Pacing (spend vs budget)', value: '96% (₹1,440 in 24 h of ₹1,500)', source: SRC },
      { label: 'Daily budget before → after', value: '₹1,500 → ₹1,800', source: 'ads_optimization.daily_budget' },
      { label: 'Runs on', value: 'instagram', source: 'ads_meta_ads.breakdowns.platform' },
    ],
    { risk: 'high', confidence: 0.7, editableFields: ['newDailyBudget'], permission: 'ads:manage' },
  ),
  base(
    'aga_demo_plan',
    'campaign_planner',
    'Campaign planner',
    'create_campaign_draft',
    60 * 26,
    { title: 'Draft campaign: Sitapur + Amroha', name: `Sitapur + Amroha · leads · from ${day(1)}`, platform: 'instagram', districts: ['Sitapur', 'Amroha'], dailyBudget: 900, startDate: day(1), endDate: day(14), leadGoal: 72, expectedCpl: 175 },
    'Sitapur and Amroha rank highest on expected leads per rupee (about ₹175 per lead). Amroha has SBI coverage but no campaign in the last 30 days, so it gets an exploration bonus. Platform: instagram (Instagram costs ₹168 per lead against ₹231 on Facebook). ₹900 a day for 14 days aims at about 72 leads. This only creates drafts; nothing is published.',
    [
      { label: 'Sitapur (Uttar Pradesh)', value: 'expected CPL ₹160 (district history); 41 leads, ₹6,560 est. spend', source: 'ads_reference_datasets + ads_meta_ads + ads_leads' },
      { label: 'Amroha (Uttar Pradesh)', value: 'expected CPL ₹190 (Uttar Pradesh state CPL); exploration bonus +25%', source: 'ads_reference_datasets + ads_meta_ads + ads_leads' },
    ],
    { editableFields: ['name', 'platform', 'districts', 'dailyBudget', 'startDate', 'endDate', 'leadGoal'], confidence: 0.55 },
  ),
  base(
    'aga_demo_plan_done',
    'campaign_planner',
    'Campaign planner',
    'create_campaign_draft',
    60 * 24 * 7,
    { title: 'Draft campaign: Nashik + Dhule', name: 'Nashik + Dhule · leads', platform: 'both', districts: ['Nashik', 'Dhule'], dailyBudget: 1200, startDate: day(-6), endDate: day(7), leadGoal: 80 },
    'Nashik and Dhule rank highest on expected leads per rupee.',
    [],
    {
      status: 'done',
      decidedBy: 'usr-rahul',
      decidedAt: ago(60 * 24 * 7 - 30),
      executedAt: ago(60 * 24 * 7 - 30),
      canUndo: true,
      result: { campaignId: 'cmp-demo-plan', href: '/campaigns', draftId: 'ads_demo', draftHref: '/campaigns/new?draft=ads_demo', publishes: false },
    },
  ),
  base(
    'aga_demo_variant',
    'creative_studio',
    'Creative studio',
    'add_draft_variant',
    60 * 30,
    { title: 'New trust / sbi brand variant for "Gorakhpur shop owners"', draftId: 'ads_demo', campaignName: 'Gorakhpur shop owners (sample)', angle: 'trust_sbi', language: 'hindi', templateId: 'sbi-hi', headline: 'SBI के साथ सीधा जुड़ाव', primaryText: 'अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं। SBI Kiosk Operator बनने का अवसर जानें।', description: 'SBI Kiosk Operator बनने का अवसर जानें', ctaText: 'अभी आवेदन करें' },
    'Angle "Trust / SBI brand" has cost ₹151 per lead over 212 leads — the cheapest angle so far. The variant uses an approved CTA and passed the Ad Studio guardrails; it is stored on the draft for an A/B test, not published.',
    [
      { label: 'Angle weight (learned)', value: 1.42, source: 'ads_creatives + Performance report' },
      { label: 'Winning angle', value: 'Trust / SBI brand', source: 'Experiments data' },
    ],
    { editableFields: ['headline', 'primaryText', 'description'], confidence: 0.78 },
  ),
];
