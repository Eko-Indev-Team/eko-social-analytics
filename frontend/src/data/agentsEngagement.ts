import type { AgentAction, AgentInfo } from '@/types/agents';
import { ENGAGEMENT_DEFAULT_TEMPLATES } from '@/features/agents/settings/engagementTemplates';

/**
 * DEMO DATA — Team B: engagement_responder + compliance_guard. Sample agent settings and inbox items only (labelled
 * "Sample data" on every screen in demo mode); api mode never reads this file.
 */
const now = Date.now();
const ago = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
const ahead = (minutes: number) => new Date(now + minutes * 60_000).toISOString();

const LIMITS = { max_actions_per_run: 30, daily_action_cap: 200, monthly_action_cap: 2000, dedupe_hours: 720, action_ttl_hours: 48, quiet_hours: null };
const src = (key: string, label: string, detail: string, freshMinutes: number) => ({ key, label, ok: true, detail, freshAt: ago(freshMinutes), required: false });

export const ENGAGEMENT_DEMO_AGENTS: Record<string, Partial<AgentInfo>> = {
  engagement_responder: {
    implemented: true,
    status: 'disabled',
    description:
      'Comments on Instagram and the Facebook Page: sorts each by intent, drafts a reply in the same language from the FAQ templates, hides spam, turns applicants into leads and hands complaints and unclear cases to a person.',
    tools: ['reply_instagram_comment', 'reply_facebook_comment', 'hide_comment', 'convert_to_lead', 'create_task'],
    requiredSources: [],
    optionalSources: [src('instagram', 'Instagram', '2 account(s) connected', 18), src('facebook_page', 'Facebook Page', '1 Page(s) connected', 34)],
    limits: LIMITS,
    // The FAQ templates live in the agent's own knowledge base (./agentsKnowledge), not in settings.
    settings: { daily_reply_cap: 40, min_confidence: 0.6, lookback_days: 7 },
  },
  compliance_guard: {
    implemented: true,
    status: 'disabled',
    description:
      'Before anything is published: banned claims, SBI/ESAF brand rules, Meta policy words, PII in public replies, all caps and language mismatches. Blocks or warns inline on every agent action; a nightly sweep flags drafts and scheduled posts.',
    tools: ['flag_content', 'block_action'],
    limits: { ...LIMITS, max_actions_per_run: 50, dedupe_hours: 168, action_ttl_hours: 72 },
    settings: { ai: true }, // the rules live in the agent's own knowledge base (./agentsKnowledge)
  },
};

const base = (id: string, agentKey: string, agentTitle: string, kind: string, minutesAgo: number, extra: Partial<AgentAction>): AgentAction => ({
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

const ER = ['engagement_responder', 'Engagement responder'] as const;
const comment = (platform: string, author: string, text: string, account: string) => ({ platform, author, text, account, createdAt: ago(40), permalink: null });

export const engagementDemoActions: AgentAction[] = [
  base('aga_demo_er_reply', ...ER, 'reply_instagram_comment', 9, {
    target: { type: 'instagram_comment', id: 'igcm_demo1' },
    fingerprint: 'reply:instagram:igcm_demo1',
    payload: {
      title: 'Reply to @sunita_devi_23 on Instagram',
      message: ENGAGEMENT_DEFAULT_TEMPLATES.eligibility.hinglish.replace('{name}', 'sunita_devi_23'),
      platform: 'instagram',
      intent: 'eligibility',
      language: 'hinglish',
      template: 'eligibility/hinglish',
      originalComment: comment('instagram', 'sunita_devi_23', 'Kya main eligible hoon? 12th pass hoon, documents kya chahiye?', '@ekoindia'),
    },
    editableFields: ['message'],
    rationale: '@sunita_devi_23 asked a eligibility question on Instagram (keyword classifier). The reply is the \'eligibility/hinglish\' FAQ template, in the comment\'s language. Public replies always wait for approval.',
    confidence: 0.85,
    evidence: [
      { label: 'Comment', value: 'Kya main eligible hoon? 12th pass hoon, documents kya chahiye?', source: 'instagram_comments' },
      { label: 'Intent', value: 'eligibility question (keyword classifier)', source: 'engagement_responder' },
      { label: 'Matched keywords', value: 'eligible, 12th, documents, kya chahiye', source: 'engagement_responder' },
      { label: 'Language', value: 'Hinglish — markers: chahiye, hoon, kya', source: 'engagement_responder' },
      { label: 'Template used', value: 'eligibility/hinglish', source: 'agent knowledge · template.eligibility' },
      { label: 'Replies today', value: '3 of 40', source: 'agent_actions' },
    ],
  }),
  base('aga_demo_er_fb', ...ER, 'reply_facebook_comment', 22, {
    target: { type: 'facebook_comment', id: 'fbcm_demo1' },
    fingerprint: 'reply:facebook:fbcm_demo1',
    permission: 'facebook:publish',
    payload: {
      title: 'Reply to Ramesh Yadav on Facebook',
      message: ENGAGEMENT_DEFAULT_TEMPLATES.location.hi.replace('{name}', 'Ramesh Yadav'),
      platform: 'facebook',
      intent: 'location',
      language: 'hi',
      template: 'location/hi',
      originalComment: comment('facebook', 'Ramesh Yadav', 'क्या यह मेरे गाँव में मिलेगा? जिला गोरखपुर', 'Eko India (sample)'),
    },
    editableFields: ['message'],
    rationale: 'Ramesh Yadav asked a location question on Facebook (keyword classifier). The reply is the \'location/hi\' FAQ template.',
    evidence: [
      { label: 'Comment', value: 'क्या यह मेरे गाँव में मिलेगा? जिला गोरखपुर', source: 'facebook_comments' },
      { label: 'Matched keywords', value: 'गाँव, जिला', source: 'engagement_responder' },
      { label: 'Template used', value: 'location/hi', source: 'agent knowledge · template.location' },
    ],
  }),
  base('aga_demo_er_hide', ...ER, 'hide_comment', 31, {
    target: { type: 'instagram_comment', id: 'igcm_demo2' },
    fingerprint: 'hide:instagram:igcm_demo2',
    payload: { title: 'Hide spam comment from @crypto_gains_99', platform: 'instagram', originalComment: comment('instagram', 'crypto_gains_99', 'Earn $500 daily with bitcoin, check my profile!', '@ekoindia') },
    rationale: 'The comment looks like spam (keyword classifier). Hiding keeps the post clean; it can be unhidden.',
    evidence: [{ label: 'Matched keywords', value: 'check my profile, bitcoin', source: 'engagement_responder' }],
  }),
  base('aga_demo_er_task', ...ER, 'create_task', 48, {
    target: { type: 'instagram_comment', id: 'igcm_demo3' },
    fingerprint: 'task:instagram:igcm_demo3',
    risk: 'low',
    payload: {
      title: 'Answer @vikas_kumar_up on Instagram',
      body: '@vikas_kumar_up wrote: "Form bhara tha 2 hafte pehle, koi call nahi aaya. Yeh fraud hai kya?"\n\nThis is a complaint, so a person should answer.',
      category: 'leads',
      originalComment: comment('instagram', 'vikas_kumar_up', 'Form bhara tha 2 hafte pehle, koi call nahi aaya. Yeh fraud hai kya?', '@ekoindia'),
      draftReply: ENGAGEMENT_DEFAULT_TEMPLATES.complaint.hinglish.replace('{name}', 'vikas_kumar_up'),
    },
    editableFields: ['title', 'body'],
    rationale: 'The comment is a complaint; complaints and unclear cases always go to a person, never an automatic reply.',
    confidence: 0.7,
  }),
];

export const complianceDemoActions: AgentAction[] = [
  base('aga_demo_cg_flag', 'compliance_guard', 'Compliance guard', 'flag_content', 300, {
    target: { type: 'facebook_post', id: 'fbpo_demo_sched' },
    fingerprint: 'flag:facebook_post:fbpo_demo_sched',
    risk: 'low',
    confidence: 0.9,
    payload: {
      title: 'Compliance: Scheduled Facebook post (Eko India (sample)) needs a fix',
      body: 'Scheduled Facebook post — Guaranteed income claim (guaranteed income); Fake urgency (last chance). Edit the text before it is published.',
      severity: 'high',
      findings: [
        { ruleId: 'claim_guaranteed_income', label: 'Guaranteed income claim', category: 'banned_claim', severity: 'block', message: 'Do not promise a guaranteed or fixed income. Say that CSPs earn a commission on each transaction.', match: 'guaranteed income' },
        { ruleId: 'fake_urgency', label: 'Fake urgency', category: 'banned_claim', severity: 'block', message: 'Avoid pressure words like "last chance" or "only today" unless there is a real deadline.', match: 'last chance' },
      ],
    },
    editableFields: ['title', 'body'],
    rationale: 'Scheduled Facebook post breaks 2 blocking and 0 warning rule(s) (sample).',
    evidence: [{ label: 'Content', value: 'Last chance! Guaranteed income as an SBI CSP — apply today.', source: 'facebook_post' }],
  }),
];
