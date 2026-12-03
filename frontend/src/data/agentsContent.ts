import type { AgentAction, AgentInfo } from '@/types/agents';

/**
 * DEMO DATA — Team D: content_scheduler + reporter. Sample agent settings and inbox items only (labelled "Sample data" on
 * every screen in demo mode); api mode never reads this file.
 */
const now = Date.now();
const ago = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
const ahead = (minutes: number) => new Date(now + minutes * 60_000).toISOString();
/** The next occurrence of an IST weekday/hour, at least a day ahead (for sample schedule slots). */
function nextIst(weekday: number, hour: number): string {
  const d = new Date(now + 24 * 3600_000);
  for (let i = 0; i < 8; i++) {
    const local = new Date(d.getTime() + 5.5 * 3600_000);
    if (local.getUTCDay() === (weekday + 1) % 7) {
      const utc = Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate(), hour, 0) - 5.5 * 3600_000;
      return new Date(utc).toISOString();
    }
    d.setTime(d.getTime() + 24 * 3600_000);
  }
  return ahead(48 * 60);
}

const LIMITS = { max_actions_per_run: 12, daily_action_cap: 100, monthly_action_cap: 2000, dedupe_hours: 168, action_ttl_hours: 72, quiet_hours: null };

export const CONTENT_DEMO_AGENTS: Record<string, Partial<AgentInfo>> = {
  content_scheduler: {
    implemented: true,
    status: 'disabled',
    description:
      'Organic calendar for Instagram and the Facebook Page: best posting times from past engagement, reuses the top Instagram reel or post as a Facebook post, fills calendar gaps with drafts from the caption templates, and schedules the approved ones.',
    tools: ['schedule_instagram_post', 'schedule_facebook_post', 'create_task'],
    triggerLabel: 'Daily 07:00 IST + manual',
    requiredSources: [],
    limits: LIMITS,
    settings: {
      postsPerWeek: { instagram: 4, facebook: 3 },
      defaultSlots: { instagram: ['tue 19:00', 'thu 19:00', 'sat 11:00', 'sun 18:00'], facebook: ['mon 13:00', 'wed 13:00', 'fri 18:00'] },
      lookbackDays: 90,
      minPostsForSlots: 8,
      horizonDays: 7,
      repostTemplate: '{caption}\n\n▶ Watch it on our Instagram: {permalink}',
      captionTemplates: [
        { key: 'csp_invite_en', language: 'en', text: 'Open an SBI Customer Service Point (CSP) in your village with Eko and serve your neighbours with banking every day. Apply today: link in bio. #EkoIndia #SBICSP #DigitalIndia' },
        { key: 'csp_invite_hi', language: 'hi', text: 'Eko के साथ अपने गाँव में SBI ग्राहक सेवा केंद्र (CSP) खोलिए और हर दिन लोगों को बैंकिंग सेवा दीजिए। आज ही आवेदन करें: लिंक bio में। #EkoIndia #SBICSP #DigitalIndia' },
      ],
      mediaLibrary: [{ url: 'https://cdn.example.com/eko/csp-sample-1.jpg', type: 'image' }],
    },
  },
  reporter: {
    implemented: true,
    status: 'disabled',
    description:
      'Daily end-of-day and weekly report by email from NADIA\'s own numbers: leads by platform and origin, qualified leads, Total spent and cost per lead per platform, top ads and posts, agent actions and issues, Facebook Page growth. Updates the tracker Google Sheet when configured. Friday win line.',
    schedule: 'every 30m',
    triggerLabel: 'Daily 19:00 IST, weekly Fri 17:00 IST',
    tools: ['send_email_report', 'update_tracker_sheet'],
    optionalSources: [],
    limits: { ...LIMITS, max_actions_per_run: 4, daily_action_cap: 12, dedupe_hours: 24, action_ttl_hours: 24 },
    settings: {
      recipients: [],
      dailyEnabled: true,
      dailyAt: '19:00',
      weeklyEnabled: true,
      weeklyDay: 'fri',
      weeklyAt: '17:00',
      sections: { leads: true, qualified: true, spend: true, topAds: true, topPosts: true, agentActions: true, issues: true, facebookPage: true },
      subjectTemplate: 'NADIA {report} report: {period}',
      template:
        "Hello team,\n\nHere is the NADIA {report} report for {period}.\n\n{sections}\n\n{friday_win}\n\nAll numbers come from NADIA's own data. Meta ads last synced: {meta_synced}.\nSent by the NADIA Reporter agent.",
      fridayWinTemplate: 'Friday win: {leads} leads this week ({leads_delta} vs last week), {qualified} qualified. Best ad: {top_ad}.',
      fridayWinTemplateHi: 'शुक्रवार की जीत: इस हफ़्ते {leads} लीड ({leads_delta} पिछले हफ़्ते के मुकाबले), {qualified} योग्य। सबसे अच्छा विज्ञापन: {top_ad}।',
      language: 'en',
      sheetId: '',
      sheetTab: 'NADIA tracker',
    },
  },
};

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
  confidence: 0.7,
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
  editableFields: ['caption', 'scheduledAt'],
  permission: 'write',
  createdAt: ago(minutesAgo),
  executedAt: null,
  expiresAt: ahead(72 * 60 - minutesAgo),
  ...extra,
});

const fbSlot = nextIst(4, 18);
const igSlot = nextIst(1, 19);

export const contentDemoActions: AgentAction[] = [
  action('aga_demo_fb_repost', 'content_scheduler', 'Content scheduler', 'schedule_facebook_post', 35, {
    permission: 'facebook:publish',
    fingerprint: 'fb_slot:fbpg_demo:sample',
    target: { type: 'instagram_media', id: 'igm_demo_top' },
    rationale:
      'The Facebook Page has 1 post scheduled for the next 7 days against a target of 3 a week. The best open slot is Friday 18:00 IST (from past engagement). The top Instagram reel of the last 30 days had 1,240 interactions, so it is reused here. Facebook needs an uploaded file for media, so this is a text post linking to the Instagram original.',
    evidence: [
      { label: 'Slot (IST)', value: 'Friday 18:00', source: 'facebook_posts' },
      { label: 'Avg engagement rate in this slot', value: '6.4%', source: 'facebook_posts' },
      { label: 'Instagram item', value: 'https://www.instagram.com/reel/SAMPLE01/', source: 'instagram_media + instagram_media_insights' },
      { label: 'Interactions', value: 1240, source: 'instagram_media + instagram_media_insights' },
    ],
    payload: {
      platform: 'facebook',
      title: 'Facebook post (sample)',
      pageId: 'fbpg_demo',
      pageName: 'Eko India (sample)',
      caption: 'Meet Sunita, an Eko CSP in Gorakhpur who opens bank accounts for her whole village.\n\n▶ Watch it on our Instagram: https://www.instagram.com/reel/SAMPLE01/',
      link: 'https://www.instagram.com/reel/SAMPLE01/',
      imageAssetId: null,
      scheduledAt: fbSlot,
      slotSource: 'history',
    },
  }),
  action('aga_demo_ig_draft', 'content_scheduler', 'Content scheduler', 'schedule_instagram_post', 35, {
    permission: 'instagram:publish',
    fingerprint: 'ig_slot:igc_demo_ekoindia:sample',
    rationale:
      'Instagram has 2 posts scheduled for the next 7 days against a target of 4 a week. Tuesday 19:00 IST is one of the best slots from past engagement. The caption is a draft from the template library; edit it before approving.',
    evidence: [
      { label: 'Slot (IST)', value: 'Tuesday 19:00', source: 'instagram_media + instagram_media_insights' },
      { label: 'Avg engagement rate in this slot', value: '8.1%', source: 'instagram_media + instagram_media_insights' },
      { label: 'Caption template', value: 'csp_invite_hi', source: 'content_scheduler settings' },
    ],
    payload: {
      platform: 'instagram',
      title: 'Instagram post (sample)',
      connectionId: 'igc_demo_ekoindia',
      account: '@ekoindia',
      caption: 'Eko के साथ अपने गाँव में SBI ग्राहक सेवा केंद्र (CSP) खोलिए और हर दिन लोगों को बैंकिंग सेवा दीजिए। आज ही आवेदन करें: लिंक bio में। #EkoIndia #SBICSP',
      mediaUrl: 'https://cdn.example.com/eko/csp-sample-1.jpg',
      mediaType: 'image',
      scheduledAt: igSlot,
      slotSource: 'history',
    },
  }),
  action('aga_demo_report', 'reporter', 'Reporter', 'send_email_report', 60 * 20, {
    risk: 'low',
    confidence: 0.95,
    requiresApproval: false,
    autonomyLevel: 2,
    status: 'done',
    executedAt: ago(60 * 20),
    result: { sent: 2, recipients: ['mansi@eko.co.in', 'rahul@eko.co.in'], failed: [] },
    fingerprint: 'report:daily:sample',
    editableFields: ['subject', 'note'],
    rationale: 'The daily report for yesterday is due. It goes only to 2 internal team address(es) in the allowed email domain; every number is read from NADIA\'s own tables.',
    evidence: [
      { label: 'Leads', value: 27, source: 'ads_leads + leads' },
      { label: 'Facebook / Instagram', value: '16 / 11', source: 'ads_leads + leads' },
      { label: 'Qualified (SBI + ESAF strong)', value: 6, source: 'ads_leads + leads' },
      { label: 'Spent in this period', value: '₹5,480.00', source: 'ads_meta_ads (reporter observations)' },
    ],
    payload: {
      title: 'NADIA daily report: sample',
      kind: 'daily',
      subject: 'NADIA daily report: sample',
      note: '',
      recipients: ['mansi@eko.co.in', 'rahul@eko.co.in'],
      text: 'LEADS\n- Total: 27\n- Facebook: 16\n- Instagram: 11\n\nQUALIFIED LEADS\n- Qualified (SBI strong + ESAF strong): 6',
    },
  }),
];
