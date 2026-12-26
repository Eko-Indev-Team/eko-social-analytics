/**
 * P0-4 / X-9 in api mode (mocked fetch, synthetic data): a live workspace never requests or shows sample views and
 * says which honest state it is in; a demo workspace keeps them; the header sync syncs live connections only; a cache
 * clear (sign-in, sign-out, workspace change) drops responses that belong to the previous workspace.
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

import { act, configure, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { PreviewStateProvider } from '@/app/PreviewStateContext';
import { routes } from '@/app/routes';
import { TopBar } from '@/components/layout/TopBar';
import { ActivityKpiStrip } from '@/features/activity/ActivityKpiStrip';
import { liveDataKind, LiveDataUnavailable } from '@/features/live/SeededView';
import { workspaceModeOf } from '@/features/live/workspaceMode';
import { clearQueryCache, useQuery } from '@/hooks/useQuery';
import { ApiError, setCsrfToken } from '@/lib/api/client';
import type { ActivitySummary } from '@/types/activity';
import type { LiveConnections } from '@/types/connections';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 8000 });
preloadPages(() => import('@/pages/DashboardPage'));

const me = (isDemo: boolean | undefined) => ({
  user: { id: 'usr_1', name: 'Test User', email: 'user@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Test User', email: 'user@example.test', role: 'Owner', access: 'Owner', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace', ...(isDemo === undefined ? {} : { isDemo }) },
  role: 'Owner',
  permissions: ['read', 'write', 'accounts:manage', 'facebook:publish'],
  csrfToken: 'csrf-test-token',
  session: {
    id: 's1',
    createdAt: '2026-11-01T00:00:00Z',
    lastSeenAt: '2026-11-01T00:00:00Z',
    idleExpiresAt: '2026-11-01T02:00:00Z',
    absoluteExpiresAt: '2026-11-02T00:00:00Z',
    current: true,
  },
});

const NONE: LiveConnections = { connections: [], connected: 0, synced: 0 };
const PENDING: LiveConnections = {
  connections: [{ platform: 'instagram', id: 'igc_1', name: '@real_brand', status: 'connected', lastSyncedAt: null, lastSyncStatus: null }],
  connected: 1,
  synced: 0,
};
const SYNCED: LiveConnections = {
  connections: [{ ...PENDING.connections[0], lastSyncedAt: '2026-12-01T10:00:00Z', lastSyncStatus: 'success' }],
  connected: 1,
  synced: 1,
};

const json = (code: number, body: unknown) =>
  new Response(JSON.stringify(body), { status: code, headers: { 'Content-Type': 'application/json' } });

type Handler = (url: string, init?: RequestInit) => { status?: number; body?: unknown } | undefined;

/** Paths only a sample view requests. None of them may be called in a live workspace. */
const SAMPLE_PATHS = [
  '/accounts/acc-ekoindia/overview',
  '/accounts/acc-ekoindia/trends',
  '/dashboard/executive-brief',
  '/audience/summary',
  '/comments/summary',
  '/leads/summary',
  '/accounts/summary',
  '/insights/overview',
];

function mockFetch(isDemo: boolean | undefined, handler: Handler = () => undefined) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, init });
      if (url.endsWith('/auth/me')) return json(200, me(isDemo));
      const r = handler(url, init);
      if (r) return json(r.status ?? 200, r.body);
      if (url.endsWith('/connections')) return json(200, NONE);
      if (SAMPLE_PATHS.some((p) => url.endsWith(p)) && !isDemo)
        return json(409, { error: { code: 'data_unavailable', message: 'not available', details: { view: 'x' } } });
      if (/\/(campaigns|notifications)(\?|$)/.test(url)) return json(200, []);
      return json(404, { error: { code: 'not_found', message: 'Not found' } });
    }),
  );
  return calls;
}

const sampleCalls = (calls: { url: string }[]) => calls.map((c) => c.url).filter((u) => SAMPLE_PATHS.some((p) => u.endsWith(p)));

function renderRoute(path: string) {
  const router = createMemoryRouter(withProviders(routes), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('workspace mode', () => {
  it('is decided by the server, and an unknown mode is treated as live', () => {
    expect(workspaceModeOf('demo', undefined)).toBe('demo-build');
    expect(workspaceModeOf('api', true)).toBe('demo-workspace');
    expect(workspaceModeOf('api', false)).toBe('live');
    expect(workspaceModeOf('api', undefined)).toBe('live');
  });

  it('names the honest state of a live view', () => {
    expect(liveDataKind('loading', undefined, undefined)).toBe('loading');
    expect(liveDataKind('success', NONE, undefined)).toBe('no_connection');
    expect(liveDataKind('success', PENDING, undefined)).toBe('sync_pending');
    expect(liveDataKind('success', SYNCED, undefined)).toBe('not_available_yet');
    expect(liveDataKind('error', undefined, new ApiError('Forbidden', 403, 'forbidden'))).toBe('permission');
    expect(liveDataKind('error', undefined, new ApiError('Boom', 500, 'internal'))).toBe('error');
  });
});

describe('honest states in a live workspace', () => {
  it.each([
    [NONE, 'No connected accounts', 'no_connection'],
    [PENDING, 'Waiting for the first sync', 'sync_pending'],
    [SYNCED, 'Not available yet', 'not_available_yet'],
  ])('shows %#: %s', async (connections, title, kind) => {
    mockFetch(false, (url) => (url.endsWith('/connections') ? { body: connections } : undefined));
    renderAt('/x', <LiveDataUnavailable view="Best posts" />);
    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.getByTestId('live-data-unavailable')).toHaveAttribute('data-kind', kind);
  });

  it('shows a permission state and an API failure state, never sample numbers', async () => {
    mockFetch(false, (url) => (url.endsWith('/connections') ? { status: 403, body: { error: { code: 'forbidden', message: 'No access' } } } : undefined));
    const { unmount } = renderAt('/x', <LiveDataUnavailable view="Best posts" />);
    expect(await screen.findByText('You do not have permission')).toBeInTheDocument();
    unmount();
    clearQueryCache();
    mockFetch(false, (url) => (url.endsWith('/connections') ? { status: 500, body: { error: { code: 'internal', message: 'Server error' } } } : undefined));
    renderAt('/x', <LiveDataUnavailable view="Best posts" />);
    expect(await screen.findByText('Could not check your connected accounts')).toBeInTheDocument();
  });
});

describe('dashboard', () => {
  it('in a live workspace requests no sample view and shows the honest state instead', async () => {
    const M = (value: number | null, status = value === null ? 'unavailable' : 'reported') => ({ value, status, stale: false, capturedAt: null, reason: value === null ? 'not_synced' : null, missing: [] });
    const period = { days: 28, dateFrom: '2026-11-19', dateTo: '2026-12-16', timezone: 'Asia/Kolkata' };
    const calls = mockFetch(false, (url) => {
      // The real server's shapes for a live workspace with nothing connected (backend test_live_dashboard_keeps_missing_apart_from_zero).
      if (url.includes('/dashboard/metrics'))
        return {
          body: {
            platform: 'all', period, sources: [], organic: [], ads: [], adsPeriod: 'lifetime',
            leads: {
              total: M(0), totalIsUpperBound: false, instagramConversations: M(0), adLeadSubmissions: M(0), adLeadPeople: M(0),
              duplicateSubmissions: M(0), adLeadsFacebook: M(0), adLeadsInstagram: M(0), adLeadsPlatformUnknown: M(0), stronglyQualified: M(0),
            },
          },
        };
      if (url.includes('/dashboard/growth')) return { body: { period, series: [] } };
      if (url.includes('/dashboard/best-posts')) return { body: { period, metric: 'reach', platforms: [] } };
    });
    renderRoute('/dashboard');
    // Audience still has no real-data version: it says why it is empty. The AI summary is the live note that sends
    // people to AI insights (AI-made insights only), never a sample summary.
    await waitFor(() => expect(screen.getAllByTestId('live-data-unavailable')).toHaveLength(1));
    expect(screen.getByRole('link', { name: /open ai insights/i })).toHaveAttribute('href', '/ai-insights');
    expect(screen.getAllByTestId('live-data-unavailable').every((el) => el.dataset.kind === 'no_connection')).toBe(true);
    // Growth and best posts are real now (Unit 11): their honest empty states, read from the live endpoints.
    expect(await screen.findByText('Nothing connected yet')).toBeInTheDocument();
    expect(await screen.findByText('No growth data yet')).toBeInTheDocument();
    expect(await screen.findByText('No posts in this period')).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes('/dashboard/metrics?platform=all&days=28'))).toBe(true);
    // The legacy sample summary is never requested by a live workspace.
    expect(calls.some((c) => c.url.includes('/dashboard/summary'))).toBe(false);
    expect(screen.queryByText('Unexpected Application Error!')).not.toBeInTheDocument();
    expect(sampleCalls(calls)).toEqual([]);
    expect(screen.queryByText('@ekoindia')).not.toBeInTheDocument();
  });

  it('in a demo workspace keeps the sample sections', async () => {
    const calls = mockFetch(true);
    renderRoute('/dashboard');
    await waitFor(() => expect(sampleCalls(calls)).toEqual(expect.arrayContaining([expect.stringContaining('/dashboard/executive-brief')])));
    expect(screen.queryByTestId('live-data-unavailable')).not.toBeInTheDocument();
  });
});

describe('former sample-only screens', () => {
  // /content and /content/:id read synced data since Unit 10 (src/test/synced-content-comments.test.tsx); /audience,
  // /reports and /reports/:id since Batch 14 (src/test/live-audience.test.tsx, src/test/live-reports.test.tsx).
  it.each([
    ['/audience', 'live-audience'],
    ['/reports', 'live-reports'],
    ['/reports/performance-28', 'live-report'],
  ])('%s shows the live screen in a live workspace and never requests a sample endpoint', async (path, testId) => {
    const calls = mockFetch(false);
    renderRoute(path);
    expect(await screen.findByTestId(testId)).toBeInTheDocument();
    expect(sampleCalls(calls)).toEqual([]);
    const paths = calls.map((c) => new URL(c.url).pathname);
    expect(paths.filter((p) => /\/(audience\/(summary|intelligence)|reports(\/reference|\/rep-[^/]+)?)$/.test(p))).toEqual([]);
  });
});

describe('header sync (X-9)', () => {
  it('syncs live connections, says when nothing is connected, and never touches a sample account', async () => {
    const calls = mockFetch(false, (url, init) => {
      if (url.endsWith('/connections/sync-all') && init?.method === 'POST')
        return { status: 202, body: { queued: [], skipped: [], queuedCount: 0, total: 0, noConnections: true } };
    });
    renderAt('/dashboard', <TopBar />);
    expect(await screen.findByText('No connected accounts')).toBeInTheDocument(); // the tooltip label, from the server
    fireEvent.click(screen.getByRole('button', { name: /Sync now/ }));
    expect(await screen.findByText('Connect an Instagram account or Facebook Page first. Nothing was synced.')).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes('/accounts/acc-ekoindia'))).toBe(false);
    expect(calls.some((c) => c.url.endsWith('/accounts'))).toBe(false); // no sample account list in a live workspace
  });

  it('reports queued and skipped connections', async () => {
    mockFetch(false, (url, init) => {
      if (url.endsWith('/connections')) return { body: SYNCED };
      if (url.endsWith('/connections/sync-all') && init?.method === 'POST')
        return {
          status: 202,
          body: {
            queued: [{ platform: 'instagram', id: 'igc_1', name: '@real_brand', jobId: 'job_1', deduplicated: false }],
            skipped: [{ platform: 'facebook', id: 'fbpg_1', name: 'Real Page', reason: 'integration_not_configured', message: 'Facebook is not set up.' }],
            queuedCount: 1,
            total: 2,
            noConnections: false,
          },
        };
    });
    renderAt('/dashboard', <TopBar />);
    await screen.findByText(/Last synced/);
    fireEvent.click(screen.getByRole('button', { name: /Sync now/ }));
    expect(await screen.findByText('1 of 2 connected accounts are syncing. 1 could not sync: Facebook is not set up.')).toBeInTheDocument();
  });

  it('shows an API failure as an error, not as a refresh', async () => {
    mockFetch(false, (url, init) => {
      if (url.endsWith('/connections/sync-all') && init?.method === 'POST') return { status: 500, body: { error: { code: 'internal', message: 'Server error' } } };
    });
    renderAt('/dashboard', <TopBar />);
    await screen.findByText('No connected accounts');
    fireEvent.click(screen.getByRole('button', { name: /Sync now/ }));
    expect(await screen.findByText('Could not start the sync')).toBeInTheDocument();
    expect(screen.queryByText('Sample data refreshed')).not.toBeInTheDocument();
  });
});

describe('header date range', () => {
  it('shows no sample-period presets in a live workspace and keeps them in a demo workspace', async () => {
    mockFetch(false);
    const { unmount } = renderAt('/dashboard', <TopBar />);
    await screen.findByText('No connected accounts');
    expect(screen.queryByRole('button', { name: /^Date range/ })).not.toBeInTheDocument();
    unmount();
    clearQueryCache();
    mockFetch(true);
    renderAt('/dashboard', <TopBar />);
    fireEvent.click(await screen.findByRole('button', { name: /^Date range/ }));
    fireEvent.click(await screen.findByText('Last 7 days: Oct 25 – Oct 31, 2024'));
    expect(await screen.findByText('Sample data covers Oct 1 – Oct 31, 2024 only')).toBeInTheDocument();
  });
});

describe('cache isolation', () => {
  /** A fetcher whose calls stay pending until the test settles them, in any order. */
  function deferred() {
    const pending: { resolve: (v: string) => void }[] = [];
    const fetcher = vi.fn(() => new Promise<string>((resolve) => pending.push({ resolve })));
    return { fetcher, pending };
  }
  // Only the cache is under test here: no auth provider (whose own sign-in also clears the cache).
  const renderBare = (ui: JSX.Element) => render(<MemoryRouter><PreviewStateProvider>{ui}</PreviewStateProvider></MemoryRouter>);
  function Probe({ id, fetcher }: { id: string; fetcher: () => Promise<string> }) {
    const q = useQuery(`isolation:${id}`, fetcher);
    return <p data-testid={id}>{q.data ?? 'none'}</p>;
  }

  it('drops a response that arrives after the cache was cleared and shows only the new identity\'s answer', async () => {
    const { fetcher, pending } = deferred();
    renderBare(<Probe id="a" fetcher={fetcher} />);
    await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
    act(() => clearQueryCache()); // the identity changes while the old request is in flight
    expect(fetcher).toHaveBeenCalledTimes(2); // asked again, for the new identity
    await act(async () => pending[0].resolve('workspace A secret'));
    expect(screen.getByTestId('a')).toHaveTextContent('none'); // never shown, not even briefly
    await act(async () => pending[1].resolve('workspace B data'));
    expect(screen.getByTestId('a')).toHaveTextContent('workspace B data');
  });

  it('wipes data already on screen the moment the cache is cleared', async () => {
    const { fetcher, pending } = deferred();
    renderBare(<Probe id="b" fetcher={fetcher} />);
    await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
    await act(async () => pending[0].resolve('workspace A secret'));
    expect(screen.getByTestId('b')).toHaveTextContent('workspace A secret');
    act(() => clearQueryCache()); // sign-out, or sign-in as someone else
    expect(screen.getByTestId('b')).toHaveTextContent('none');
  });

  it('keeps several requests in flight across two switches apart', async () => {
    const one = deferred();
    const two = deferred();
    renderBare((
      <>
        <Probe id="c1" fetcher={one.fetcher} />
        <Probe id="c2" fetcher={two.fetcher} />
      </>
    ));
    await waitFor(() => expect(one.fetcher).toHaveBeenCalledTimes(1));
    act(() => clearQueryCache()); // switch 1 (requests of generation 0 still pending)
    act(() => clearQueryCache()); // switch 2 (requests of generation 1 still pending)
    // Answers from both earlier generations arrive late, in reverse order: none is shown.
    await act(async () => {
      one.pending[1].resolve('gen1 one');
      two.pending[0].resolve('gen0 two');
      one.pending[0].resolve('gen0 one');
      two.pending[1].resolve('gen1 two');
    });
    expect(screen.getByTestId('c1')).toHaveTextContent('none');
    expect(screen.getByTestId('c2')).toHaveTextContent('none');
    await act(async () => {
      one.pending.at(-1)!.resolve('current one');
      two.pending.at(-1)!.resolve('current two');
    });
    expect(screen.getByTestId('c1')).toHaveTextContent('current one');
    expect(screen.getByTestId('c2')).toHaveTextContent('current two');
  });

  it('shows the next identity nothing from the previous one after sign-out and sign-in', async () => {
    let identity = 'A';
    const fetcher = vi.fn(async () => `customer list of ${identity}`);
    renderBare(<Probe id="d" fetcher={fetcher} />);
    expect(await screen.findByText('customer list of A')).toBeInTheDocument();
    identity = 'B';
    act(() => clearQueryCache());
    expect(await screen.findByText('customer list of B')).toBeInTheDocument();
    expect(screen.queryByText('customer list of A')).not.toBeInTheDocument();
  });
});

describe('zero versus missing', () => {
  const summary = (pipelineHealth: number | null): ActivitySummary => ({
    total: 0,
    previousPeriodTotal: 0,
    automated: 0,
    operator: 0,
    issues: 0,
    issuesAddressed: 0,
    activeOperators: 0,
    pipelineHealth,
  });

  it('says "no automated runs" instead of "100% healthy" when nothing ran', () => {
    mockFetch(false);
    const { unmount } = renderAt('/x', <ActivityKpiStrip summary={summary(null)} active={null} onQuickFilter={() => {}} />);
    expect(screen.getByText('Syncs, AI and scheduled jobs · no automated runs in this period')).toBeInTheDocument();
    expect(screen.queryByText(/% healthy/)).not.toBeInTheDocument();
    unmount();
    renderAt('/x', <ActivityKpiStrip summary={summary(0)} active={null} onQuickFilter={() => {}} />); // a real 0% stays a number
    expect(screen.getByText('Syncs, AI and scheduled jobs · 0.0% healthy')).toBeInTheDocument();
  });
});
