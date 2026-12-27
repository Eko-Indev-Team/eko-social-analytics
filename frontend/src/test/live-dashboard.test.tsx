/**
 * Unit 11 (METRICS-1 Wave 1) in api mode (mocked fetch, synthetic data): a live workspace's dashboard reads
 * /dashboard/metrics, /growth and /best-posts. Each account is its own card (reach is never added across them), views
 * are never shown as ad impressions, a partial sum names what is missing, a missing number says why instead of 0, ads are
 * grouped per currency and labelled lifetime, and leads say when the total may count one person twice.
 * A demo workspace keeps the sample dashboard and never calls the live endpoints.
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';
import type { AdsCurrencyKpis, DashMetric, DashboardMetrics, OrganicSourceKpis } from '@/types/dashboard';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 8000 });
preloadPages(() => import('@/pages/DashboardPage'));

const me = (isDemo: boolean) => ({
  user: { id: 'usr_1', name: 'Test User', email: 'user@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Test User', email: 'user@example.test', role: 'Viewer', access: 'Viewer', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace', isDemo },
  role: 'Viewer',
  permissions: ['read'],
  csrfToken: 'csrf-test-token',
  session: { id: 's1', createdAt: '2026-11-01T00:00:00Z', lastSeenAt: '2026-11-01T00:00:00Z', idleExpiresAt: '2026-11-01T02:00:00Z', absoluteExpiresAt: '2026-11-02T00:00:00Z' },
});

const json = (code: number, body: unknown) => new Response(JSON.stringify(body), { status: code, headers: { 'Content-Type': 'application/json' } });
const AT = '2026-12-17T05:00:00Z';
const rep = (value: number, extra: Partial<DashMetric> = {}): DashMetric => ({ value, status: 'reported', stale: false, capturedAt: AT, reason: null, missing: [], ...extra });
const una = (reason: DashMetric['reason']): DashMetric => ({ value: null, status: 'unavailable', stale: false, capturedAt: null, reason, missing: [] });
const period = { days: 28, dateFrom: '2026-11-19', dateTo: '2026-12-16', timezone: 'Asia/Kolkata' };

const IG: OrganicSourceKpis = {
  platform: 'instagram', accountId: 'igc_1', name: '@eko_one',
  followers: rep(1200), newFollowers: una('not_collected'), reach: rep(5000), views: rep(9000), interactions: rep(200), engagementRate: rep(4),
};
const FB: OrganicSourceKpis = {
  platform: 'facebook', accountId: 'fbp_1', name: 'Synthetic Page One',
  followers: rep(3100, { stale: true, capturedAt: '2026-12-10T05:00:00Z' }),
  newFollowers: rep(40, { status: 'partial', missing: [{ platform: 'facebook', accountId: 'fbp_1', name: 'Synthetic Page One', reason: 'not_synced' }] }),
  reach: una('not_additive'), views: rep(1400), interactions: rep(77), engagementRate: una('not_additive'),
};
const ads = (currency: string | null, spend: number): AdsCurrencyKpis => ({
  currency, ads: 2, spend: rep(spend), impressions: rep(40000), clicks: rep(400), ctrAllClicks: rep(1), cpcAllClicks: rep(spend / 400),
  leadAdSpend: rep(600), adLeads: rep(3), costPerAdLead: rep(200),
});
const METRICS: DashboardMetrics = {
  platform: 'all', period, adsPeriod: 'lifetime',
  sources: [
    { platform: 'instagram', accountId: 'igc_1', name: '@eko_one', status: 'connected', lastSyncedAt: AT, stale: false },
    { platform: 'facebook', accountId: 'fbp_1', name: 'Synthetic Page One', status: 'connected', lastSyncedAt: AT, stale: false },
  ],
  organic: [IG, FB],
  ads: [ads('INR', 1000), ads('USD', 50)],
  leads: {
    total: rep(9), totalIsUpperBound: true, instagramConversations: rep(5), adLeadSubmissions: rep(5), adLeadPeople: rep(4),
    duplicateSubmissions: rep(1), adLeadsFacebook: rep(1), adLeadsInstagram: rep(2), adLeadsPlatformUnknown: rep(1), stronglyQualified: rep(1),
  },
};
const GROWTH = {
  period,
  series: [{ platform: 'instagram', accountId: 'igc_1', name: '@eko_one', metric: 'reach', points: [{ date: '2026-12-15', value: null }, { date: '2026-12-16', value: 300 }] }],
};
const BEST = {
  period, metric: 'reach',
  platforms: [
    { platform: 'instagram', excluded: 1, notApplicable: false, items: [{ id: 'm2', platform: 'instagram', accountName: '@eko_one', caption: 'CSP camp reel', thumbnailUrl: null, permalink: null, postedAt: AT, metricValue: 900, capturedAt: AT }] },
    { platform: 'facebook', excluded: 0, notApplicable: false, items: [{ id: 'p1', platform: 'facebook', accountName: 'Synthetic Page One', caption: 'Page post', thumbnailUrl: null, permalink: null, postedAt: AT, metricValue: 700, capturedAt: AT }] },
  ],
};

function mockFetch(isDemo: boolean, metrics: DashboardMetrics = METRICS) {
  const calls: URL[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input));
    calls.push(url);
    if (url.pathname.endsWith('/auth/me')) return json(200, me(isDemo));
    if (url.pathname.endsWith('/dashboard/metrics')) return json(200, metrics);
    if (url.pathname.endsWith('/dashboard/growth')) return json(200, GROWTH);
    if (url.pathname.endsWith('/dashboard/best-posts')) return json(200, BEST);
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

describe('live dashboard numbers', () => {
  it('shows one card per account, never a combined reach, and states the period', async () => {
    mockFetch(false);
    renderRoute('/dashboard');
    const ig = await screen.findByTestId('dash-source-instagram');
    const fb = screen.getByTestId('dash-source-facebook');
    expect(within(within(ig).getByTestId('dash-reach')).getByText('5,000')).toBeInTheDocument();
    expect(within(fb).getByTestId('dash-reach')).toHaveAttribute('data-metric-status', 'unavailable');
    expect(within(within(fb).getByTestId('dash-reach')).getByText('Not added up: one person can be counted on several days')).toBeInTheDocument();
    expect(screen.queryByText('5,040')).not.toBeInTheDocument();
    expect(screen.getByTestId('dash-period')).toHaveTextContent('28 complete days, Asia/Kolkata');
  });

  it('labels organic views apart from ad impressions', async () => {
    mockFetch(false);
    renderRoute('/dashboard');
    const fb = await screen.findByTestId('dash-source-facebook');
    expect(within(fb).getByText('Views / impressions (Facebook)')).toBeInTheDocument();
    const inr = screen.getAllByTestId('dash-ads').find((el) => el.dataset.currency === 'INR')!;
    expect(within(inr).getByText('Ad impressions')).toBeInTheDocument();
    expect(screen.queryByText('49,000')).not.toBeInTheDocument(); // 9,000 views + 40,000 impressions is never shown
  });

  it('names what a partial sum misses, says why a number is missing, and marks old values', async () => {
    mockFetch(false);
    renderRoute('/dashboard');
    const fb = await screen.findByTestId('dash-source-facebook');
    expect(within(fb).getByTestId('dash-new-followers')).toHaveAttribute('data-metric-status', 'partial');
    expect(within(fb).getByText('Partial: missing Synthetic Page One')).toBeInTheDocument();
    expect(within(fb).getByText(/As of/)).toBeInTheDocument();
    const ig = screen.getByTestId('dash-source-instagram');
    expect(within(ig).getByTestId('dash-new-followers')).toHaveAttribute('data-metric-status', 'unavailable');
    expect(within(ig).getByText('Meta did not return this number')).toBeInTheDocument();
  });

  it('keeps each currency apart and labels ads as lifetime', async () => {
    mockFetch(false);
    renderRoute('/dashboard');
    const cards = await screen.findAllByTestId('dash-ads');
    expect(cards.map((c) => c.dataset.currency)).toEqual(['INR', 'USD']);
    expect(within(cards[0]).getByText('Meta ads in INR')).toBeInTheDocument();
    expect(within(cards[1]).getByText('Meta ads in USD')).toBeInTheDocument();
    expect(within(cards[0]).getByText('Lifetime')).toBeInTheDocument();
    expect(within(within(cards[0]).getByTestId('dash-spend')).getByText(/^₹\s?1,000$/)).toBeInTheDocument();
    expect(within(within(cards[1]).getByTestId('dash-spend')).getByText(/\$\s?50$/)).toBeInTheDocument();
    expect(screen.queryByText(/1,050/)).not.toBeInTheDocument();
  });

  it('says when the lead total may count one person twice and how many repeats were merged', async () => {
    mockFetch(false);
    renderRoute('/dashboard');
    expect(await screen.findByText(/The total may count one person twice \(Instagram and a lead form\)\./)).toBeInTheDocument();
    expect(screen.getByText(/1 repeat form submissions by the same people are counted once\./)).toBeInTheDocument();
  });

  it('asks the server for the chosen period and never for the legacy summary', async () => {
    const calls = mockFetch(false);
    renderRoute('/dashboard');
    await screen.findByTestId('live-dashboard');
    fireEvent.click(screen.getByRole('tab', { name: '7 days' }));
    await waitFor(() => expect(calls.some((u) => u.pathname.endsWith('/dashboard/metrics') && u.searchParams.get('days') === '7')).toBe(true));
    expect(calls.some((u) => u.pathname.endsWith('/dashboard/summary'))).toBe(false);
  });
  it('names the sources that are not connected when only some are', async () => {
    mockFetch(false, { ...METRICS, sources: [{ platform: 'meta_ads', accountId: 'act_1', name: 'Synthetic ads', status: 'synced', lastSyncedAt: AT, stale: false }], organic: [] });
    renderRoute('/dashboard');
    expect(await screen.findByText('Not connected: Instagram, Facebook Page')).toBeInTheDocument();
    expect(screen.getByText('These numbers are left empty, not guessed. Connect them to see real numbers.')).toBeInTheDocument();
    expect(screen.queryByText('Nothing connected yet')).not.toBeInTheDocument();
  });
});

describe('live growth and best posts', () => {
  it('draws each account on its own and says how many days are gaps', async () => {
    mockFetch(false);
    renderRoute('/dashboard');
    expect(await screen.findByTestId('dash-growth-instagram-reach')).toBeInTheDocument();
    expect(screen.getByText('1 of 2 days have no value from Meta (gaps, not zeros).')).toBeInTheDocument();
  });

  it('ranks each platform separately and counts posts without the number', async () => {
    mockFetch(false);
    renderRoute('/dashboard');
    const ig = await screen.findByTestId('dash-best-instagram');
    expect(within(ig).getByText('CSP camp reel')).toBeInTheDocument();
    expect(within(ig).getByText('1 posts without this number from Meta are not ranked.')).toBeInTheDocument();
    expect(within(screen.getByTestId('dash-best-facebook')).getByText('Page post')).toBeInTheDocument();
  });
});

describe('demo workspace', () => {
  it('keeps the sample dashboard and never calls the live endpoints', async () => {
    const calls = mockFetch(true);
    renderRoute('/dashboard');
    await waitFor(() => expect(calls.some((u) => u.pathname.endsWith('/dashboard/summary'))).toBe(true));
    expect(calls.some((u) => /\/dashboard\/(metrics|growth|best-posts)$/.test(u.pathname))).toBe(false);
    expect(screen.queryByTestId('live-dashboard')).not.toBeInTheDocument();
  });
});
