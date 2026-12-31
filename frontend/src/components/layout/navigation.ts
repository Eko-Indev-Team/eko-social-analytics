import { msg } from '@/i18n/I18nContext';

/** Sidebar structure — mirrors the SideNavBar shared component in the Stitch export. */
export interface NavItem {
  label: string;
  to: string;
  icon: string;
  iconClassName?: string;
  /** Active only on this exact path (not its sub-pages). */
  end?: boolean;
  badge?: { kind: 'count'; key: 'comments' | 'leads' | 'messages' } | { kind: 'ai' };
  /** Shown only to members with this permission. */
  permission?: 'messages:read';
}

export interface NavSection {
  label?: string;
  items: NavItem[];
}

export const mainNav: NavSection[] = [
  {
    // Facebook + Instagram together: campaigns (organic plans and Meta ads in one flow), all leads, all comments.
    label: msg('Main'),
    items: [
      { label: msg('Dashboard'), to: '/dashboard', icon: 'dashboard' },
      { label: msg('Campaigns'), to: '/campaigns', icon: 'campaign' },
      // One composer for both: write once, post on Facebook, Instagram or both.
      { label: msg('Create post'), to: '/publishing/create', icon: 'edit_square' },
      { label: msg('Leads'), to: '/leads', icon: 'contact_page', badge: { kind: 'count', key: 'leads' } },
      { label: msg('Comments'), to: '/comments', icon: 'chat_bubble', badge: { kind: 'count', key: 'comments' } },
      // P1-1: Messenger + Instagram Direct conversations (human replies only).
      { label: msg('Messages'), to: '/messages', icon: 'forum', badge: { kind: 'count', key: 'messages' }, permission: 'messages:read' },
    ],
  },
  {
    label: msg('Facebook'),
    items: [
      { label: msg('Facebook Page'), to: '/facebook', icon: 'thumb_up' },
      { label: msg('Facebook posts'), to: '/facebook/posts', icon: 'post_add' },
    ],
  },
  {
    label: msg('Instagram'),
    items: [
      { label: msg('Content'), to: '/content', icon: 'movie' },
      { label: msg('Publish'), to: '/instagram/publish', icon: 'send' },
      // Facebook + Instagram posts, scheduled, repeating and published, in one calendar.
      { label: msg('Calendar'), to: '/publishing/calendar', icon: 'calendar_month' },
      { label: msg('Audience'), to: '/audience', icon: 'group' },
    ],
  },
  {
    // One tile for the Meta ads reports (spend, performance, experiments, sign-ups); creating ads lives in Campaigns.
    label: msg('Ads'),
    items: [{ label: msg('Ads'), to: '/ads', icon: 'ads_click' }],
  },
  {
    label: msg('Intelligence'),
    items: [{ label: msg('AI insights'), to: '/ai-insights', icon: 'auto_awesome', badge: { kind: 'ai' } }],
  },
  {
    // NADIA agents (docs/AGENTS_PLAN.md): settings, the approval inbox, run history and metrics.
    label: msg('Agents'),
    items: [
      { label: msg('Agents'), to: '/agents', icon: 'smart_toy', end: true },
      { label: msg('Inbox'), to: '/agents/inbox', icon: 'inbox' },
      { label: msg('Activity'), to: '/agents/runs', icon: 'timeline' },
      { label: msg('Metrics'), to: '/agents/metrics', icon: 'monitoring' },
    ],
  },
  {
    label: msg('Reporting'),
    items: [{ label: msg('Reports'), to: '/reports', icon: 'assessment' }],
  },
];

export const footerNav: NavItem[] = [
  { label: msg('Activity log'), to: '/activity', icon: 'history' },
];
