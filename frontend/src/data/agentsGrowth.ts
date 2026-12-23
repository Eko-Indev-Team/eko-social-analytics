import type { AgentAction, AgentInfo } from '@/types/agents';

/**
 * DEMO DATA — the three agents added on 2026-12-24 (lead_catcher, content_calendar, follow_through): sample agents and
 * inbox items only (labelled "Sample data" in demo mode); api mode never reads this file.
 */
const now = Date.now();
const ago = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
const ahead = (minutes: number) => new Date(now + minutes * 60_000).toISOString();
const src = (key: string, label: string, detail: string, freshMinutes: number) => ({ key, label, ok: true, detail, freshAt: ago(freshMinutes), required: false });
const LIMITS = { max_actions_per_run: 20, daily_action_cap: 60, monthly_action_cap: 2000, dedupe_hours: 720, action_ttl_hours: 48, quiet_hours: null };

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
  optionalSources: [src('instagram', 'Instagram', '2 account(s) connected', 18), src('facebook_page', 'Facebook Page', '1 Page(s) connected', 34)],
  lastRun: null,
  metrics7d: { runs: 0 },
  ...extra,
});

export const growthDemoAgents: AgentInfo[] = [
  agent(
    'lead_catcher',
    'Comment lead catcher',
    'Finds comments from people who want to open a CSP (how to apply, documents, is it in my area, earnings) and follows up in private: an Instagram private reply with the apply link in their language, or a team task for Facebook. Every message waits for your approval.',
    'every 30m',
    'New comment + every 30 min',
    ['send_private_reply', 'create_task'],
    { limits: { ...LIMITS, quiet_hours: { start: '21:30', end: '08:30' } }, settings: { applyUrl: 'https://kiosk.eko.in', lookbackDays: 7 } },
  ),
  agent(
    'content_calendar',
    'Weekly content calendar',
    "Every Monday drafts the week's posting plan: best times per platform, the format that works, a content pillar per day and the top posts worth re-using. You approve it and the team gets it as a task. Nothing is posted.",
    'weekly mon 08:00',
    'Mondays 08:00',
    ['share_content_plan'],
    { limits: { ...LIMITS, max_actions_per_run: 1, daily_action_cap: 2, dedupe_hours: 144, action_ttl_hours: 72 } },
  ),
  agent(
    'follow_through',
    'Follow-through watchdog',
    'Every day checks that nothing is dropped: approvals about to expire, comments nobody has answered, and agents switched off while their data is waiting. Sends one short digest to the team.',
    'daily 10:00',
    'Daily 10:00',
    ['notify'],
    { limits: { ...LIMITS, max_actions_per_run: 1, daily_action_cap: 3, dedupe_hours: 20, action_ttl_hours: 24 }, optionalSources: [src('meta_ads', 'Meta ads', 'Ad account connected with Facebook login', 12)] },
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
  confidence: 0.8,
  risk: 'low',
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

const weekStart = (() => {
  const d = new Date(now);
  d.setDate(d.getDate() + ((8 - d.getDay()) % 7 || 7));
  return d;
})();
const day = (offset: number) => {
  const d = new Date(weekStart);
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
const label = `${new Date(`${day(0)}T12:00:00`).toLocaleDateString('en-IN', { day: '2-digit', month: 'short' })} – ${new Date(`${day(6)}T12:00:00`).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })}`;

export const growthDemoActions: AgentAction[] = [
  action('aga_demo_lc_private', 'lead_catcher', 'Comment lead catcher', 'send_private_reply', 9, {
    risk: 'medium',
    confidence: 0.85,
    fingerprint: 'privreply:instagram:igcm_demo_7',
    editableFields: ['message'],
    rationale: 'The comment reads as an application question (apply, csp). A private reply in Hinglish with the apply link reaches them in their inbox; Instagram allows it once, within 7 days of the comment.',
    evidence: [
      { label: 'Intent', value: 'application', source: 'keywords' },
      { label: 'Matched words', value: 'apply, kaise, csp', source: 'keywords' },
      { label: 'Language', value: 'hinglish', source: 'comment' },
      { label: 'PIN code in comment', value: '273001', source: 'comment' },
      { label: 'Comment age (hours)', value: 2.4, source: 'comment' },
    ],
    payload: {
      commentId: 'igcm_demo_7',
      platform: 'instagram',
      intent: 'application',
      language: 'hinglish',
      pinCode: '273001',
      message: 'Namaste Priya, Eko SBI CSP mein interest ke liye dhanyavaad! Apply yahan karein: https://kiosk.eko.in. Apna PIN code bhejiye, hum batayenge ki aapke area mein CSP khul sakta hai ya nahi.',
      originalComment: { platform: 'instagram', author: 'priya_gkp', text: 'CSP ke liye apply kaise kare? Gorakhpur 273001 se hu', createdAt: ago(150), account: '@ekoindia', permalink: null },
    },
  }),
  action('aga_demo_lc_task', 'lead_catcher', 'Comment lead catcher', 'create_task', 14, {
    confidence: 0.7,
    fingerprint: 'leadtask:facebook:fbcm_demo_3',
    editableFields: ['title', 'body'],
    rationale: 'A likely applicant (location). A private reply is not possible here (Facebook Page comments cannot be answered by DM from NADIA), so a person should follow up.',
    evidence: [
      { label: 'Intent', value: 'location', source: 'keywords' },
      { label: 'Language', value: 'hi', source: 'comment' },
    ],
    payload: {
      title: 'Possible CSP applicant on Facebook',
      body: 'Someone asked a location question under a post. Reply or message them with the apply link.',
      href: '/facebook',
      category: 'leads',
      draftReply: 'नमस्ते Ramesh, Eko SBI ग्राहक सेवा केंद्र (CSP) में रुचि के लिए धन्यवाद! आवेदन यहाँ करें: https://kiosk.eko.in।',
      originalComment: { platform: 'facebook', author: 'Ramesh Yadav', text: 'क्या यह हमारे गाँव में भी मिलेगा? ज़िला देवरिया', createdAt: ago(300), account: 'Eko India' },
    },
  }),
  action('aga_demo_cc_plan', 'content_calendar', 'Weekly content calendar', 'share_content_plan', 35, {
    confidence: 0.8,
    fingerprint: `content_plan:${day(0)}`,
    editableFields: ['summary'],
    expiresAt: ahead(60 * 60),
    rationale: 'Slots come from when past posts earned the most engagement; the pillars rotate so the week covers opportunity, proof and how to apply.',
    evidence: [
      { label: 'Instagram posts analysed', value: 41, source: 'instagram_media + insights' },
      { label: 'Facebook posts analysed', value: 30, source: 'facebook_posts' },
      { label: 'Best format', value: 'REELS (4.8% avg engagement, 17 posts)', source: 'instagram insights' },
    ],
    payload: {
      title: `Content plan: week of ${label}`,
      weekLabel: label,
      weekStart: day(0),
      summary: `6 posts for the week of ${label}: 4 on Instagram, 2 on Facebook.`,
      topFormats: [
        { format: 'REELS', avgRate: 4.8, posts: 17 },
        { format: 'CAROUSEL_ALBUM', avgRate: 3.1, posts: 9 },
        { format: 'IMAGE', avgRate: 1.9, posts: 15 },
      ],
      days: [
        { date: day(0), dayLabel: 'Mon', time: '13:00', platform: 'facebook', format: 'IMAGE', theme: 'Business opportunity', idea: 'Why open an SBI CSP with Eko: daily footfall, serving the village, a respected role.', slotSource: 'history' },
        { date: day(1), dayLabel: 'Tue', time: '19:00', platform: 'instagram', format: 'REELS', theme: 'CSP story', idea: 'A real Eko CSP: who they are, what they do each day, what changed for them.', slotSource: 'history', reusePermalink: 'https://www.instagram.com/reel/demo1/' },
        { date: day(3), dayLabel: 'Thu', time: '19:00', platform: 'instagram', format: 'REELS', theme: 'How to apply', idea: 'Three steps to apply, the documents needed and the apply link.', slotSource: 'history' },
        { date: day(4), dayLabel: 'Fri', time: '18:00', platform: 'facebook', format: 'IMAGE', theme: 'Services explained', idea: 'One banking service a CSP offers (cash withdrawal, deposit, account opening) in 15 seconds.', slotSource: 'history' },
        { date: day(5), dayLabel: 'Sat', time: '11:00', platform: 'instagram', format: 'REELS', theme: 'Answering comments', idea: "Answer the most asked question from this week's comments.", slotSource: 'history' },
        { date: day(6), dayLabel: 'Sun', time: '18:00', platform: 'instagram', format: 'REELS', theme: 'Trust & safety', idea: 'Eko is an authorised SBI business correspondent: how to spot fake offers.', slotSource: 'history' },
      ],
      agentTitle: 'Weekly content calendar',
    },
  }),
  action('aga_demo_ft_digest', 'follow_through', 'Follow-through watchdog', 'notify', 50, {
    confidence: 0.9,
    fingerprint: 'follow_through:demo',
    editableFields: ['title', 'body'],
    expiresAt: ahead(20 * 60),
    rationale: 'Things the team or the agents found are waiting with nobody on them; one digest instead of many alerts.',
    evidence: [
      { label: 'Approvals expiring soon', value: 2, source: 'agent_actions' },
      { label: 'Unanswered comments', value: 7, source: 'instagram_comments + facebook_comments' },
      { label: 'Agents off with data waiting', value: 'Ads watchdog, Engagement responder', source: 'agents + sources' },
    ],
    payload: {
      title: 'Follow-through: 2 expiring approvals, 7 unanswered comments, 2 idle agents',
      body: '• 2 approval(s) in the inbox expire within 12 h (the first in about 3 h).\n• 7 comment(s) older than 24 h have no reply and no agent on them (5 on Instagram, 2 on Facebook).\n• Data from Instagram, Meta ads is connected but Ads watchdog, Engagement responder are switched off.',
      severity: 'high',
      category: 'account',
      href: '/agents/inbox',
      fixLabel: 'Open',
      meta: [
        { label: 'Expiring approvals', value: '2' },
        { label: 'Unanswered comments', value: '7' },
        { label: 'Idle agents', value: '2' },
      ],
      agentTitle: 'Follow-through watchdog',
    },
  }),
];
