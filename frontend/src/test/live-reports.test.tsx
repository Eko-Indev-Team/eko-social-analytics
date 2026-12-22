/**
 * Batch 14 (P1-2) in api mode (mocked fetch, synthetic data): a live workspace's Reports list and report detail read only
 * `/reports/live` (computed by the server from synced data), never the sample saved reports; missing figures are never 0.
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
import type { DashMetric } from '@/types/dashboard';
import type { LiveReport } from '@/types/reportsLive';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 8000 });
preloadPages(() => import('@/features/reports/live/LiveReports'));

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

const ok = (value: number): DashMetric => ({ value, status: 'reported', stale: false, capturedAt: null, reason: null, missing: [] });
const na: DashMetric = { value: null, status: 'unavailable', stale: false, capturedAt: null, reason: 'not_synced', missing: [] };
const zero = ok(0);
const LEADS = { total: ok(7), totalIsUpperBound: false, instagramConversations: ok(2), adLeadSubmissions: ok(5), adLeadPeople: ok(5),
  duplicateSubmissions: zero, adLeadsFacebook: ok(3), adLeadsInstagram: ok(2), adLeadsPlatformUnknown: zero, stronglyQualified: ok(1) };
const PERIOD = { days: 28, dateFrom: '2026-11-19', dateTo: '2026-12-16', timezone: 'Asia/Kolkata' };
const READY: LiveReport = {
  kind: 'performance_summary', status: 'ready', period: PERIOD, generatedAt: '2026-12-17T06:30:00Z',
  sources: [{ platform: 'facebook', accountId: 'fbp_1', name: 'Eko India', status: 'connected', lastSyncedAt: '2026-12-17T05:00:00Z', stale: false }],
  organic: [{ platform: 'facebook', accountId: 'fbp_1', name: 'Eko India', followers: ok(4321), newFollowers: ok(87), reach: na, views: na,
    interactions: ok(140), engagementRate: na }],
  ads: { dayBasis: 'ad_account_timezone', complete: true, groups: [{ currency: 'INR', accountIds: ['act_1'], coverage: 'full',
    metrics: { impressions: 98765, clicks: 432, linkClicks: 300, leads: 21, spend: 5400.5, ctr: 0.44, cpc: 12.5, cpm: 54.68, cpl: 257.17,
      reach: null, reachStatus: 'not_additive', daysWithData: 28 } }] },
  leads: LEADS, note: '',
};
const NO_DATA: LiveReport = { ...READY, status: 'no_data', sources: [], organic: [], ads: { dayBasis: 'ad_account_timezone', complete: false, groups: [] } };

function mockFetch(isDemo: boolean, report: LiveReport, csv = 'section,source\n') {
  const calls: URL[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input));
    calls.push(url);
    if (url.pathname.endsWith('/auth/me')) return json(200, me(isDemo));
    if (url.pathname.endsWith('/reports/live')) return json(200, report);
    if (url.pathname.endsWith('/reports/live.csv'))
      return new Response(csv, { status: 200, headers: { 'Content-Type': 'text/csv', 'Content-Disposition': 'attachment; filename="nadia-performance.csv"' } });
    if (url.pathname.endsWith('/reports/saved-live')) return json(200, []);
    if (url.pathname.endsWith('/connections')) return json(200, { connections: [], connected: 0, synced: 0 });
    if (/\/(campaigns|notifications|reports)$/.test(url.pathname)) return json(200, []);
    return json(404, { error: { code: 'not_found', message: 'Not found' } });
  }));
  return calls;
}
const renderAt = (path: string) => {
  const router = createMemoryRouter(withProviders(routes), { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
};

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('live Reports (Batch 14, P1-2)', () => {
  it('lists the server-computed performance reports and never the sample saved reports', async () => {
    const calls = mockFetch(false, READY);
    const router = renderAt('/reports');
    expect(await screen.findByTestId('live-reports')).toBeInTheDocument();
    expect(await screen.findByText(/No saved reports yet/, undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(calls.some((u) => /\/reports(\/reference)?$/.test(u.pathname))).toBe(false);
    fireEvent.click(screen.getAllByRole('link', { name: /Open report/ })[1]);
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/reports/performance-28'), { timeout: 15000 });
  });

  it('shows the report figures as the server sent them, "—" for missing ones, and downloads the server CSV', async () => {
    const calls = mockFetch(false, READY);
    Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }); // jsdom has neither (this file only)
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderAt('/reports/performance-28');
    const fb = await screen.findByTestId('dash-source-facebook');
    expect(within(within(fb).getByTestId('dash-interactions')).getByText('140')).toBeInTheDocument();
    expect(within(fb).getByTestId('dash-reach')).toHaveAttribute('data-metric-status', 'unavailable');
    expect(within(screen.getByTestId('live-report-ads')).getByText(/98,765|98.8K/)).toBeInTheDocument();
    expect(within(screen.getByTestId('dash-leads-total')).getByText('7')).toBeInTheDocument();
    expect(calls.some((u) => u.pathname.endsWith('/reports/live') && u.searchParams.get('days') === '28')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /Download CSV/ }));
    await vi.waitFor(() => expect(calls.some((u) => u.pathname.endsWith('/reports/live.csv') && u.searchParams.get('days') === '28')).toBe(true), { timeout: 15000 });
    await vi.waitFor(() => expect(click).toHaveBeenCalled(), { timeout: 15000 });
    click.mockRestore();
  });

  it('with nothing synced shows an empty state, no figures and no download', async () => {
    mockFetch(false, NO_DATA);
    renderAt('/reports/performance-7');
    expect(await screen.findByTestId('live-report-generated')).toBeInTheDocument();
    expect(screen.queryByTestId('dash-leads-total')).not.toBeInTheDocument();
    expect(screen.queryByTestId('live-report-ads')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Download CSV/ })).not.toBeInTheDocument();
  });

  it('an unknown report id goes back to the list', async () => {
    mockFetch(false, READY);
    const router = renderAt('/reports/rep-2025-1');
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/reports'), { timeout: 15000 });
  });

  it('a demo workspace keeps the sample reports and never calls the live report', async () => {
    const calls = mockFetch(true, READY);
    renderAt('/reports');
    await vi.waitFor(() => expect(calls.some((u) => u.pathname.endsWith('/reports'))).toBe(true), { timeout: 15000 });
    expect(calls.some((u) => u.pathname.includes('/reports/live'))).toBe(false);
    expect(screen.queryByTestId('live-reports')).not.toBeInTheDocument();
  });
});
