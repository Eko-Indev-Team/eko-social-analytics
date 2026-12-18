/**
 * ADS-DATA-1 Campaign data page in api mode (mocked fetch): campaign → ad set → ad drill-down with the date range
 * sent to the API, reach shown only for one day, and a range with no stored days shown as missing (never zero).
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { configure, fireEvent, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';
import AdsDataPage from '@/pages/ads/AdsDataPage';
import type { AdsDataAccount, AdsDataEntity, AdsDataList, RangeMetrics } from '@/types/adsData';

configure({ asyncUtilTimeout: 8000 });

const me = {
  user: { id: 'usr_1', name: 'Test User', email: 'user@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Test User', email: 'user@example.test', role: 'Viewer', access: 'Viewer', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace' },
  role: 'Viewer',
  permissions: ['read'],
  csrfToken: 'csrf-test-token',
  session: { id: 's1', createdAt: '2026-11-01T00:00:00Z', lastSeenAt: '2026-11-01T00:00:00Z', idleExpiresAt: '2026-11-01T02:00:00Z', absoluteExpiresAt: '2026-11-02T00:00:00Z', current: true },
};
const m = (over: Partial<RangeMetrics> = {}): RangeMetrics => ({
  impressions: 2800, clicks: 196, linkClicks: 140, leads: 28, spend: 287, ctr: 7, cpc: 1.46, cpm: 102.5, cpl: 10.25,
  reach: null, reachStatus: 'not_additive', daysWithData: 7, ...over,
});
const account = (over: Partial<AdsDataAccount> = {}): AdsDataAccount => ({ accountId: '100000001', currency: 'INR', state: 'complete', coverage: 'full', ...over });
const ent = (level: AdsDataEntity['level'], id: string, name: string, children: number, metrics: RangeMetrics | null = m()): AdsDataEntity => ({
  level, id, accountId: '100000001', name, status: 'ACTIVE', effectiveStatus: 'ACTIVE', lastSeenAt: '2026-12-18T00:00:00Z', children, metrics,
});
const list = (items: AdsDataEntity[], acc = account()): AdsDataList => ({ since: '2026-12-12', until: '2026-12-18', accounts: [acc], items, total: items.length });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

function mockFetch(handler: (url: string) => unknown) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    calls.push(url);
    if (url.endsWith('/auth/me')) return json(me);
    const body = handler(url);
    return body ? json(body) : json({ error: { code: 'not_found', message: 'Not found' } }, 404);
  }));
  return calls;
}

function renderAt(path: string) {
  const router = createMemoryRouter(withProviders([{ path: '/ads/data', element: <AdsDataPage /> }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('Campaign data (api mode)', () => {
  it('drills from campaigns to ad sets to ads with the chosen range', async () => {
    const calls = mockFetch((url) => {
      if (url.includes('level=campaign')) return list([ent('campaign', '7700001', 'Leads campaign', 2), ent('campaign', '7700002', 'Quiet campaign', 0, null)]);
      if (url.includes('level=adset')) return list([ent('adset', '770000101', 'Set A', 3)]);
      if (url.includes('level=ad&')) return list([ent('ad', '77000010101', 'Ad one', 0)]);
      return undefined;
    });
    renderAt('/ads/data?since=2026-12-12&until=2026-12-18');
    expect(await screen.findByText('Leads campaign')).toBeInTheDocument();
    expect(calls.some((u) => u.includes('/ads/data?level=campaign&since=2026-12-12&until=2026-12-18'))).toBe(true);
    expect(screen.getByText('Up to date')).toBeInTheDocument();
    const quiet = screen.getByText('Quiet campaign').closest('tr')!;
    expect(within(quiet).getByText('No data stored for these dates')).toBeInTheDocument();
    expect(screen.getAllByText('One day only').length).toBeGreaterThan(0); // reach is never summed over 7 days

    fireEvent.click(screen.getByText('Leads campaign'));
    expect(await screen.findByText('Set A')).toBeInTheDocument();
    expect(calls.some((u) => u.includes('level=adset') && u.includes('parentId=7700001'))).toBe(true);
    fireEvent.click(screen.getByText('Set A'));
    expect(await screen.findByText('Ad one')).toBeInTheDocument();
    expect(calls.some((u) => u.includes('level=ad&') && u.includes('parentId=770000101'))).toBe(true);
    // breadcrumb back to the campaign's ad sets
    fireEvent.click(screen.getByRole('button', { name: 'Leads campaign' }));
    expect(await screen.findByText('Set A')).toBeInTheDocument();
  });

  it('says when the range has no stored days and when the last sync was partial', async () => {
    mockFetch((url) =>
      url.includes('/ads/data?')
        ? list([ent('campaign', '7700003', 'Old campaign', 1, null)], account({ state: 'partial', coverage: 'none', problems: [{ level: 'adset', stage: 'insights', error: 'rate_limited' }] }))
        : undefined,
    );
    renderAt('/ads/data?since=2026-01-01&until=2026-01-07');
    expect(await screen.findByText('Partly synced')).toBeInTheDocument();
    expect(screen.getByText('No stored days in this range: numbers below are missing, not zero.')).toBeInTheDocument();
    expect(screen.getByText('1 parts could not be read from Meta last time.')).toBeInTheDocument();
  });
});
