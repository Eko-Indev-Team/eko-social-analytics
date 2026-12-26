/**
 * P2-2 in api mode (mocked fetch, synthetic data): the bell and the notification centre show the server's real
 * notifications and counts, read state goes to the server, links stay inside NADIA, older pages load on demand, and
 * each member manages their own preferences (the workspace part needs settings:manage). E-mail is never claimed.
 */
vi.mock('@/lib/config', () => ({
  config: {
    dataSource: 'api',
    apiBaseUrl: 'http://api.test/api/v1',
    demoLatencyMs: 0,
    allowedEmailDomains: ['example.test'],
  },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { act, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { TopBar } from '@/components/layout/TopBar';
import { safeHref } from '@/features/notifications/notificationMeta';
import { UNREAD_POLL_MS } from '@/features/notifications/useUnreadPolling';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';
import NotificationsPage from '@/pages/NotificationsPage';
import type { MemberNotificationPreferences, NotificationItem } from '@/types/notifications';

configure({ asyncUtilTimeout: 8000 });

const me = (permissions: string[]) => ({
  user: { id: 'usr_1', name: 'Test User', email: 'user@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Test User', email: 'user@example.test', role: 'Member', access: 'Viewer', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace', isDemo: false },
  role: 'Viewer',
  permissions,
  csrfToken: 'csrf-test-token',
  session: { id: 's1', createdAt: '2026-11-01T00:00:00Z', lastSeenAt: '2026-11-01T00:00:00Z', idleExpiresAt: '2026-11-01T02:00:00Z', absoluteExpiresAt: '2026-11-02T00:00:00Z', current: true },
});
const VIEWER = ['read', 'notifications:read_state'];
const OWNER = ['read', 'notifications:read_state', 'write', 'settings:manage', 'accounts:manage'];

const item = (id: string, over: Partial<NotificationItem> = {}): NotificationItem => ({
  id,
  category: 'account',
  priority: 'high',
  title: `Sync failed for @brand ${id}`,
  body: 'The latest sync failed. The data already in NADIA was kept.',
  timeLabel: '5m ago',
  timestampLabel: 'Dec 14, 2026 • 10:00 IST',
  group: 'today',
  read: false,
  href: '/accounts',
  icon: 'sync_problem',
  tone: 'amber',
  badge: { label: 'NADIA', tone: 'amber', dot: true },
  tags: [{ label: 'NADIA' }],
  primaryAction: { label: 'View accounts', href: '/accounts' },
  secondaryAction: { label: 'Dismiss', kind: 'dismiss' },
  meta: [],
  createdAt: '2026-12-14T10:00:00+05:30',
  scope: 'personal',
  eventType: 'sync.failed',
  ...over,
});

const MY_PREFS: MemberNotificationPreferences = {
  categories: { campaigns: true, leads: true, content: true, account: true, ai: true, reports: true, security: true, system: true },
  mandatory: ['security'],
  workspaceOff: ['reports'],
  email: { enabled: false, available: false, unavailableReason: 'disabled' },
};
const WS_PREFS = {
  channels: { inApp: true, emailDigest: false },
  thresholds: { tokenExpiryDays: 7, leadScore: 'high', sentimentSpikePct: 15 },
  categories: { campaigns: true, leads: true, content: true, account: true, ai: true, reports: false },
};

const json = (code: number, body: unknown) => new Response(JSON.stringify(body), { status: code, headers: { 'Content-Type': 'application/json' } });
type Handler = (url: string, init?: RequestInit) => { status?: number; body?: unknown } | undefined;

function mockFetch(permissions: string[], handler: Handler = () => undefined) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, init });
      if (url.endsWith('/auth/me')) return json(200, me(permissions));
      const r = handler(url, init);
      if (r) return json(r.status ?? 200, r.body);
      if (url.endsWith('/connections')) return json(200, { connections: [], connected: 0, synced: 0 });
      if (url.endsWith('/notifications/unread-count')) return json(200, 0);
      if (/\/notifications(\?|$)/.test(url)) return json(200, []);
      if (url.endsWith('/notifications/preferences/me')) return json(200, MY_PREFS);
      if (url.endsWith('/notifications/preferences')) return json(200, WS_PREFS);
      return json(404, { error: { code: 'not_found', message: 'Not found' } });
    }),
  );
  return calls;
}

const method = (c: { init?: RequestInit }) => (c.init?.method ?? 'GET').toUpperCase();

function renderPage(element: JSX.Element = <NotificationsPage />) {
  const router = createMemoryRouter(
    withProviders([
      { path: '/notifications', element },
      { path: '/accounts', element: <p>Accounts screen</p> },
    ]),
    { initialEntries: ['/notifications'] },
  );
  render(<RouterProvider router={router} />);
  return router;
}

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('notification centre (api mode)', () => {
  it('shows an honest empty state for a live workspace with no notifications', async () => {
    const calls = mockFetch(VIEWER);
    renderPage();
    expect(await screen.findByText('All caught up')).toBeInTheDocument();
    expect(screen.getByText('0 unread')).toBeInTheDocument();
    expect(calls.some((c) => /\/notifications$/.test(c.url))).toBe(true);
    expect(screen.queryByText(/Sample|sample data/)).not.toBeInTheDocument();
  });

  it('lists real notifications with severity, unread markers and relative time, and sends read state to the server', async () => {
    const calls = mockFetch(VIEWER, (url, init) => {
      if (/\/notifications$/.test(url) && method({ init }) === 'GET') return { body: [item('ntf_1'), item('ntf_2', { read: true, priority: 'urgent', category: 'security', title: 'Your password was changed' })] };
      if (url.endsWith('/notifications/ntf_1') && method({ init }) === 'PATCH') return { body: item('ntf_1', { read: true }) };
      if (url.endsWith('/notifications/mark-all-read')) return { body: 2 };
      return undefined;
    });
    renderPage();
    const card = (await screen.findByRole('article', { name: 'Unread: Sync failed for @brand ntf_1' })) as HTMLElement;
    expect(within(card).getByText('High priority')).toBeInTheDocument();
    expect(within(card).getByText('5m ago')).toBeInTheDocument();
    expect(screen.getByRole('article', { name: 'Your password was changed' })).toBeInTheDocument();
    expect(screen.getByText('1 unread')).toBeInTheDocument();

    fireEvent.click(within(card).getByRole('button', { name: 'Mark as read: Sync failed for @brand ntf_1' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/notifications/ntf_1') && method(c) === 'PATCH')).toBe(true));
    const patch = calls.find((c) => c.url.endsWith('/notifications/ntf_1') && method(c) === 'PATCH')!;
    expect(JSON.parse(String(patch.init?.body))).toEqual({ read: true });

    fireEvent.click(screen.getByRole('button', { name: 'Mark all as read' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/notifications/mark-all-read') && method(c) === 'POST')).toBe(true));
  });

  it('filters by type and read state', async () => {
    mockFetch(VIEWER, (url) =>
      /\/notifications$/.test(url) ? { body: [item('ntf_a'), item('ntf_b', { category: 'security', title: 'Security alert', read: true })] } : undefined,
    );
    renderPage();
    await screen.findByText('Security alert');
    fireEvent.change(screen.getByRole('combobox', { name: 'Type' }), { target: { value: 'security' } });
    expect(screen.getByText('Security alert')).toBeInTheDocument();
    expect(screen.queryByText('Sync failed for @brand ntf_a')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'Type' }), { target: { value: 'all' } });
    fireEvent.click(screen.getByRole('tab', { name: /Unread/ }));
    expect(screen.getByText('Sync failed for @brand ntf_a')).toBeInTheDocument();
    expect(screen.queryByText('Security alert')).not.toBeInTheDocument();
  });

  it('shows the error state when the server fails', async () => {
    mockFetch(VIEWER, (url) => (/\/notifications$/.test(url) ? { status: 500, body: { error: { code: 'internal', message: 'Server error' } } } : undefined));
    renderPage();
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.queryByText('All caught up')).not.toBeInTheDocument();
  });

  it('follows only internal links', async () => {
    mockFetch(VIEWER, (url) =>
      /\/notifications$/.test(url)
        ? { body: [item('ntf_evil', { title: 'Evil link', href: 'https://evil.example/x' }), item('ntf_ok', { title: 'Good link', read: true })] }
        : undefined,
    );
    const router = renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Evil link' }));
    await act(async () => undefined);
    expect(router.state.location.pathname).toBe('/notifications');
    fireEvent.click(screen.getByRole('button', { name: 'Good link' }));
    expect(await screen.findByText('Accounts screen')).toBeInTheDocument();
    for (const bad of ['https://x.test', '//evil.test', 'javascript:alert(1)', '/a\\b', '/x:y']) expect(safeHref(bad)).toBeUndefined();
    expect(safeHref('/accounts/live/igc_1?tab=sync')).toBe('/accounts/live/igc_1?tab=sync');
  });

  it('loads older pages on demand without repeating items', async () => {
    const first = Array.from({ length: 50 }, (_, i) => item(`ntf_p1_${i}`, { read: true }));
    const calls = mockFetch(VIEWER, (url) => {
      if (/\/notifications$/.test(url)) return { body: first };
      if (url.includes('/notifications?page=2')) return { body: [item('ntf_p1_49', { read: true }), item('ntf_p2_0', { read: true, title: 'Oldest one' })] };
      return undefined;
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Load older notifications' }));
    expect(await screen.findByText('Oldest one')).toBeInTheDocument();
    expect(calls.some((c) => c.url.endsWith('/notifications?page=2&pageSize=50'))).toBe(true);
    expect(screen.getAllByRole('article')).toHaveLength(51);
    expect(screen.queryByRole('button', { name: 'Load older notifications' })).not.toBeInTheDocument();
  });

  it('drops the previous identity’s notifications when the cache is cleared', async () => {
    let body: NotificationItem[] = [item('ntf_old', { title: 'Previous member notice' })];
    mockFetch(VIEWER, (url) => (/\/notifications$/.test(url) ? { body } : undefined));
    renderPage();
    await screen.findByText('Previous member notice');
    body = [item('ntf_new', { title: 'Next member notice' })];
    await act(async () => clearQueryCache());
    expect(await screen.findByText('Next member notice')).toBeInTheDocument();
    expect(screen.queryByText('Previous member notice')).not.toBeInTheDocument();
  });
});

describe('notification preferences (api mode)', () => {
  it('lets any member set their own alerts, without claiming e-mail or touching workspace settings', async () => {
    const calls = mockFetch(VIEWER, (url, init) =>
      url.endsWith('/notifications/preferences/me') && method({ init }) === 'PUT' ? { body: { ...MY_PREFS, email: { ...MY_PREFS.email, enabled: true } } } : undefined,
    );
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Settings' }));
    const drawer = within(await screen.findByRole('region', { name: 'Your alerts' }));
    expect(drawer.getByText('Always on')).toBeInTheDocument(); // security
    expect(drawer.getByText('Off for the whole workspace')).toBeInTheDocument(); // reports
    expect(drawer.getByText('Email sending is not set up for this workspace. Your choice is saved.')).toBeInTheDocument();
    expect(screen.queryByText('For the whole workspace')).not.toBeInTheDocument();
    expect(calls.some((c) => c.url.endsWith('/notifications/preferences'))).toBe(false);

    fireEvent.click(drawer.getByRole('checkbox', { name: /Campaigns/ }));
    fireEvent.click(drawer.getByRole('checkbox', { name: /Email me too/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/notifications/preferences/me') && method(c) === 'PUT')).toBe(true));
    const put = calls.find((c) => c.url.endsWith('/notifications/preferences/me') && method(c) === 'PUT')!;
    const sent = JSON.parse(String(put.init?.body));
    expect(sent.emailEnabled).toBe(true);
    expect(sent.categories.campaigns).toBe(false);
    expect(calls.some((c) => c.url.endsWith('/notifications/preferences') && method(c) === 'PUT')).toBe(false);
  });

  it('shows workspace settings to members who can manage them', async () => {
    const calls = mockFetch(OWNER);
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Settings' }));
    expect(await screen.findByText('For the whole workspace')).toBeInTheDocument();
    expect(screen.getByText('The daily email summary is not sent yet. Your choice is saved.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.filter((c) => method(c) === 'PUT').map((c) => c.url.replace('http://api.test/api/v1', ''))).toEqual(['/notifications/preferences', '/notifications/preferences/me']));
  });

  it('says so when the member’s settings cannot be loaded', async () => {
    mockFetch(VIEWER, (url) => (url.endsWith('/notifications/preferences/me') ? { status: 500, body: { error: { code: 'internal', message: 'x' } } } : undefined));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Settings' }));
    expect(await screen.findByText('Your settings could not be loaded. Try again.')).toBeInTheDocument();
  });
});

describe('header bell (api mode)', () => {
  it('shows the server’s unread count and refreshes it while the tab is visible', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    let count = 3;
    const calls = mockFetch(VIEWER, (url) => (url.endsWith('/notifications/unread-count') ? { body: count } : undefined));
    renderPage(<TopBar />);
    expect(await screen.findByRole('button', { name: 'Notifications (3 unread)' })).toBeInTheDocument();
    count = 120;
    await act(async () => vi.advanceTimersByTime(UNREAD_POLL_MS));
    const bell = await screen.findByRole('button', { name: 'Notifications (120 unread)' });
    expect(within(bell).getByText('99+')).toBeInTheDocument();
    expect(calls.filter((c) => c.url.endsWith('/notifications/unread-count')).length).toBeGreaterThanOrEqual(2);
  });
});
