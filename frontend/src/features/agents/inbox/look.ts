import { msg } from '@/i18n/I18nContext';

/**
 * How each agent and action kind looks in the inbox: one icon and one accent colour per agent (used only on the icon
 * tile and the thin top edge of a card, so the cards stay calm), and a plain-words name per action kind.
 * Full class strings are listed so Tailwind keeps them.
 */
export interface AgentLook {
  icon: string;
  /** icon tile: tinted background + icon colour */
  tile: string;
  /** thin top edge of the card */
  edge: string;
  /** small dot in filters and charts */
  dot: string;
}

const look = (icon: string, tile: string, edge: string, dot: string): AgentLook => ({ icon, tile, edge, dot });

export const AGENT_LOOK: Record<string, AgentLook> = {
  lead_followup: look('person_search', 'bg-emerald-900/40 text-emerald-300', 'bg-emerald-400', 'bg-emerald-400'),
  engagement_responder: look('forum', 'bg-sky-900/40 text-sky-300', 'bg-sky-400', 'bg-sky-400'),
  ads_watchdog: look('monitoring', 'bg-amber-900/40 text-amber-300', 'bg-amber-400', 'bg-amber-400'),
  campaign_planner: look('campaign', 'bg-purple-900/40 text-purple-300', 'bg-purple-400', 'bg-purple-400'),
  creative_studio: look('palette', 'bg-rose-900/40 text-rose-300', 'bg-rose-400', 'bg-rose-400'),
  compliance_guard: look('verified_user', 'bg-emerald-900/40 text-emerald-300', 'bg-emerald-500', 'bg-emerald-500'),
  content_scheduler: look('calendar_month', 'bg-sky-900/40 text-sky-300', 'bg-sky-500', 'bg-sky-500'),
  reporter: look('summarize', 'bg-purple-900/40 text-purple-300', 'bg-purple-500', 'bg-purple-500'),
  funnel_roi: look('filter_alt', 'bg-amber-900/40 text-amber-300', 'bg-gold', 'bg-gold'),
  ops_watchdog: look('health_and_safety', 'bg-rose-900/40 text-rose-300', 'bg-rose-500', 'bg-rose-500'),
  lead_catcher: look('person_add', 'bg-emerald-900/40 text-emerald-300', 'bg-gold', 'bg-gold'),
  content_calendar: look('event_note', 'bg-sky-900/40 text-sky-300', 'bg-gold', 'bg-gold'),
  follow_through: look('task_alt', 'bg-purple-900/40 text-purple-300', 'bg-gold', 'bg-gold'),
  goal_keeper: look('flag', 'bg-amber-900/40 text-amber-300', 'bg-amber-500', 'bg-amber-500'),
  link_keeper: look('link', 'bg-sky-900/40 text-sky-300', 'bg-cyan-400', 'bg-cyan-400'),
  ad_launcher: look('rocket_launch', 'bg-purple-900/40 text-purple-300', 'bg-fuchsia-400', 'bg-fuchsia-400'),
  dm_responder: look('chat', 'bg-emerald-900/40 text-emerald-300', 'bg-teal-400', 'bg-teal-400'),
};
export const DEFAULT_LOOK = look('smart_toy', 'bg-slate-800 text-slate-300', 'bg-slate-500', 'bg-slate-500');
export const lookOf = (agentKey: string): AgentLook => AGENT_LOOK[agentKey] ?? DEFAULT_LOOK;

/** Action kinds in plain words, grouped into the "type" filter of the inbox. */
export const KIND_INFO: Record<string, { label: string; group: KindGroup; icon: string }> = {
  notify: { label: msg('Alert'), group: 'alerts', icon: 'notifications' },
  create_task: { label: msg('Team task'), group: 'tasks', icon: 'task_alt' },
  reply_instagram_comment: { label: msg('Public reply'), group: 'replies', icon: 'reply' },
  reply_facebook_comment: { label: msg('Public reply'), group: 'replies', icon: 'reply' },
  send_private_reply: { label: msg('Private message'), group: 'messages', icon: 'send' },
  send_instagram_dm: { label: msg('Instagram DM'), group: 'messages', icon: 'send' },
  hide_comment: { label: msg('Hide comment'), group: 'replies', icon: 'visibility_off' },
  convert_to_lead: { label: msg('New lead'), group: 'tasks', icon: 'person_add' },
  create_call_task: { label: msg('Call task'), group: 'tasks', icon: 'call' },
  assign_lead: { label: msg('Assign lead'), group: 'tasks', icon: 'assignment_ind' },
  mark_handover: { label: msg('Hand-over'), group: 'tasks', icon: 'handshake' },
  schedule_instagram_post: { label: msg('Instagram post'), group: 'posts', icon: 'photo_camera' },
  schedule_facebook_post: { label: msg('Facebook post'), group: 'posts', icon: 'thumb_up' },
  share_content_plan: { label: msg('Content plan'), group: 'posts', icon: 'event_note' },
  change_budget: { label: msg('Budget change'), group: 'ads', icon: 'currency_rupee' },
  pause_ad: { label: msg('Pause ad'), group: 'ads', icon: 'pause_circle' },
  resume_ad: { label: msg('Resume ad'), group: 'ads', icon: 'play_circle' },
  create_campaign_draft: { label: msg('Campaign draft'), group: 'ads', icon: 'campaign' },
  add_draft_variant: { label: msg('Ad variant'), group: 'ads', icon: 'auto_awesome' },
  send_email_report: { label: msg('Email report'), group: 'reports', icon: 'mail' },
  update_tracker_sheet: { label: msg('Tracker sheet'), group: 'reports', icon: 'table_chart' },
  import_funnel_outcomes: { label: msg('Funnel import'), group: 'reports', icon: 'upload_file' },
  flag_content: { label: msg('Compliance flag'), group: 'alerts', icon: 'flag' },
  block_action: { label: msg('Compliance block'), group: 'alerts', icon: 'block' },
  propose_kb_change: { label: msg('Knowledge change'), group: 'knowledge', icon: 'menu_book' },
  write_post_caption: { label: msg('Post caption'), group: 'posts', icon: 'edit_note' },
  send_dm_reply: { label: msg('DM reply'), group: 'messages', icon: 'chat' },
  launch_campaign_draft: { label: msg('Launch (paused)'), group: 'ads', icon: 'rocket_launch' },
};

export type KindGroup = 'alerts' | 'replies' | 'messages' | 'posts' | 'ads' | 'reports' | 'tasks' | 'knowledge' | 'other';
export const KIND_GROUPS: { value: KindGroup; label: string; icon: string }[] = [
  { value: 'messages', label: msg('Messages'), icon: 'send' },
  { value: 'replies', label: msg('Comment replies'), icon: 'reply' },
  { value: 'posts', label: msg('Posts & plans'), icon: 'photo_library' },
  { value: 'ads', label: msg('Ads & budget'), icon: 'campaign' },
  { value: 'reports', label: msg('Reports'), icon: 'summarize' },
  { value: 'tasks', label: msg('Tasks & leads'), icon: 'task_alt' },
  { value: 'alerts', label: msg('Alerts'), icon: 'notifications' },
  { value: 'knowledge', label: msg('Knowledge changes'), icon: 'menu_book' },
];
export const kindInfo = (kind: string) => KIND_INFO[kind] ?? { label: kind, group: 'other' as KindGroup, icon: 'bolt' };
