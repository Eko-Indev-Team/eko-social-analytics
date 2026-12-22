/**
 * P2-3 in api mode (mocked fetch, synthetic data): saved live reports are created, listed, opened, generated, exported
 * and scheduled through `/reports/saved-live` only; a run shows the figures the server stored; Viewers cannot change them.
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
import type { LiveReport, ReportRun, ReportRunDetail, SavedLiveReport } from '@/types/reportsLive';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 8000 });
preloadPages(() => import('@/features/reports/live/LiveReports'), () => import('@/features/reports/live/SavedLiveReports'));

const W = { timeout: 15000 };
const me = (write: boolean) => ({
  user: { id: 'usr_1', name: 'Test User', email: 'user@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Test User', email: 'user@example.test', role: write ? 'Editor' : 'Viewer', access: 'Full', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace', isDemo: false },
  role: write ? 'Editor' : 'Viewer',
  permissions: write ? ['read', 'write'] : ['read'],
  csrfToken: 'csrf-test-token',
  session: { id: 's1', createdAt: '2026-11-01T00:00:00Z', lastSeenAt: '2026-11-01T00:00:00Z', idleExpiresAt: '2026-11-01T02:00:00Z', absoluteExpiresAt: '2026-11-02T00:00:00Z', current: true },
});
const json = (code: number, body: unknown) => new Response(JSON.stringify(body), { status: code, headers: { 'Content-Type': 'application/json' } });
const ok = (value: number): DashMetric => ({ value, status: 'reported', stale: false, capturedAt: null, reason: null, missing: [] });
const na: DashMetric = { value: null, status: 'unavailable', stale: false, capturedAt: null, reason: 'not_synced', missing: [] };
const zero = ok(0);
const LEADS = { total: ok(7), totalIsUpperBound: false, instagramConversations: ok(2), adLeadSubmissions: ok(5), adLeadPeople: ok(5),
  duplicateSubmissions: zero, adLeadsFacebook: ok(3), adLeadsInstagram: ok(2), adLeadsPlatformUnknown: zero, stronglyQualified: ok(1) };
const FIGURES: LiveReport = {
  kind: 'performance_summary', status: 'ready', period: { days: 7, dateFrom: '2026-12-14', dateTo: '2026-12-20', timezone: 'Asia/Kolkata' },
  generatedAt: '2026-12-21T06:00:00Z',
  sources: [{ platform: 'facebook', accountId: 'fbp_1', name: 'Eko India', status: 'connected', lastSyncedAt: '2026-12-21T05:00:00Z', stale: false }],
  organic: [{ platform: 'facebook', accountId: 'fbp_1', name: 'Eko India', followers: ok(4321), newFollowers: ok(87), reach: na, views: na,
    interactions: ok(70), engagementRate: na }],
  ads: { dayBasis: 'ad_account_timezone', complete: false, groups: [
    { currency: 'INR', accountIds: ['act_1'], coverage: 'full', metrics: { impressions: 1000, clicks: 10, linkClicks: 8, leads: 2, spend: 500, ctr: 1, cpc: 50, cpm: 500, cpl: 250, reach: null, reachStatus: 'not_additive', daysWithData: 7 } },
    { currency: 'USD', accountIds: ['act_2'], coverage: 'partial', metrics: { impressions: 2000, clicks: 20, linkClicks: 16, leads: 1, spend: 12.5, ctr: 1, cpc: 0.63, cpm: 6.25, cpl: 12.5, reach: null, reachStatus: 'not_additive', daysWithData: 4 } },
  ] },
  leads: LEADS, note: '',
};
const RUN: ReportRun = { id: 'run_1', trigger: 'schedule', periodKey: '2026-W51', periodFrom: '2026-12-14', periodTo: '2026-12-20', status: 'ready',
  attempts: 1, error: null, requestedBy: 'Schedule', createdAt: '2026-12-21T06:00:00Z', startedAt: '2026-12-21T06:00:00Z',
  finishedAt: '2026-12-21T06:00:01Z', notifiedAt: '2026-12-21T06:00:02Z' };
const FAILED: ReportRun = { ...RUN, id: 'run_0', periodKey: '2026-W50', periodFrom: '2026-12-07', periodTo: '2026-12-13', status: 'failed', attempts: 3, notifiedAt: null };
const SAVED: SavedLiveReport = { id: 'rep_1', code: '#LIVE-001', title: 'Weekly performance', periodDays: 28, schedule: 'weekly',
  recipients: ['user@example.test'], attachments: 'both', status: 'ready', createdBy: 'Test User', createdAt: '2026-12-01T00:00:00Z', latestRun: RUN, runs: [RUN, FAILED] };
const detail = (run: ReportRun, figures: LiveReport | null): ReportRunDetail => ({
  ...run, figures,
  email: run.id === 'run_1' ? { pending: 0, sent: 1, failed: 1, attachmentsSent: 1, attachmentsLeftOut: {} } : null,
});

function mockFetch(write: boolean, list: SavedLiveReport[] = [SAVED]) {
  const calls: { method: string; url: URL; body: unknown }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : null });
    const p = url.pathname;
    if (p.endsWith('/auth/me')) return json(200, me(write));
    if (p.endsWith('/reports/saved-live') && method === 'GET') return json(200, list);
    if (p.endsWith('/reports/saved-live') && method === 'POST') return json(201, { ...SAVED, id: 'rep_new', title: 'Monthly', schedule: 'monthly' });
    if (p.endsWith('/reports/saved-live/rep_1') && method === 'GET') return json(200, SAVED);
    if (p.endsWith('/reports/saved-live/rep_new') && method === 'GET') return json(200, { ...SAVED, id: 'rep_new', title: 'Monthly', schedule: 'monthly' });
    if (p.endsWith('/runs') && method === 'POST') return json(201, detail({ ...RUN, id: 'run_2', trigger: 'manual', requestedBy: 'Test User' }, FIGURES));
    if (p.endsWith('/runs/run_1') || p.endsWith('/runs/run_2')) return json(200, detail(RUN, FIGURES));
    if (p.endsWith('/runs/run_0')) return json(200, detail(FAILED, null));
    if (p.endsWith('/runs/run_1/csv'))
      return new Response('section,metric\n', { status: 200, headers: { 'Content-Type': 'text/csv', 'Content-Disposition': 'attachment; filename="nadia-live-001.csv"' } });
    if (p.endsWith('/connections')) return json(200, { connections: [], connected: 0, synced: 0 });
    if (/\/(campaigns|notifications|reports)$/.test(p)) return json(200, []);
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

describe('saved live reports (P2-3)', () => {
  it('lists saved live reports with their state and creates a scheduled one', async () => {
    const calls = mockFetch(true);
    const router = renderAt('/reports');
    const row = await screen.findByTestId('saved-live-report-row', undefined, W);
    expect(within(row).getByText('Weekly performance')).toBeInTheDocument();
    expect(within(row).getByText('Ready')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /New saved report/ }));
    fireEvent.change(screen.getByLabelText(/Report name/), { target: { value: 'Monthly' } });
    fireEvent.change(screen.getByLabelText(/^Schedule/), { target: { value: 'monthly' } });
    fireEvent.change(screen.getByLabelText(/Recipients/), { target: { value: 'a@example.test, b@example.test' } });
    fireEvent.change(screen.getByLabelText(/Attach to scheduled e-mails/), { target: { value: 'xlsx' } });
    fireEvent.click(screen.getByRole('button', { name: /Save and generate/ }));
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/reports/saved/rep_new'), W);
    const post = calls.find((c) => c.method === 'POST' && c.url.pathname.endsWith('/reports/saved-live'));
    expect(post?.body).toEqual({ title: 'Monthly', periodDays: 28, schedule: 'monthly', recipients: ['a@example.test', 'b@example.test'], attachments: 'xlsx' });
    expect(calls.some((c) => /\/reports(\/reference)?$/.test(c.url.pathname))).toBe(false); // never the sample reports
  });

  it('shows the stored figures of the latest run, currencies apart, and downloads that run\'s CSV and Excel', async () => {
    const calls = mockFetch(true);
    Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderAt('/reports/saved/rep_1');
    const fb = await screen.findByTestId('dash-source-facebook', undefined, W);
    expect(within(within(fb).getByTestId('dash-interactions')).getByText('70')).toBeInTheDocument();
    expect(within(fb).getByTestId('dash-reach')).toHaveAttribute('data-metric-status', 'unavailable');
    const ads = screen.getByTestId('live-report-ads');
    expect(within(ads).getAllByText(/INR|₹/).length).toBeGreaterThan(0);
    expect(within(ads).getAllByText(/USD|\$/).length).toBeGreaterThan(0);
    expect(screen.getAllByTestId('report-run-row')).toHaveLength(2);
    expect(screen.getByTestId('run-email-status')).toHaveTextContent('1 accepted by the mail server (1 with files), 0 waiting, 1 not sent');
    expect(screen.getByText(/E-mail attachments: CSV and Excel/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Download CSV/ }));
    await vi.waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith('/reports/saved-live/rep_1/runs/run_1/csv'))).toBe(true), W);
    await vi.waitFor(() => expect(click).toHaveBeenCalled(), W);
    fireEvent.click(screen.getByRole('button', { name: /Download Excel/ }));
    await vi.waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith('/reports/saved-live/rep_1/runs/run_1/xlsx'))).toBe(true), W);
    click.mockRestore();
  });

  it('a failed run shows no figures and no download; Generate now starts a new run', async () => {
    const calls = mockFetch(true);
    const router = renderAt('/reports/saved/rep_1?run=run_0');
    expect(await screen.findByText(/could not be computed after 3 attempts/, undefined, W)).toBeInTheDocument();
    expect(screen.queryByTestId('dash-source-facebook')).toBeNull();
    expect(screen.queryByRole('button', { name: /Download CSV/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Download Excel/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Generate now/ }));
    await vi.waitFor(() => expect(router.state.location.search).toBe('?run=run_2'), W);
    expect(calls.some((c) => c.method === 'POST' && c.url.pathname.endsWith('/reports/saved-live/rep_1/runs'))).toBe(true);
  });

  it('Viewers can open and export but not create, generate, edit or delete', async () => {
    mockFetch(false);
    renderAt('/reports/saved/rep_1');
    await screen.findByTestId('dash-source-facebook', undefined, W);
    expect(screen.getByRole('button', { name: /Download CSV/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Download Excel/ })).toBeInTheDocument();
    for (const name of [/Generate now/, /^Edit$/, /Delete/]) expect(screen.queryByRole('button', { name })).toBeNull();
  });
});
