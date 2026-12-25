import type { AgentAction, AgentInfo } from '@/types/agents';

/**
 * DEMO DATA — the four agents added in phase 3 on 2026-12-25 (goal_keeper, link_keeper, ad_launcher, dm_responder):
 * sample agents and inbox items only (labelled "Sample data" in demo mode); api mode never reads this file.
 * Like on the server, they start switched off at level 1.
 */
const now = Date.now();
const ago = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
const ahead = (minutes: number) => new Date(now + minutes * 60_000).toISOString();
const src = (key: string, label: string, detail: string, freshMinutes: number) => ({ key, label, ok: true, detail, freshAt: ago(freshMinutes), required: false });
const LIMITS = { max_actions_per_run: 20, daily_action_cap: 60, monthly_action_cap: 2000, dedupe_hours: 24, action_ttl_hours: 48, quiet_hours: null };

const agent = (key: string, title: string, description: string, schedule: string, triggerLabel: string, tools: string[], extra: Partial<AgentInfo> = {}): AgentInfo => ({
  key,
  title,
  description,
  implemented: true,
  status: 'disabled',
  enabled: false,
  autonomyLevel: 1,
  limits: { ...LIMITS },
  limitOverrides: {},
  schedule,
  triggerLabel,
  settings: {},
  pausedReason: null,
  lastRunAt: null,
  updatedBy: null,
  tools,
  requiredSources: [],
  optionalSources: [],
  lastRun: null,
  metrics7d: { runs: 0 },
  waitingFor: null,
  ...extra,
});

export const phase3DemoAgents: AgentInfo[] = [
  agent(
    'goal_keeper',
    'Goal Keeper',
    'Owns the revenue goal (₹1 crore, 1 Oct–31 Dec 2026 by default) and turns it into weekly spend, lead, application and CSP targets, recomputed every week from real progress. Publishes the targets; Funnel ROI and the Reporter read them. Sends nothing itself.',
    'weekly mon 08:30',
    'Weekly (Mon 08:30 IST, before Funnel ROI) + manual',
    [],
    { limits: { ...LIMITS, max_actions_per_run: 0 } },
  ),
  agent(
    'link_keeper',
    'Link Keeper',
    "Checks the apply links in NADIA's posts, ads, replies and messages: tracked (UTM tags from its knowledge base) and working (a quick request to the apply site only). Alerts name the agent that used the link; it never edits anything.",
    'daily 09:00',
    'Daily 09:00 IST + manual',
    ['notify', 'create_task'],
  ),
  agent(
    'ad_launcher',
    'Ad Launcher',
    'Publishes the campaign drafts a person approved to Meta, all PAUSED, after its own checklist: budget caps, targeting, compliance and a tracked apply link. Every launch needs approval. Waits for the Meta permission ads_management when it is missing.',
    'daily 10:00',
    'Daily 10:00 IST + manual',
    ['launch_campaign_draft', 'create_task'],
    { optionalSources: [src('meta_ads', 'Meta ads', 'Ad account connected with Facebook login', 12)] },
  ),
  agent(
    'dm_responder',
    'DM Responder',
    "Answers Instagram and Messenger direct messages in the sender's language from its own FAQ, inside Meta's 24-hour window. Every reply needs approval. Leaves Lead follow-up's and Lead catcher's conversations alone. Waits for the Meta messaging permission when it is missing.",
    'every 30m',
    'Every 30 min + on a new DM',
    ['send_dm_reply'],
    {
      limits: { ...LIMITS, quiet_hours: { start: '21:30', end: '08:30' } },
      optionalSources: [src('instagram', 'Instagram', '2 account(s) connected', 18), src('facebook_page', 'Facebook Page', '1 Page(s) connected', 34)],
    },
  ),
];

const action = (id: string, agentKey: string, agentTitle: string, kind: string, minutesAgo: number, extra: Partial<AgentAction>): AgentAction => ({
  id,
  runId: `agr_demo_${agentKey}`,
  agentKey,
  agentTitle,
  kind,
  target: null,
  payload: {},
  finalPayload: null,
  rationale: '',
  evidence: [],
  confidence: 0.75,
  risk: 'medium',
  status: 'proposed',
  requiresApproval: true,
  autonomyLevel: 1,
  suggestionOnly: false,
  fingerprint: null,
  decidedBy: null,
  decidedAt: null,
  result: null,
  canUndo: false,
  editableFields: [],
  permission: 'write',
  createdAt: ago(minutesAgo),
  executedAt: null,
  expiresAt: ahead(48 * 60 - minutesAgo),
  ...extra,
});

export const phase3DemoActions: AgentAction[] = [
  action('aga_demo_dm_reply', 'dm_responder', 'DM Responder', 'send_dm_reply', 12, {
    fingerprint: 'dm:instagram:demo_thread:m_demo_1',
    editableFields: ['text'],
    expiresAt: ahead(23 * 60),
    rationale:
      'A person wrote to the Instagram inbox (1 message(s) without a reply). It matches the FAQ "application" (apply, kaise), answered in hinglish. Meta allows a reply until the 24-hour window closes; this proposal expires then.',
    evidence: [
      { label: 'Message', value: 'CSP ke liye apply kaise karein? Form kahan milega?', source: 'direct_messages' },
      { label: 'Language', value: 'hinglish', source: 'detect_language' },
      { label: 'Answer', value: 'faq.application', source: 'dm_responder knowledge' },
      { label: 'Window closes', value: ahead(23 * 60), source: 'Meta 24-hour messaging window' },
    ],
    payload: {
      platform: 'instagram',
      threadKey: 'instagram:demo_thread',
      language: 'hinglish',
      faqKey: 'application',
      title: 'Reply to an Instagram DM',
      text: 'Eko ko message karne ke liye dhanyavaad! SBI CSP ke liye yahan apply karein: https://kiosk.eko.in/signup?utm_source=instagram&utm_medium=dm&utm_campaign=dm_responder',
    },
  }),
  action('aga_demo_launch', 'ad_launcher', 'Ad Launcher', 'launch_campaign_draft', 40, {
    risk: 'high',
    permission: 'ads:manage',
    fingerprint: 'launch:ads_demo_1',
    rationale:
      'A person approved this Campaign planner draft and it passes the launch checklist (budget within caps, targeting, picture, tracked apply link, guardrails). Launching creates it on Meta PAUSED: nothing spends until someone starts it.',
    evidence: [
      { label: 'Daily budget', value: '₹500 (cap ₹2,000)', source: 'rule.launch_checklist' },
      { label: 'Tracked link', value: 'utm_source, utm_campaign', source: 'ads_studio_drafts' },
      { label: 'Compliance', value: 'no findings', source: 'compliance rules' },
    ],
    payload: { draftId: 'ads_demo_1', title: 'Launch (paused): Gorakhpur CSP pilot', dailyBudget: 500, days: 14, headline: 'Open an SBI CSP in your village' },
  }),
  action('aga_demo_link_untracked', 'link_keeper', 'Link Keeper', 'notify', 90, {
    risk: 'low',
    requiresApproval: false,
    fingerprint: 'link_untracked:lead_catcher:demo',
    rationale: 'An apply link used by the Comment lead catcher has no utm_medium or utm_campaign, so the leads it brings cannot be tied to that agent.',
    evidence: [
      { label: 'Link', value: 'https://kiosk.eko.in', source: 'agent_actions' },
      { label: 'Missing tags', value: 'utm_source, utm_medium, utm_campaign', source: 'rule.utm' },
      { label: 'Used by', value: 'Comment lead catcher', source: 'agent_actions' },
    ],
    payload: { title: 'Untracked apply link used by Comment lead catcher', body: 'Add utm_source, utm_medium and utm_campaign to the link in its message template.', category: 'links' },
  }),
];
