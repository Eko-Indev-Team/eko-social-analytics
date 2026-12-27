/**
 * Unit 10 (P1-2 slices A + B) in api mode (mocked fetch, synthetic data): a live workspace's Content library, post
 * details and Comments read only the synced endpoints, show "Unavailable" / "Not applicable" instead of 0, show the last
 * sync time and honest empty / disconnected / error states, and send filters and paging to the server. A demo workspace
 * keeps its sample screens and never calls the synced endpoints.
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
import { syncedQueryString } from '@/services/synced';
import type { SyncedComment, SyncedContentItem, SyncedMetric, SyncSource } from '@/types/synced';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 8000 });
preloadPages(() => import('@/pages/CommentsPage'));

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
const reported = (value: number): SyncedMetric => ({ value, status: 'reported', capturedAt: '2026-12-16T06:00:00Z' });
const unavailable: SyncedMetric = { value: null, status: 'unavailable', capturedAt: null };
const na: SyncedMetric = { value: null, status: 'not_applicable', capturedAt: null };

const IG_SOURCE: SyncSource = { platform: 'instagram', id: 'igc_1', name: '@eko_india', status: 'connected', lastSyncedAt: '2026-12-16T06:00:00Z' };
const FB_SOURCE: SyncSource = { platform: 'facebook', id: 'fbp_1', name: 'Eko India', status: 'disconnected', lastSyncedAt: '2026-12-10T07:30:00Z' };

const REEL: SyncedContentItem = {
  id: 'igm_reel', platform: 'instagram', accountId: 'igc_1', accountName: '@eko_india', format: 'reel', mediaType: 'REELS',
  caption: 'Become an Eko CSP', permalink: 'https://www.instagram.com/p/x/', thumbnailUrl: null, postedAt: '2026-12-04T09:00:00Z',
  metrics: { likes: reported(120), comments: unavailable, shares: reported(0), saves: reported(11), reach: unavailable, views: reported(1500), impressions: na, totalInteractions: reported(160) },
  source: 'synced', syncedAt: '2026-12-16T06:00:00Z',
};
const FB_POST: SyncedContentItem = {
  ...REEL, id: 'fbpo_a', platform: 'facebook', accountId: 'fbp_1', accountName: 'Eko India', format: 'post', mediaType: 'added_photos',
  caption: 'CSP camp in Patna', permalink: 'https://facebook.com/a',
  metrics: { likes: reported(30), comments: reported(4), shares: unavailable, saves: na, reach: reported(900), views: na, impressions: reported(1300), totalInteractions: na },
};
const page = <T,>(items: T[], extra: object = {}) => ({
  items, total: items.length, counts: { all: items.length, instagram: 1, facebook: items.length - 1 }, page: 1, pageSize: 24,
  sources: [IG_SOURCE, FB_SOURCE], lastSyncedAt: '2026-12-16T06:00:00Z', ...extra,
});
const COMMENT: SyncedComment = {
  id: 'igcm_1', platform: 'instagram', accountId: 'igc_1', accountName: '@eko_india', text: 'How do I apply?', author: 'ramesh_k',
  fromAccount: false, isReply: false, likeCount: null, hidden: false, commentedAt: '2026-12-02T10:00:00Z',
  post: { id: 'igm_reel', caption: 'Become an Eko CSP', permalink: null, postedAt: null }, source: 'synced', syncedAt: '2026-12-16T06:00:00Z',
};
const FB_COMMENT: SyncedComment = { ...COMMENT, id: 'fbcm_1', platform: 'facebook', accountName: 'Eko India', text: 'At the block office', author: 'Eko India', fromAccount: true, isReply: true, likeCount: 3 };

type Handler = (url: URL) => { status?: number; body?: unknown } | undefined;

function mockFetch(isDemo: boolean, handler: Handler) {
  const calls: URL[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input));
    calls.push(url);
    if (url.pathname.endsWith('/auth/me')) return json(200, me(isDemo));
    const r = handler(url);
    if (r) return json(r.status ?? 200, r.body);
    if (url.pathname.endsWith('/connections')) return json(200, { connections: [], connected: 0, synced: 0 });
    if (/\/(campaigns|notifications|content|comments)$/.test(url.pathname)) return json(200, []);
    return json(404, { error: { code: 'not_found', message: 'Not found' } });
  }));
  return calls;
}

const renderRoute = (path: string) => render(<RouterProvider router={createMemoryRouter(withProviders(routes), { initialEntries: [path] })} />);
const syncedCalls = (calls: URL[]) => calls.filter((u) => u.pathname.includes('/synced'));

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('synced query string', () => {
  it('sends only set, non-default values', () => {
    expect(syncedQueryString({ platform: 'all', q: '', page: 2, hidden: false, postId: undefined })).toBe('?page=2&hidden=false');
    expect(syncedQueryString({})).toBe('');
  });
});

describe('live Content library', () => {
  it('shows synced items with reported numbers, "Unavailable" / "Not applicable" instead of 0, and the last sync', async () => {
    const calls = mockFetch(false, (u) => (u.pathname.endsWith('/content/synced') ? { body: page([REEL, FB_POST]) } : undefined));
    renderRoute('/content');
    const table = await screen.findByRole('table');
    const reel = within(table).getByRole('row', { name: 'Become an Eko CSP' });
    expect(within(reel).getByText('1,500')).toBeInTheDocument(); // views
    expect(within(reel).getByText('0')).toBeInTheDocument(); // a reported zero stays 0
    expect(within(reel).getAllByText('Unavailable')).toHaveLength(2); // comments, reach
    expect(within(reel).getByText('Not applicable')).toBeInTheDocument(); // impressions on Instagram
    expect(screen.getByTestId('synced-last-sync')).toHaveTextContent(/Last successful sync/);
    expect(screen.getByTestId('synced-stale-sources')).toHaveTextContent('Eko India');
    // Facebook's number is Meta's post media views (impressions before 2025): labelled and explained, never "Impressions" alone.
    expect(within(table).getByRole('columnheader', { name: 'Views / impressions (Facebook)' })).toBeInTheDocument();
    expect(screen.getByTestId('synced-facebook-metric-note')).toHaveTextContent(/post media views/);
    expect(screen.queryByText(/Sample data|October 2024/)).not.toBeInTheDocument();
    // Never the sample library's own requests (the header search may still list /content, which the server filters to
    // the workspace's own rows: none in a live workspace).
    expect(calls.some((u) => /\/accounts\/.+\/(overview|trends)$/.test(u.pathname))).toBe(false);
    expect(syncedCalls(calls).every((u) => u.pathname.endsWith('/content/synced'))).toBe(true);
  });

  it('sends platform, format, search, sort and paging to the server', async () => {
    const calls = mockFetch(false, (u) => (u.pathname.endsWith('/content/synced') ? { body: page([REEL, FB_POST], { total: 60 }) } : undefined));
    renderRoute('/content');
    await screen.findByRole('table');
    fireEvent.click(screen.getByRole('tab', { name: /Facebook/ }));
    fireEvent.change(screen.getByLabelText('Format'), { target: { value: 'post' } });
    fireEvent.click(await screen.findByRole('button', { name: /Reach/ }));
    await waitFor(() => {
      const last = syncedCalls(calls).at(-1)!;
      expect(last.searchParams.get('platform')).toBe('facebook');
      expect(last.searchParams.get('format')).toBe('post');
      expect(last.searchParams.get('sort')).toBe('reach');
      expect(last.searchParams.get('direction')).toBe('desc');
    });
    fireEvent.change(screen.getByLabelText('Search captions'), { target: { value: 'camp' } });
    await waitFor(() => expect(syncedCalls(calls).at(-1)!.searchParams.get('q')).toBe('camp'));
    fireEvent.click(await screen.findByRole('button', { name: '2' }));
    await waitFor(() => expect(syncedCalls(calls).at(-1)!.searchParams.get('page')).toBe('2'));
  });

  it('says "No data synced yet" with the last sync time when a connection has no rows, never numbers', async () => {
    mockFetch(false, (u) => (u.pathname.endsWith('/content/synced') ? { body: { ...page([]), counts: { all: 0, instagram: 0, facebook: 0 }, sources: [IG_SOURCE] } } : undefined));
    renderRoute('/content');
    const empty = await screen.findByTestId('synced-empty');
    expect(empty).toHaveAttribute('data-kind', 'not_synced');
    expect(empty).toHaveTextContent('No data synced yet');
    expect(empty).toHaveTextContent(/Last sync:/);
  });

  it('asks to connect an account when nothing is connected', async () => {
    mockFetch(false, (u) => (u.pathname.endsWith('/content/synced') ? { body: { ...page([]), counts: { all: 0, instagram: 0, facebook: 0 }, sources: [], lastSyncedAt: null } } : undefined));
    renderRoute('/content');
    expect(await screen.findByTestId('synced-empty')).toHaveAttribute('data-kind', 'no_connection');
  });

  it('shows an error state with a retry, not an empty library', async () => {
    mockFetch(false, (u) => (u.pathname.endsWith('/content/synced') ? { status: 500, body: { error: { code: 'internal', message: 'Server error' } } } : undefined));
    renderRoute('/content');
    expect(await screen.findByText('Could not load your synced content')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Try again/ })).toBeInTheDocument();
  });
});

describe('live post details', () => {
  it('shows the synced metrics and the Instagram insight history', async () => {
    mockFetch(false, (u) =>
      u.pathname.endsWith('/content/synced/igm_reel')
        ? { body: { item: REEL, history: [
              { metric: 'views', value: 900, status: 'reported', capturedAt: '2026-12-14T06:00:00Z' },
              { metric: 'reach', value: 700, status: 'reported', capturedAt: '2026-12-14T06:00:00Z' },
              { metric: 'views', value: 1500, status: 'reported', capturedAt: '2026-12-16T06:00:00Z' },
              { metric: 'reach', value: null, status: 'unavailable', capturedAt: '2026-12-16T06:00:00Z' },
            ], historyAvailable: true, storedComments: 3, sources: [IG_SOURCE] } }
        : undefined,
    );
    renderRoute('/content/igm_reel');
    expect(await screen.findByTestId('live-content-detail')).toBeInTheDocument();
    expect(screen.getByTestId('synced-metric-views')).toHaveTextContent('1,500');
    expect(screen.getByTestId('synced-metric-reach')).toHaveTextContent('Unavailable');
    expect(screen.getByTestId('synced-metric-impressions')).toHaveTextContent('Not applicable');
    expect(screen.getByText('900')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open on Instagram/ })).toHaveAttribute('href', 'https://www.instagram.com/p/x/');
    expect(screen.getByRole('link', { name: /View comments/ })).toHaveAttribute('href', '/comments?postId=igm_reel');
  });

  it('shows "Post not found" for an id that is not in the workspace', async () => {
    mockFetch(false, () => undefined);
    renderRoute('/content/igm_other');
    expect(await screen.findByText('Post not found')).toBeInTheDocument();
  });
});

describe('live Comments', () => {
  it('lists both platforms in one list, with "unavailable" likes instead of 0 and no AI or sample panels', async () => {
    const calls = mockFetch(false, (u) => (u.pathname.endsWith('/comments/synced') ? { body: page([COMMENT, FB_COMMENT], { pageSize: 25 }) } : undefined));
    renderRoute('/comments');
    const items = await screen.findAllByTestId('synced-comment');
    expect(items.map((i) => i.dataset.platform)).toEqual(['instagram', 'facebook']);
    expect(items[0]).toHaveTextContent('Likes: unavailable');
    expect(items[1]).toHaveTextContent('Likes: 3');
    expect(items[1]).toHaveTextContent('Your account');
    expect(within(items[0]).getByTestId('synced-comment-post')).toHaveAttribute('href', '/content/igm_reel');
    expect(calls.some((u) => /\/comments\/(summary|sentiment-trend)$/.test(u.pathname) || /\/comments$/.test(u.pathname))).toBe(false);
    expect(screen.queryByText(/Sample data/)).not.toBeInTheDocument();
  });

  it('shows the AI labels of Instagram comments, "Not labelled yet" when none, and no labels on the Page\'s own Facebook replies', async () => {
    const labelled: SyncedComment = {
      ...COMMENT,
      ai: { classificationId: 'cc_1', sentiment: 'positive', intent: 'eligibility_question', leadSignal: true, priority: 'high', reviewStatus: 'unreviewed' },
    };
    const unlabelled: SyncedComment = { ...COMMENT, id: 'igcm_2', ai: null };
    mockFetch(false, (u) => (u.pathname.endsWith('/comments/synced') ? { body: page([labelled, unlabelled, FB_COMMENT], { pageSize: 25 }) } : undefined));
    renderRoute('/comments');
    const items = await screen.findAllByTestId('synced-comment');
    expect(items[0]).toHaveTextContent('Positive');
    expect(items[0]).toHaveTextContent('Possible lead');
    expect(items[0]).toHaveTextContent('eligibility question');
    expect(items[1]).toHaveTextContent('Not labelled yet');
    expect(items[2]).not.toHaveTextContent(/Not labelled yet|Positive|Possible lead/);
    // A Viewer cannot start AI labelling.
    expect(screen.queryByRole('button', { name: /Label new comments/ })).not.toBeInTheDocument();
  });

  it('shows AI labels on people\'s Facebook comments and an Editor labels Facebook comments from the Facebook tab', async () => {
    const fbPerson: SyncedComment = {
      ...FB_COMMENT, id: 'fbcm_2', author: 'Sita', fromAccount: false, isReply: false,
      ai: { classificationId: 'cc_fb', sentiment: 'negative', intent: 'complaint', leadSignal: false, priority: 'low', reviewStatus: 'unreviewed' },
    };
    const fbUnlabelled: SyncedComment = { ...FB_COMMENT, id: 'fbcm_3', author: 'Ravi', fromAccount: false, isReply: false, ai: null };
    const posts: { path: string; body: unknown }[] = [];
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input));
      if (url.pathname.endsWith('/auth/me')) return json(200, { ...me(false), role: 'Editor', permissions: ['read', 'write'] });
      if (url.pathname.endsWith('/comments/synced')) return json(200, page([fbPerson, fbUnlabelled], { pageSize: 25 }));
      if (url.pathname.endsWith('/ai/comments/classify')) {
        posts.push({ path: url.pathname, body: init?.body ? JSON.parse(String(init.body)) : null });
        return json(503, { error: { code: 'ai_disabled', message: 'AI is off' } });
      }
      if (url.pathname.endsWith('/connections')) return json(200, { connections: [], connected: 0, synced: 0 });
      if (/\/(campaigns|notifications|content|comments)$/.test(url.pathname)) return json(200, []);
      return json(404, { error: { code: 'not_found', message: 'Not found' } });
    }));
    renderRoute('/comments');
    const items = await screen.findAllByTestId('synced-comment');
    expect(items[0]).toHaveTextContent('Negative');
    expect(items[0]).toHaveTextContent('complaint');
    expect(items[1]).toHaveTextContent('Not labelled yet');
    fireEvent.click(within(screen.getByRole('tablist', { name: 'Platform' })).getByRole('tab', { name: /Facebook/ }));
    fireEvent.click(await screen.findByRole('button', { name: /Label new comments/ }));
    await waitFor(() => expect(posts).toEqual([{ path: expect.stringMatching(/\/ai\/comments\/classify$/), body: { source: 'facebook' } }]));
  });

  it('sends the filters and the post from the URL to the server', async () => {
    const calls = mockFetch(false, (u) => (u.pathname.endsWith('/comments/synced') ? { body: page([COMMENT], { pageSize: 25 }) } : undefined));
    renderRoute('/comments?postId=igm_reel');
    await screen.findAllByTestId('synced-comment');
    expect(syncedCalls(calls)[0].searchParams.get('postId')).toBe('igm_reel');
    fireEvent.change(screen.getByLabelText('Thread'), { target: { value: 'replies' } });
    fireEvent.change(screen.getByLabelText('Visibility'), { target: { value: 'hidden' } });
    fireEvent.click(screen.getByRole('tab', { name: /Instagram/ }));
    await waitFor(() => {
      const last = syncedCalls(calls).at(-1)!;
      expect([last.searchParams.get('thread'), last.searchParams.get('hidden'), last.searchParams.get('platform'), last.searchParams.get('postId')])
        .toEqual(['replies', 'true', 'instagram', 'igm_reel']);
    });
    fireEvent.click(screen.getByRole('button', { name: /Show all comments/ }));
    await waitFor(() => expect(syncedCalls(calls).at(-1)!.searchParams.get('postId')).toBeNull());
  });

  it('lets an Editor reply to, hide and delete an Instagram comment; a Viewer and Facebook rows get no actions (P1-4)', async () => {
    const sent: { method: string; path: string; body: unknown }[] = [];
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input));
      if (url.pathname.endsWith('/auth/me')) return json(200, { ...me(false), role: 'Editor', permissions: ['read', 'write'] });
      if (url.pathname.endsWith('/comments/synced')) return json(200, page([COMMENT, FB_COMMENT], { pageSize: 25 }));
      if (url.pathname.includes('/integrations/instagram/comments/')) {
        sent.push({ method: init?.method ?? 'GET', path: url.pathname, body: init?.body ? JSON.parse(String(init.body)) : null });
        return json(200, { ok: true });
      }
      if (url.pathname.endsWith('/connections')) return json(200, { connections: [], connected: 0, synced: 0 });
      if (/\/(campaigns|notifications|content|comments)$/.test(url.pathname)) return json(200, []);
      return json(404, { error: { code: 'not_found', message: 'Not found' } });
    }));
    renderRoute('/comments');
    const items = await screen.findAllByTestId('synced-comment');
    expect(within(items[1]).queryByTestId('ig-comment-actions')).not.toBeInTheDocument();
    const actions = within(items[0]).getByTestId('ig-comment-actions');
    fireEvent.click(within(actions).getByRole('button', { name: 'Hide' }));
    await waitFor(() => expect(sent.at(-1)).toEqual({ method: 'POST', path: '/api/v1/integrations/instagram/comments/igcm_1/hide', body: { hidden: true } }));
    fireEvent.click(within(actions).getByRole('button', { name: 'Reply' }));
    fireEvent.change(within(actions).getByLabelText('Reply text'), { target: { value: 'Visit the block office' } });
    fireEvent.click(within(actions).getByRole('button', { name: 'Send reply' }));
    await waitFor(() => expect(sent.at(-1)!.body).toEqual({ message: 'Visit the block office' }));
    fireEvent.click(within(actions).getByRole('button', { name: 'Delete' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Yes, delete' }));
    await waitFor(() => expect(sent.at(-1)!.method).toBe('DELETE'));
  });

  it('shows no Instagram comment actions to a Viewer', async () => {
    mockFetch(false, (u) => (u.pathname.endsWith('/comments/synced') ? { body: page([COMMENT], { pageSize: 25 }) } : undefined));
    renderRoute('/comments');
    await screen.findAllByTestId('synced-comment');
    expect(screen.queryByTestId('ig-comment-actions')).not.toBeInTheDocument();
  });

  it('shows an honest empty state when no comments are synced', async () => {
    mockFetch(false, (u) => (u.pathname.endsWith('/comments/synced') ? { body: { ...page([]), counts: { all: 0, instagram: 0, facebook: 0 }, sources: [IG_SOURCE] } } : undefined));
    renderRoute('/comments');
    expect(await screen.findByTestId('synced-empty')).toHaveAttribute('data-kind', 'not_synced');
  });
});

describe('demo workspace', () => {
  it('keeps the sample Content screen and never calls the synced endpoints', async () => {
    const calls = mockFetch(true, () => undefined);
    renderRoute('/content');
    await waitFor(() => expect(calls.some((u) => /\/content$/.test(u.pathname))).toBe(true));
    expect(screen.queryByTestId('live-content-library')).not.toBeInTheDocument();
    expect(syncedCalls(calls)).toEqual([]);
  });

  it('keeps the sample Comments screen and never calls the synced endpoints', async () => {
    const calls = mockFetch(true, () => undefined);
    renderRoute('/comments');
    await waitFor(() => expect(calls.some((u) => /\/comments$/.test(u.pathname))).toBe(true));
    expect(screen.queryByTestId('live-comments')).not.toBeInTheDocument();
    expect(syncedCalls(calls)).toEqual([]);
  });
});
