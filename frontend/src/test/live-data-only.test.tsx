/**
 * Live build only shows real data (api mode, mocked fetch): no sample text on the dashboard, no sample account routes,
 * and Kiosk Application Form applicants on the Leads page with an honest "not connected" state. (Comments, Content,
 * Audience and Reports: see the note in the suite.)
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0 },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { configure, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';
import type { IntegrationStatus, LiveComments } from '@/types/instagram';
import type { UnifiedLeadsPage } from '@/types/unifiedLeads';

configure({ asyncUtilTimeout: 15000 });

const ME = {
  user: { id: 'usr_1', name: 'Test Owner', email: 'owner@example.test', isPlatformAdmin: false },
  member: { id: 'usr-mansi', name: 'Test Owner', email: 'owner@example.test', role: 'Head of Growth', access: 'Owner', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace' },
  role: 'Owner',
  permissions: ['read', 'notifications:read_state', 'write', 'settings:manage', 'team:manage', 'accounts:manage', 'admins:manage', 'ads:leads'],
  csrfToken: 'csrf-test-token',
  session: { id: 'ses_1', createdAt: '2026-10-11T00:00:00Z', lastSeenAt: '2026-10-11T00:00:00Z', idleExpiresAt: '2026-10-11T02:00:00Z', absoluteExpiresAt: '2026-10-12T00:00:00Z', current: true },
};

const STATUS_ON: IntegrationStatus = { provider: 'instagram_login', enabled: true, missingConfig: [], apiVersion: 'v26.0', requestedScopes: ['instagram_business_basic'], canManage: true, connectedAccounts: 1 };

const CONNECTION = {
  id: 'igc_abc123', source: 'instagram_api', igUserId: '1784', username: 'eko_live_test', name: 'Eko Live', accountType: 'BUSINESS',
  profilePictureUrl: null, followersCount: 1200, followsCount: 10, mediaCount: 1, status: 'connected',
  grantedScopes: ['instagram_business_basic', 'instagram_business_manage_comments'], connectedAt: '2026-10-11T08:00:00Z',
  tokenExpiresAt: '2026-12-10T08:00:00Z', lastSyncedAt: '2026-10-11T09:00:00Z', lastSyncAttemptAt: '2026-10-11T09:00:00Z',
  lastSyncStatus: 'success', lastErrorCode: null, lastErrorMessage: null, insightsAvailable: true, commentsAvailable: true,
};

const MEDIA = [{
  id: 'igm_1', igMediaId: 'm1', mediaType: 'VIDEO', mediaProductType: 'REELS', caption: 'Become an Eko agent', permalink: 'https://instagram.com/reel/m1',
  thumbnailUrl: null, mediaUrl: null, postedAt: '2026-10-05T10:00:00Z', likeCount: 12, commentsCount: 1, removed: false,
  insights: [{ metric: 'views', value: 900, status: 'ok', period: 'lifetime', capturedAt: '2026-10-11T09:00:00Z' }],
  insightsCapturedAt: '2026-10-11T09:00:00Z',
}];

const STATS = { total: 1, last7Days: 1, replies: 0, hidden: 0, aiLabelled: 1, positive: 1, neutral: 0, negative: 0, leadSignals: 1, posts: 1 };
const LIVE_COMMENTS: LiveComments = {
  items: [{
    id: 'igcm_1', igCommentId: 'c1', accountId: CONNECTION.id, accountUsername: 'eko_live_test', mediaId: 'igm_1', mediaCaption: 'Become an Eko agent',
    mediaPermalink: 'https://instagram.com/reel/m1', mediaType: 'VIDEO', mediaThumbnailUrl: null, parentIgCommentId: null,
    text: 'How do I apply for this?', username: 'shop_owner_1', likeCount: 0, hidden: false, commentedAt: '2026-10-10T09:00:00Z',
    ai: { classificationId: 'cls_1', sentiment: 'positive', intent: 'lead', leadSignal: true, priority: 'high', reviewStatus: 'unreviewed' },
  }],
  total: 1, stats: STATS, posts: [{ mediaId: 'igm_1', caption: 'Become an Eko agent', comments: 1 }],
  connectedAccounts: 1, commentsPermission: true, lastSyncedAt: '2026-10-11T09:00:00Z',
};

const KIOSK_PAGE: UnifiedLeadsPage = {
  items: [{
    id: 'kiosk:sig_1', kind: 'kiosk', platform: null, name: 'Kiosk Applicant', phoneMasked: '•••••• 1501', location: null, pincode: null,
    sourceLabel: 'Kiosk form', campaignId: null, campaignName: 'Gujarat reels', adName: null, createdAt: '2026-10-10T09:00:00Z',
    status: null, qualificationStatus: null,
  }],
  total: 1, counts: { all: 1, facebook: 0, instagram: 0, kiosk: 1 }, kioskConfigured: true,
};
const KIOSK_OFF: UnifiedLeadsPage = { items: [], total: 0, counts: { all: 0, facebook: 0, instagram: 0, kiosk: 0 }, kioskConfigured: false };

const json = (status: number, body?: unknown) => new Response(body === undefined ? null : JSON.stringify(body), { status });
const err = (status: number, code: string, message: string) => json(status, { error: { code, message, details: {} } });

function stubApi(opts: { status?: IntegrationStatus; comments?: LiveComments; leads?: UnifiedLeadsPage } = {}) {
  const status = opts.status ?? STATUS_ON;
  const connected = status.connectedAccounts > 0;
  const fn = vi.fn((url: string) => {
    const path = url.replace('http://api.test/api/v1', '').split('?')[0];
    if (path === '/auth/me') return Promise.resolve(json(200, ME));
    if (path === '/integrations/instagram/status') return Promise.resolve(json(200, status));
    if (path === '/integrations/instagram/accounts') return Promise.resolve(json(200, connected ? [CONNECTION] : []));
    if (path === `/integrations/instagram/accounts/${CONNECTION.id}`) return Promise.resolve(json(200, CONNECTION));
    if (path.endsWith('/media')) return Promise.resolve(json(200, MEDIA));
    if (path.endsWith('/history')) return Promise.resolve(json(200, { source: 'instagram_api', days: 90, firstObservationAt: null, series: [], note: '' }));
    if (path === '/comments/live') return Promise.resolve(json(200, opts.comments ?? LIVE_COMMENTS));
    if (path === '/leads/unified') return Promise.resolve(json(200, opts.leads ?? KIOSK_OFF));
    // Legacy sample endpoints are 404 for a real workspace: the live pages must never call them.
    if (path.startsWith('/accounts/') || path === '/audience/summary' || path === '/insights/overview') return Promise.resolve(err(404, 'not_found', 'Not found'));
    return Promise.resolve(err(503, 'unavailable', 'not under test'));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

const calledPaths = (fn: ReturnType<typeof stubApi>) => fn.mock.calls.map(([u]) => String(u).replace('http://api.test/api/v1', '').split('?')[0]);

function renderAt(path: string) {
  const router = createMemoryRouter(withProviders(routes), { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

describe('live build shows only real data', () => {
  beforeEach(() => {
    clearQueryCache();
    setCsrfToken(null);
  });
  afterEach(() => vi.unstubAllGlobals());

  // Comments, Content, Audience and Reports in a live workspace are V1's live pages (routes: LiveOrSample). They are
  // covered by synced-content-comments, live-audience, live-reports and live-data-isolation tests.

  it('Dashboard: no sample-data sentence and no sample account calls', async () => {
    const fetchMock = stubApi();
    renderAt('/dashboard');
    expect(await screen.findByText('Live numbers from Instagram, updated at each sync.')).toBeInTheDocument();
    expect(screen.queryByText(/the rest of this page uses sample data/i)).not.toBeInTheDocument();
    expect(calledPaths(fetchMock).some((p) => p.includes('acc-ekoindia'))).toBe(false);
  });

  it('sends old sample account links back to Accounts', async () => {
    stubApi();
    const router = renderAt('/accounts/acc-ekoindia');
    await waitFor(() => expect(router.state.location.pathname).toBe('/accounts'));
  });

  it('Leads: Kiosk form tab lists applicants with a masked phone', async () => {
    const fetchMock = stubApi({ leads: KIOSK_PAGE });
    renderAt('/leads?platform=kiosk');
    expect(await screen.findByText('Kiosk Applicant')).toBeInTheDocument();
    expect(screen.getByText('•••••• 1501')).toBeInTheDocument();
    expect(screen.getAllByText('Kiosk form').length).toBeGreaterThan(0);
    const call = fetchMock.mock.calls.map(([u]) => String(u)).find((u) => u.includes('/leads/unified'))!;
    expect(call).toContain('platform=kiosk');
  });

  it('Leads: says when the Kiosk Application Form is not connected', async () => {
    stubApi({ leads: KIOSK_OFF });
    renderAt('/leads?platform=kiosk');
    expect(await screen.findByText('Kiosk form is not connected yet')).toBeInTheDocument();
  });
});
