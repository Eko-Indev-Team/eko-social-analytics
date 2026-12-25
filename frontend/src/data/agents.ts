import { growthDemoActions, growthDemoAgents } from './agentsGrowth';
import { phase3DemoActions, phase3DemoAgents } from './agentsPhase3';
import type { AgentAction, AgentInfo, AgentRunDetail, AgentSource } from '@/types/agents';
import { ADS_DEMO_AGENTS, adsDemoActions } from './agentsAds'; // Team C
import { CONTENT_DEMO_AGENTS, contentDemoActions } from './agentsContent'; // Team D
import { complianceDemoActions, ENGAGEMENT_DEMO_AGENTS, engagementDemoActions } from './agentsEngagement'; // Team B
import { attachDemoKnowledgeUse } from './agentsKnowledge'; // phase 2: each agent's own knowledge base

/**
 * DEMO DATA — NADIA agents. Sample agents, runs and inbox items so the Agents screens can be tried without the API.
 * Every screen shows a "Sample data" badge in demo mode; api mode never reads this file.
 * Timestamps are relative to when the page loads so the sample looks current.
 */
const now = Date.now();
const ago = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
const ahead = (minutes: number) => new Date(now + minutes * 60_000).toISOString();

const src = (key: string, label: string, ok: boolean, detail: string, required: boolean, freshMinutes?: number): AgentSource => ({
  key,
  label,
  ok,
  detail,
  freshAt: freshMinutes === undefined ? null : ago(freshMinutes),
  required,
});

const SOURCES = {
  ai: (r: boolean) => src('ai', 'AI provider', false, 'AI_PROVIDER is none', r),
  meta_ads: (r: boolean) => src('meta_ads', 'Meta ads', true, 'Meta ads token configured', r, 12),
  facebook_page: (r: boolean) => src('facebook_page', 'Facebook Page', true, '1 Page(s) connected', r, 34),
  instagram: (r: boolean) => src('instagram', 'Instagram', true, '2 account(s) connected', r, 18),
  whatsapp: (r: boolean) => src('whatsapp', 'WhatsApp', false, 'WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_ACCESS_TOKEN are not set', r),
  smtp: (r: boolean) => src('smtp', 'Email (SMTP)', true, 'SMTP configured', r),
};

const BASE_LIMITS = { max_actions_per_run: 20, daily_action_cap: 100, monthly_action_cap: 2000, dedupe_hours: 24, action_ttl_hours: 72, quiet_hours: null };

function stub(
  key: string,
  title: string,
  description: string,
  schedule: string,
  triggerLabel: string,
  tools: string[],
  required: (keyof typeof SOURCES)[],
  optional: (keyof typeof SOURCES)[] = [],
  autonomyLevel: 0 | 1 | 2 | 3 = 1,
): AgentInfo {
  return {
    key,
    title,
    description,
    implemented: false,
    status: 'not_implemented',
    enabled: false,
    autonomyLevel,
    limits: { ...BASE_LIMITS },
    limitOverrides: {},
    schedule,
    triggerLabel,
    settings: {},
    pausedReason: null,
    lastRunAt: null,
    updatedBy: null,
    tools,
    requiredSources: required.map((k) => SOURCES[k](true)),
    optionalSources: optional.map((k) => SOURCES[k](false)),
    lastRun: null,
    metrics7d: { runs: 0 },
  };
}


export const demoAgents: AgentInfo[] = [
  stub('lead_followup', 'Lead follow-up', 'Every new lead: runs the SBI/ESAF check, asks for missing details in the lead\'s language, pitches ESAF when SBI does not fit, hands qualified leads over and sends reminders after 24 h and 72 h.', 'every 1h', 'New lead + hourly', ['send_whatsapp', 'send_instagram_dm', 'update_lead', 'assign_lead', 'export_lead'], ['whatsapp', 'ai']),
  stub('engagement_responder', 'Engagement responder', 'Comments and DMs on Instagram and Facebook: sorts by intent, drafts a reply in the same language from the FAQ, hides spam, turns applicants into leads and hands hard cases to a person.', 'every 15m', 'New comment + every 15 min', ['reply_comment', 'hide_comment', 'convert_to_lead', 'reply_dm'], ['instagram', 'facebook_page', 'ai']),
  stub('ads_watchdog', 'Ads watchdog', 'Every morning and after each ads sync: cost per lead per ad and platform, ad fatigue, spend pacing, spend spikes and live lead ads with no leads. Proposes pausing expensive ads, moving budget and refreshing tired creatives, capped at ±20% a day. The only agent that watches ad spend.', 'daily 08:00', 'Daily 08:00 IST + on sync', ['pause_ad', 'resume_ad', 'change_budget'], ['meta_ads']),
  stub('campaign_planner', 'Campaign planner', 'Weekly: suggests the next campaigns from SBI branch coverage, past cost per lead by district and the lead goal, and creates draft campaigns (dry run).', 'weekly mon 09:00', 'Weekly (Mon) + manual', ['create_campaign_draft'], ['meta_ads', 'ai']),
  stub('creative_studio', 'Creative studio', 'Ad copy and picture variants per language and audience inside the guardrails; learns which angle wins and proposes A/B variants.', 'weekly thu 10:00', 'Weekly + on ad fatigue', ['add_draft_variant'], ['ai']),
  stub('compliance_guard', 'Compliance guard', 'Before anything is published: banned claims, SBI/ESAF brand rules, Meta ad policy keywords, PII in public replies and language mismatches. Blocks or flags with reasons.', 'daily 02:00', 'Inline + nightly sweep', ['flag_content', 'block_action'], []),
  stub('content_scheduler', 'Content scheduler', 'Organic calendar for Instagram and the Facebook Page: best posting times, reuses top reels as Facebook posts, fills calendar gaps with drafts and schedules approved ones.', 'daily 07:00', 'Daily + manual', ['schedule_instagram_post', 'schedule_facebook_post'], ['instagram', 'facebook_page', 'ai']),
  stub('reporter', 'Reporter', 'Daily end-of-day and weekly report by email: leads by platform, spend, cost per lead, qualified leads, best ads and posts, issues. Friday win summary.', 'daily 19:00', 'Daily 19:00 IST, weekly Fri', ['send_email_report', 'update_tracker_sheet'], ['smtp'], ['ai'], 2),
  stub('funnel_roi', 'Funnel ROI', 'Joins NADIA leads with what happened next (Kiosk application, CSP onboarded) for the cost per real CSP by campaign, platform and district, and progress against the ₹1 Crore goal.', 'daily 06:00', 'Daily', ['import_funnel_outcomes'], []),
  {
    key: 'ops_watchdog',
    title: 'Ops watchdog',
    description:
      'Health checks every 15 minutes: expiring tokens, failed or stuck syncs, missing Meta permissions, a stale worker or scheduler, and agents switched off while their data is waiting (ad spend is the Ads watchdog\'s job). Alerts in-app and by email with the fix.',
    implemented: true,
    status: 'active',
    enabled: true,
    autonomyLevel: 1,
    limits: { ...BASE_LIMITS, max_actions_per_run: 15, daily_action_cap: 60, action_ttl_hours: 48, quiet_hours: { start: '22:00', end: '07:00' } },
    limitOverrides: {},
    schedule: 'every 15m',
    triggerLabel: 'Every 15 min',
    settings: {},
    pausedReason: null,
    lastRunAt: ago(6),
    updatedBy: null,
    tools: ['notify'],
    requiredSources: [],
    optionalSources: [SOURCES.smtp(false), SOURCES.meta_ads(false), SOURCES.instagram(false), SOURCES.facebook_page(false)],
    lastRun: null,
    metrics7d: { runs: 672 },
  },
];

const notify = (
  id: string,
  runId: string,
  minutesAgo: number,
  fingerprint: string,
  title: string,
  body: string,
  severity: 'urgent' | 'high' | 'standard',
  href: string,
  fixLabel: string,
  rationale: string,
  evidence: AgentAction['evidence'],
  confidence: number,
  extra: Partial<AgentAction> = {},
): AgentAction => ({
  id,
  runId,
  agentKey: 'ops_watchdog',
  agentTitle: 'Ops watchdog',
  kind: 'notify',
  target: null,
  payload: { title, body, severity, category: 'account', href, fixLabel, agentTitle: 'Ops watchdog' },
  finalPayload: null,
  rationale,
  evidence,
  confidence,
  risk: 'low',
  status: 'proposed',
  requiresApproval: true,
  autonomyLevel: 1,
  suggestionOnly: false,
  fingerprint,
  decidedBy: null,
  decidedAt: null,
  result: null,
  canUndo: false,
  editableFields: ['title', 'body'],
  permission: 'write',
  createdAt: ago(minutesAgo),
  executedAt: null,
  expiresAt: ahead(48 * 60 - minutesAgo),
  ...extra,
});

export const demoAgentActions: AgentAction[] = [
  notify(
    'aga_demo_token',
    'agr_demo_01',
    6,
    'ig_permission_missing:igc_demo_ekoindia',
    'Instagram @ekoindia is missing the comments permission',
    'The connection for @ekoindia was granted without instagram_business_manage_comments, so comments are not synced and cannot be answered. Reconnect and tick the comments permission.',
    'high',
    '/settings?tab=instagram',
    'Reconnect Instagram',
    'A requested scope is missing from the granted scopes.',
    [
      { label: 'Account', value: '@ekoindia', source: 'instagram_connections' },
      { label: 'Missing permission', value: 'instagram_business_manage_comments', source: 'instagram_connections' },
      { label: 'Token', value: 'Never expires (system user)', source: 'instagram_connections' },
    ],
    0.97,
  ),
  notify(
    'aga_demo_zero_leads',
    'agr_demo_01',
    6,
    'ads_zero_leads:120210000000001',
    'No leads in 24 h from live ad "SBI CSP – Gorakhpur – Hindi reel"',
    '"SBI CSP – Gorakhpur – Hindi reel" is ACTIVE but brought no leads in the last 24 hours. Check the lead form, the budget and the audience.',
    'standard',
    '/ads',
    'Open Ads',
    'Ad status ACTIVE, objective lead form, first impression before yesterday, 0 leads with created_time in the last 24 h.',
    [
      { label: 'Ad', value: 'SBI CSP – Gorakhpur – Hindi reel', source: 'ads_meta_ads + ads_leads' },
      { label: 'Leads, last 24 h', value: 0, source: 'ads_meta_ads + ads_leads' },
      { label: 'Leads, lifetime', value: 38, source: 'ads_meta_ads + ads_leads' },
      { label: 'Meta data synced', value: '12 min ago', source: 'ads_meta_ads + ads_leads' },
    ],
    0.75,
  ),
  notify(
    'aga_demo_spike',
    'agr_demo_02',
    21,
    'ads_spend_spike:demo',
    'Meta ads spend is running hot',
    'Spend in the last 24 h is ₹4,820.00, 1.9× the 7-day daily average of ₹2,540.00. Check budgets and any ad that was changed recently.',
    'high',
    '/ads',
    'Open Ads',
    'Last-24 h spend is above 1.5× the 7-day average.',
    [
      { label: 'Spend, last 24 h', value: 4820, source: 'ads_meta_ads (lifetime spend observed by ops_watchdog runs)' },
      { label: '7-day daily average', value: 2540, source: 'ads_meta_ads (lifetime spend observed by ops_watchdog runs)' },
    ],
    0.8,
  ),
  notify(
    'aga_demo_fb_sync',
    'agr_demo_03',
    95,
    'fb_sync_failed:fbpg_demo',
    'Facebook Page sync failed for "Eko India (sample)"',
    'The last sync of "Eko India (sample)" failed (rate_limited). Meta asked NADIA to slow down; the next sync retries automatically.',
    'high',
    '/facebook',
    'Open Facebook Page settings',
    'facebook_pages.last_error_code is set after the last sync.',
    [
      { label: 'Page', value: 'Eko India (sample)', source: 'facebook_pages' },
      { label: 'Error', value: 'rate_limited', source: 'facebook_pages' },
    ],
    0.95,
    { status: 'done', decidedBy: 'usr-ananya', decidedAt: ago(80), executedAt: ago(80), result: { notificationId: 'ntf_agent_demo1', emailed: 2 }, canUndo: true },
  ),
  notify(
    'aga_demo_scopes',
    'agr_demo_04',
    260,
    'ig_missing_scopes:igc_demo_regional:instagram_business_manage_comments',
    'Instagram @ekoregional is missing permissions',
    '@ekoregional was connected without: instagram_business_manage_comments. Comments cannot be read until the account is reconnected with this permission.',
    'high',
    '/settings?tab=instagram',
    'Reconnect Instagram',
    'Requested permissions are not in granted_scopes.',
    [
      { label: 'Account', value: '@ekoregional', source: 'instagram_connections' },
      { label: 'Missing permissions', value: 'instagram_business_manage_comments', source: 'instagram_connections' },
    ],
    0.9,
    { status: 'rejected', decidedBy: 'usr-rahul', decidedAt: ago(240), result: { reason: 'Comments are not needed on the regional account.' } },
  ),
];

const snapshot = (minutesAgo: number, notes: string[], extra: Record<string, unknown> = {}) => ({
  observedAt: ago(minutesAgo),
  instagram: [
    { id: 'igc_demo_ekoindia', username: 'ekoindia', status: 'connected', tokenExpiresAt: ahead(5 * 24 * 60), missingScopes: [] },
    { id: 'igc_demo_regional', username: 'ekoregional', status: 'connected', tokenExpiresAt: ahead(41 * 24 * 60), missingScopes: ['instagram_business_manage_comments'] },
  ],
  facebookPages: [{ id: 'fbpg_demo', name: 'Eko India (sample)', status: 'connected', lastErrorCode: null }],
  metaAds: { configured: true, adCount: 14, liveAds: 6, lastSuccessAt: ago(minutesAgo + 12) },
  heartbeats: { backgroundConfigured: true, worker: ago(minutesAgo + 1), scheduler: ago(minutesAgo + 3) },
  notes,
  ...extra,
});

const harness = (decisions: { kind: string; fingerprint: string; title: string; outcome: string }[]) => ({
  agent: 'ops_watchdog',
  promptVersion: null,
  autonomyLevel: 1,
  trigger: 'schedule',
  sources: { smtp: { ok: true, detail: 'SMTP configured' }, meta_ads: { ok: true, detail: 'Meta ads token configured' } },
  decisions,
});

const run = (
  id: string,
  minutesAgo: number,
  status: AgentRunDetail['status'],
  counts: Record<string, number>,
  contextSnapshot: Record<string, unknown>,
  extra: Partial<AgentRunDetail> = {},
): AgentRunDetail => ({
  id,
  agentKey: 'ops_watchdog',
  trigger: 'schedule',
  eventRef: null,
  status,
  queuedAt: ago(minutesAgo),
  startedAt: ago(minutesAgo),
  finishedAt: ago(minutesAgo - 0.05),
  counts,
  error: null,
  aiInputTokens: null,
  aiOutputTokens: null,
  aiCostUsd: null,
  requestedBy: null,
  contextSnapshot,
  actions: [],
  ...extra,
});

export const demoAgentRuns: AgentRunDetail[] = [
  run('agr_demo_01', 6, 'succeeded', { planned: 2, proposed: 2, autoExecuted: 0, deduplicated: 1, overLimit: 0, failed: 0 }, {
    ...snapshot(6, []),
    harness: harness([
      { kind: 'notify', fingerprint: 'ig_permission_missing:igc_demo_ekoindia', title: 'Instagram @ekoindia is missing the comments permission', outcome: 'awaiting_approval' },
      { kind: 'notify', fingerprint: 'ads_zero_leads:120210000000001', title: 'No leads in 24 h from live ad', outcome: 'awaiting_approval' },
      { kind: 'notify', fingerprint: 'ads_spend_spike:demo', title: 'Meta ads spend is running hot', outcome: 'deduplicated' },
    ]),
  }),
  run('agr_demo_02', 21, 'succeeded', { planned: 1, proposed: 1, autoExecuted: 0, deduplicated: 0, overLimit: 0, failed: 0 }, {
    ...snapshot(21, []),
    harness: harness([{ kind: 'notify', fingerprint: 'ads_spend_spike:demo', title: 'Meta ads spend is running hot', outcome: 'awaiting_approval' }]),
  }),
  run('agr_demo_03', 95, 'succeeded', { planned: 1, proposed: 1, autoExecuted: 0, deduplicated: 0, overLimit: 0, failed: 0 }, {
    ...snapshot(95, []),
    harness: harness([{ kind: 'notify', fingerprint: 'fb_sync_failed:fbpg_demo', title: 'Facebook Page sync failed', outcome: 'awaiting_approval' }]),
  }),
  run('agr_demo_04', 260, 'succeeded', { planned: 1, proposed: 1, autoExecuted: 0, deduplicated: 0, overLimit: 0, failed: 0 }, {
    ...snapshot(260, []),
    harness: harness([{ kind: 'notify', fingerprint: 'ig_missing_scopes:igc_demo_regional', title: 'Instagram @ekoregional is missing permissions', outcome: 'awaiting_approval' }]),
  }),
  run('agr_demo_05', 1440, 'skipped_not_configured', { }, { harness: { ...harness([]), missingSources: [] } }, {
    agentKey: 'reporter',
    error: 'not_implemented_yet',
    trigger: 'manual',
  }),
];

demoAgents[demoAgents.length - 1].lastRun = (({ contextSnapshot: _s, actions: _a, ...summary }) => summary)(demoAgentRuns[0]);

// Team C: the ads agents are built (sample overrides + inbox items in ./agentsAds).
demoAgents.forEach((a, i) => {
  if (ADS_DEMO_AGENTS[a.key]) demoAgents[i] = { ...a, ...ADS_DEMO_AGENTS[a.key] };
});
demoAgentActions.push(...adsDemoActions);

// ---------------------------------------------------------------------------------------------------------------
// Team A (Phase 1): lead_followup + funnel_roi are built. Sample data only, like everything in this file.
const builtA = (key: string, patch: Partial<AgentInfo>) =>
  Object.assign(demoAgents.find((a) => a.key === key)!, { implemented: true, status: 'disabled', ...patch });

builtA('lead_followup', {
  description:
    "Every lead: asks for missing details (PIN, education, investment) in the lead's language, pitches ESAF when SBI does not fit, hands qualified leads to a caller and marks them export ready, and reminds after 24 h and 72 h.",
  tools: ['create_call_task', 'send_instagram_dm', 'assign_lead', 'mark_handover'],
  requiredSources: [],
  optionalSources: [src('instagram_dm', 'Instagram DMs', false, 'No connected Instagram account has the instagram_manage_messages permission', false), SOURCES.smtp(false)],
  limits: { ...BASE_LIMITS, max_actions_per_run: 40, daily_action_cap: 200, max_leads_per_day: 50, dedupe_hours: 168, action_ttl_hours: 48, quiet_hours: { start: '21:00', end: '09:00' } },
  settings: { callers: [], defaultLanguage: 'hi', lookbackDays: 30 },
});
builtA('funnel_roi', {
  description:
    'Joins NADIA leads with what happened next (Kiosk application, onboarded CSP): cost per application and per CSP by campaign, platform and district, and progress against the ₹1 crore goal. Alerts once a week only when the goal is behind pace; the Reporter\'s weekly email carries the numbers.',
  tools: ['notify'],
  schedule: 'weekly mon 09:00',
  triggerLabel: 'Weekly (Mon 09:00 IST) + manual',
  requiredSources: [],
  optionalSources: [SOURCES.meta_ads(false), src('kiosk_kai', 'Kiosk KAI', false, 'KIOSK_KAI_TOKEN is not set', false), SOURCES.smtp(false)],
  limits: { ...BASE_LIMITS, max_actions_per_run: 2, daily_action_cap: 5, dedupe_hours: 168, action_ttl_hours: 120 },
  settings: { kaiDays: 90, offTrackMarginPct: 10 },
});

const leadAction = (
  id: string,
  kind: string,
  minutesAgo: number,
  payload: Record<string, unknown>,
  rationale: string,
  evidence: AgentAction['evidence'],
): AgentAction => ({
  id,
  runId: 'agr_demo_lf_01',
  agentKey: 'lead_followup',
  agentTitle: 'Lead follow-up',
  kind,
  target: { type: 'lead', id: String(payload.leadKey) },
  payload: { agentTitle: 'Lead follow-up', fixLabel: 'Open lead', href: `/leads?lead=${String(payload.leadKey)}`, ...payload },
  finalPayload: null,
  rationale,
  evidence,
  confidence: 0.85,
  risk: kind === 'send_instagram_dm' ? 'medium' : 'low',
  status: 'proposed',
  requiresApproval: true,
  autonomyLevel: 1,
  suggestionOnly: false,
  fingerprint: `lf:${String(payload.leadKey)}:${String(payload.seq)}:${String(payload.stage ?? '')}`,
  decidedBy: null,
  decidedAt: null,
  result: null,
  canUndo: false,
  editableFields: kind === 'send_instagram_dm' ? ['body'] : ['title', 'body'],
  permission: 'write',
  createdAt: ago(minutesAgo),
  executedAt: null,
  expiresAt: ahead(48 * 60 - minutesAgo),
});

const leadEvidence = (lead: string, platform: string, qualification: string, reasons: string, missing: string, lastContact: string) => [
  { label: 'Lead', value: lead, source: platform === 'instagram' ? 'leads' : 'ads_leads' },
  { label: 'Platform', value: platform, source: platform === 'instagram' ? 'leads' : 'ads_leads' },
  { label: 'Qualification', value: qualification, source: 'app.services.qualification' },
  { label: 'Reasons', value: reasons, source: 'app.services.qualification' },
  { label: 'Missing', value: missing, source: 'app.services.qualification' },
  { label: 'Last contact', value: lastContact, source: 'agent_actions' },
];

demoAgentActions.push(
  leadAction(
    'aga_demo_lf_call',
    'create_call_task',
    14,
    {
      leadKey: 'ad:demo_meta_lead_1042',
      seq: 'ask:pincode+education',
      stage: 'first',
      channel: 'call_task',
      language: 'hi',
      title: 'Call ad:demo_meta_lead_1042: ask for PIN code, education',
      body: 'नमस्ते जी, Eko के साथ SBI कियोस्क (CSP) पार्टनर बनने में रुचि दिखाने के लिए धन्यवाद। आपकी पात्रता जाँचने के लिए कृपया अपने इलाके का पिन कोड और अपनी सबसे ऊँची पढ़ाई बताएं।',
    },
    'Check details: PIN code, education unknown. Lead-form leads are reached by phone, so a call task for the team.',
    leadEvidence('ad:demo_meta_lead_1042', 'facebook', 'Check details', 'pincode_unknown, education_unknown', 'PIN code, education', 'never'),
  ),
  leadAction(
    'aga_demo_lf_dm',
    'send_instagram_dm',
    32,
    {
      leadKey: 'ig:lead-sunita-devi',
      seq: 'esaf',
      stage: 'reminder_24h',
      channel: 'instagram_dm',
      language: 'en',
      title: 'DM @sunita.devi: ESAF pitch (24 h reminder)',
      body: "Reminder: Hi Sunita, the SBI kiosk model may not fit right now, but ESAF Small Finance Bank's zero-investment banking correspondent model could. Would you like to know more?",
    },
    'Pitch ESAF: SBI does not fit but ESAF could, so pitch ESAF. No reply since the last contact. Sent as an Instagram DM after approval.',
    leadEvidence('@sunita.devi', 'instagram', 'Pitch ESAF', 'pincode_mismatch', '—', ago(26 * 60)),
  ),
  leadAction(
    'aga_demo_lf_assign',
    'assign_lead',
    50,
    {
      leadKey: 'ad:demo_meta_lead_0977',
      seq: 'assign',
      assigneeId: 'usr-ananya',
      assigneeName: 'Ananya Rao',
      title: 'Hand-over call: ad:demo_meta_lead_0977 (SBI)',
      body: 'ad:demo_meta_lead_0977 is strongly qualified for SBI. Call them, confirm the details and complete the hand-over.',
    },
    'The lead is Strongly qualified · SBI; it goes to the next caller in the round-robin (Ananya Rao).',
    [
      ...leadEvidence('ad:demo_meta_lead_0977', 'instagram', 'Strongly qualified · SBI', '—', '—', 'never'),
      { label: 'Caller (round-robin)', value: 'Ananya Rao', source: 'agents.settings.callers' },
    ],
  ),
  {
    ...leadAction('aga_demo_funnel', 'notify', 120, { leadKey: '', seq: '' }, '', []),
    runId: 'agr_demo_fr_01',
    agentKey: 'funnel_roi',
    agentTitle: 'Funnel ROI',
    target: null,
    fingerprint: 'funnel_off_track:demo',
    rationale:
      'The goal is behind pace: 1.86% reached against 92% expected by now (margin 10%). Only matched rows count; Kai figures that cannot be joined are shown separately.',
    payload: {
      title: 'Goal off track: 1.86% reached, 92% expected (sample)',
      body: 'Off track: 1.86% of the goal reached, but 92% of the goal period (2026-10-01 to 2026-12-31) has passed.\nMeta spend: ₹186,420. Outcome rows: 64 (51 matched to NADIA leads, 13 not matched).\nApplications: 48 · onboarded CSPs: 9.\nCost per application: ₹3,884 · cost per onboarded CSP: ₹20,713.\nGoal ₹10,000,000 (Meta spend): ₹186,420 so far (1.86%).\nKiosk KAI: not_configured.',
      severity: 'high',
      category: 'reports',
      href: '/agents?agent=funnel_roi',
      fixLabel: 'Open funnel summary',
      agentTitle: 'Funnel ROI',
    },
    evidence: [
      { label: 'Meta spend (lifetime)', value: 186420.5, source: 'ads_meta_ads (lifetime spend)' },
      { label: 'Matched / not matched', value: '51 / 13', source: 'workspace_documents (outcome CSV) + ads_leads/leads' },
      { label: 'Onboarded CSPs', value: 9, source: 'workspace_documents (outcome CSV) + ads_leads/leads' },
      { label: 'Cost per onboarded CSP', value: 20713.39, source: 'spend ÷ matched onboarded' },
    ],
  },
);

// Team D: content_scheduler + reporter are built (sample overrides + inbox items in ./agentsContent).
demoAgents.forEach((a, i) => {
  if (CONTENT_DEMO_AGENTS[a.key]) demoAgents[i] = { ...a, ...CONTENT_DEMO_AGENTS[a.key] };
});
demoAgentActions.push(...contentDemoActions);

// Team B: engagement_responder + compliance_guard are built (sample overrides + inbox items in ./agentsEngagement).
demoAgents.forEach((a, i) => {
  if (ENGAGEMENT_DEMO_AGENTS[a.key]) demoAgents[i] = { ...a, ...ENGAGEMENT_DEMO_AGENTS[a.key] };
});
demoAgentActions.push(...engagementDemoActions, ...complianceDemoActions);

// Added 2026-12-24: lead_catcher, content_calendar, follow_through (sample agents + inbox items in ./agentsGrowth).
demoAgents.push(...growthDemoAgents);
demoAgentActions.push(...growthDemoActions);

// Phase 3 (2026-12-25): goal_keeper, link_keeper, ad_launcher, dm_responder (sample agents + inbox items in ./agentsPhase3).
demoAgents.push(...phase3DemoAgents);
demoAgentActions.push(...phase3DemoActions);

// Phase 2: the sample run and its alerts record which of the agent's own knowledge entries they used.
attachDemoKnowledgeUse(demoAgentRuns, demoAgentActions);
