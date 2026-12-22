/**
 * Batch 14 (P1-2) in api mode (mocked fetch, synthetic data): a live workspace's Audience screen reads only
 * `/audience/live`, shows each account separately, never fills missing figures with 0 and never shows the sample
 * demographics. A demo workspace keeps the sample screen and never calls the live endpoint.
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { configure, fireEvent, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';
import type { LiveAudience, LiveAudienceAccount } from '@/types/audienceLive';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 8000 });
preloadPages(() => import('@/features/audience/live/LiveAudiencePage'));

const me = (isDemo: boolean) => ({
  user: { id: 'usr_1', name: 'Test User', email: 'user@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Test User', email: 'user@example.test', role: 'Viewer', access: 'Viewer', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace', isDemo },
  role: 'Viewer',
  permissions: ['read'],
  csrfToken: 'csrf-test-token',
  session: { id: 's1', createdAt: '2026-11-01T00:00:00Z', lastSeenAt: '2026-11-01T00:00:00Z', idleExpiresAt: '2026-11-01T02:00:00Z', absoluteExpiresAt: '2026-11-02T00:00:00Z', current: true },
});
const json = (code: number, body: unknown) => new Response(JSON.stringify(body), { status: code, headers: { 'Content-Type': 'application/json' } });

const days = (n: number, values: Record<number, number>) =>
  Array.from({ length: n }, (_, i) => ({ date: new Date(Date.UTC(2026, 10, 19 + i)).toISOString(), value: values[i] ?? null }));

const ONE: LiveAudienceAccount = {
  id: 'igc_1', username: 'eko_india', name: 'Eko India', profilePictureUrl: null, followersCount: 1250, followsCount: 12,
  profileFetchedAt: '2026-12-16T05:00:00Z', lastSyncedAt: '2026-12-16T05:00:00Z',
  followerChange: { status: 'ok', value: 50, fromDate: '2026-12-01T00:00:00Z', toDate: '2026-12-16T00:00:00Z', reason: null },
  followerSeries: days(28, { 12: 1200, 27: 1250 }), observedDays: 2,
  demographics: { status: 'not_synced', reason: 'not synced' },
};
const TWO: LiveAudienceAccount = {
  ...ONE, id: 'igc_2', username: 'eko_two', followersCount: null, followsCount: null,
  followerChange: { status: 'unavailable', value: null, fromDate: null, toDate: null, reason: 'Needs two days' },
  followerSeries: days(28, {}), observedDays: 0,
};
const body = (accounts: LiveAudienceAccount[], syncedAt: string | null = '2026-12-16T05:00:00Z'): LiveAudience =>
  ({ source: 'instagram_api', days: 28, syncedAt, accounts, note: '' });

function mockFetch(isDemo: boolean, live: (u: URL) => unknown) {
  const calls: URL[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input));
    calls.push(url);
    if (url.pathname.endsWith('/auth/me')) return json(200, me(isDemo));
    if (url.pathname.endsWith('/audience/live')) return json(200, live(url));
    if (url.pathname.endsWith('/connections')) return json(200, { connections: [], connected: 0, synced: 0 });
    if (/\/(campaigns|notifications)$/.test(url.pathname)) return json(200, []);
    return json(404, { error: { code: 'not_found', message: 'Not found' } });
  }));
  return calls;
}
const renderRoute = (path: string) => render(<RouterProvider router={createMemoryRouter(withProviders(routes), { initialEntries: [path] })} />);

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('live Audience (Batch 14, P1-2)', () => {
  it('shows each account separately with synced figures, "Not reported" instead of 0 and no sample demographics', async () => {
    const calls = mockFetch(false, () => body([ONE, TWO]));
    renderRoute('/audience');
    const one = await screen.findByTestId('live-audience-igc_1');
    expect(within(one).getByText('1,250')).toBeInTheDocument();
    expect(within(one).getByText('+50')).toBeInTheDocument();
    const two = screen.getByTestId('live-audience-igc_2');
    expect(within(two).getAllByText('Not reported')).toHaveLength(2);
    expect(within(two).getByText('Not enough syncs yet')).toBeInTheDocument();
    expect(within(two).queryByText('0')).not.toBeInTheDocument();
    expect(screen.queryByText('1,250 + ')).not.toBeInTheDocument();
    expect(screen.getAllByText(/Demographics \(age, gender, location\) are not synced yet/)).toHaveLength(2);
    expect(screen.queryByText(/Sample data|October 2024/)).not.toBeInTheDocument();
    expect(calls.some((u) => u.pathname.endsWith('/audience/summary') || u.pathname.endsWith('/audience/intelligence'))).toBe(false);
  });

  it('sends the chosen period to the server', async () => {
    const calls = mockFetch(false, () => body([ONE]));
    renderRoute('/audience');
    await screen.findByTestId('live-audience-igc_1');
    fireEvent.click(screen.getByRole('tab', { name: '90 days' }));
    await vi.waitFor(() => expect(calls.some((u) => u.pathname.endsWith('/audience/live') && u.searchParams.get('days') === '90')).toBe(true), { timeout: 15000 });
  });

  it('with no connected account shows an empty state, never numbers', async () => {
    mockFetch(false, () => body([], null));
    renderRoute('/audience');
    expect(await screen.findByTestId('live-audience')).toBeInTheDocument();
    await vi.waitFor(() => expect(screen.queryByTestId('live-audience-igc_1')).not.toBeInTheDocument(), { timeout: 15000 });
    expect(screen.queryByText(/^\d[\d,]*$/)).not.toBeInTheDocument();
  });

  it('a demo workspace keeps the sample screen and never calls the live endpoint', async () => {
    const calls = mockFetch(true, () => body([ONE]));
    renderRoute('/audience');
    await vi.waitFor(() => expect(calls.some((u) => u.pathname.includes('/audience/'))).toBe(true), { timeout: 15000 });
    expect(calls.some((u) => u.pathname.endsWith('/audience/live'))).toBe(false);
    expect(screen.queryByTestId('live-audience')).not.toBeInTheDocument();
  });
});

describe('live Instagram account route (Batch 14, P1-2)', () => {
  it('opens the synced account page instead of the sample one', async () => {
    mockFetch(false, () => body([]));
    const router = createMemoryRouter(withProviders(routes), { initialEntries: ['/accounts/igc_1'] });
    render(<RouterProvider router={router} />);
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/accounts/live/igc_1'), { timeout: 15000 });
  });

  it('a demo workspace keeps the sample account page', async () => {
    mockFetch(true, () => body([]));
    const router = createMemoryRouter(withProviders(routes), { initialEntries: ['/accounts/acc-1'] });
    render(<RouterProvider router={router} />);
    await new Promise((r) => setTimeout(r, 300));
    expect(router.state.location.pathname).toBe('/accounts/acc-1');
  });
});
