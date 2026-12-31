/**
 * Create post (Facebook + Instagram in one composer), api mode with mocked fetch: only the platforms the member may
 * publish to are offered, a platform that is not connected is explained and cannot be ticked, Instagram refuses a
 * post without a picture or video, one upload feeds both posts, and when one platform fails the other's success is
 * shown next to the failure (nothing silent), with the successful platform unticked for the retry.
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
import CreatePostPage from '@/pages/publishing/CreatePostPage';
import type { FacebookStatus } from '@/types/facebook';
import type { PublishingStatus } from '@/types/instagramPublishing';

configure({ asyncUtilTimeout: 8000 });

const me = (permissions: string[]) => ({
  user: { id: 'usr_1', name: 'Test Owner', email: 'owner@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Test Owner', email: 'owner@example.test', role: 'Owner', access: 'Owner', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace' },
  role: 'Owner',
  permissions,
  csrfToken: 'csrf-test-token',
  session: { id: 's1', createdAt: '2026-11-01T00:00:00Z', lastSeenAt: '2026-11-01T00:00:00Z', idleExpiresAt: '2026-11-01T02:00:00Z', absoluteExpiresAt: '2026-11-02T00:00:00Z', current: true },
});
const BOTH = ['read', 'write', 'facebook:publish', 'instagram:publish'];

const FB: FacebookStatus = {
  configured: true,
  pages: [{ id: 'fbp_1', pageId: '1234', name: 'Eko India', pictureUrl: null, category: null, followersCount: null, fanCount: null, status: 'connected', grantedScopes: [], lastSyncedAt: null, lastError: null }],
};
const IG: PublishingStatus = {
  enabled: true,
  canPublish: true,
  uploadsAvailable: true,
  accounts: [{ id: 'igc_aa11', username: 'eko_live', profilePictureUrl: null, canPublish: true, reason: null }],
  limits: { captionMax: 2200, hashtagsMax: 30, mentionsMax: 20, carouselMin: 2, carouselMax: 10, altTextMax: 1000, imageMaxBytes: 8388608, scheduleMaxDays: 75 },
  notes: [],
};

type Handler = (url: string, init?: RequestInit) => { status?: number; body: unknown } | undefined;
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

function mockFetch(handler: Handler, permissions = BOTH, fb: FacebookStatus = FB, ig: PublishingStatus = IG) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, init });
      if (url.endsWith('/auth/me')) return json(200, me(permissions));
      const r = handler(url, init);
      if (r) return json(r.status ?? 200, r.body);
      if (url.endsWith('/facebook/status')) return json(200, fb);
      if (url.endsWith('/integrations/instagram/publishing')) return json(200, ig);
      return json(404, { error: { code: 'not_found', message: 'Not found' } });
    }),
  );
  return calls;
}

const fbPost = { id: 'fbpo_9', fbPostId: '1234_9', message: 'Hi', permalink: null, createdTime: null, type: 'photo', mediaUrl: null, likes: null, comments: null, shares: null, reach: null, impressions: null, engagedUsers: null, status: 'published', scheduledPublishTime: null };
const igPub = { id: 'igp_9', accountId: 'igc_aa11', accountUsername: 'eko_live', kind: 'image', caption: 'Hi', items: [], shareToFeed: null, altText: null, coverUrl: null, status: 'queued', scheduledAt: null, publishedAt: null, igMediaId: null, permalink: null, errorCode: null, errorMessage: null, createdAt: '2026-12-31T00:00:00Z', createdByName: null, canCancel: true };
const asset = { id: 'iga_1', byteSize: 3, width: 10, height: 10, previewUrl: '/api/v1/integrations/instagram/publish-assets/iga_1' };

function renderPage() {
  const router = createMemoryRouter(withProviders([{ path: '/publishing/create', element: <CreatePostPage /> }]), { initialEntries: ['/publishing/create'] });
  return render(<RouterProvider router={router} />);
}

const jpeg = () => new File([new Uint8Array([0xff, 0xd8, 0xff])], 'p.jpg', { type: 'image/jpeg' });
const posts = (calls: { url: string; init?: RequestInit }[]) => calls.filter((c) => c.init?.method === 'POST' && !c.url.includes('/compliance'));

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('Create post: Facebook + Instagram in one composer', () => {
  it('ticks both connected platforms and lets the person untick one', async () => {
    mockFetch(() => undefined);
    renderPage();
    const fb = await screen.findByRole('checkbox', { name: 'Post on Facebook' });
    const ig = screen.getByRole('checkbox', { name: 'Post on Instagram' });
    expect(fb).toHaveAttribute('aria-checked', 'true');
    expect(ig).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('preview-facebook')).toBeInTheDocument();
    expect(screen.getByTestId('preview-instagram')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish on both' })).toBeInTheDocument();
    fireEvent.click(ig);
    expect(ig).toHaveAttribute('aria-checked', 'false');
    expect(screen.queryByTestId('preview-instagram')).not.toBeInTheDocument();
    // With Instagram off, the Facebook-only link field appears.
    expect(screen.getByLabelText('Link (optional, Facebook only)')).toBeInTheDocument();
  });

  it('offers only the platforms the member may publish to', async () => {
    mockFetch(() => undefined, ['read', 'write', 'facebook:publish']);
    renderPage();
    expect(await screen.findByRole('checkbox', { name: 'Post on Facebook' })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Post on Instagram' })).not.toBeInTheDocument();
  });

  it('explains a platform that is not connected and does not let it be ticked', async () => {
    mockFetch(() => undefined, BOTH, FB, { ...IG, accounts: [] });
    renderPage();
    const ig = await screen.findByRole('checkbox', { name: 'Post on Instagram' });
    expect(ig).toBeDisabled();
    expect(ig).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('platform-instagram-blocker')).toHaveTextContent('No Instagram account is connected yet.');
    expect(within(screen.getByTestId('platform-instagram-blocker')).getByRole('link', { name: 'Go to accounts' })).toHaveAttribute('href', '/accounts');
  });

  it('Instagram needs a picture or video: a text-only post is refused before anything is sent', async () => {
    const calls = mockFetch(() => undefined);
    renderPage();
    fireEvent.change(await screen.findByLabelText('Post text'), { target: { value: 'Become an Eko Kiosk operator' } });
    fireEvent.click(screen.getByRole('button', { name: 'Publish on both' }));
    expect(await screen.findByText('Instagram needs at least one picture or video. Add one, or untick Instagram.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(posts(calls)).toHaveLength(0);
  });

  it('uploads the picture once and creates both posts with the same picture', async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/facebook/assets') && init?.method === 'PUT') return { status: 201, body: asset };
      if (url.endsWith('/facebook/pages/fbp_1/posts') && init?.method === 'POST') return { status: 201, body: fbPost };
      if (url.endsWith('/integrations/instagram/publications') && init?.method === 'POST') return { status: 201, body: igPub };
      return undefined;
    });
    renderPage();
    fireEvent.change(await screen.findByLabelText('Post text'), { target: { value: 'Open your Eko Kiosk' } });
    fireEvent.change(screen.getByLabelText('Choose a picture'), { target: { files: [jpeg()] } });
    expect(await screen.findByRole('button', { name: 'Remove picture 1' })).toBeInTheDocument();
    expect(calls.filter((c) => c.init?.method === 'PUT')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Publish on both' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Yes, publish' }));
    expect(await screen.findByTestId('result-facebook')).toHaveTextContent('Facebook: Post published on Facebook');
    expect(screen.getByTestId('result-instagram')).toHaveTextContent('Instagram: Post sent to Instagram');
    expect(screen.getByText('All done')).toBeInTheDocument();
    const fbBody = JSON.parse(String(posts(calls).find((c) => c.url.includes('/facebook/'))!.init!.body));
    const igBody = JSON.parse(String(posts(calls).find((c) => c.url.includes('/instagram/'))!.init!.body));
    expect(fbBody).toEqual({ message: 'Open your Eko Kiosk', imageAssetId: 'iga_1', firstComment: { enabled: true } });
    expect(igBody).toEqual({ accountId: 'igc_aa11', kind: 'image', caption: 'Open your Eko Kiosk', items: [{ type: 'image', assetId: 'iga_1' }], scheduledAt: null, firstComment: { enabled: true } });
    // Everything went out, so the form is cleared.
    expect(screen.getByLabelText('Post text')).toHaveValue('');
  });

  it('shows both results when one platform fails, keeps the post and unticks the one that worked', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/facebook/assets') && init?.method === 'PUT') return { status: 201, body: asset };
      if (url.endsWith('/facebook/pages/fbp_1/posts') && init?.method === 'POST') return { status: 201, body: fbPost };
      if (url.endsWith('/integrations/instagram/publications') && init?.method === 'POST')
        return { status: 409, body: { error: { code: 'publishing_unavailable', message: 'Reconnect this Instagram account before publishing.' } } };
      return undefined;
    });
    renderPage();
    fireEvent.change(await screen.findByLabelText('Post text'), { target: { value: 'Open your Eko Kiosk' } });
    fireEvent.change(screen.getByLabelText('Choose a picture'), { target: { files: [jpeg()] } });
    await screen.findByRole('button', { name: 'Remove picture 1' });
    fireEvent.click(screen.getByRole('button', { name: 'Publish on both' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Yes, publish' }));
    expect(await screen.findByText('Posted on one platform only')).toBeInTheDocument();
    expect(screen.getByTestId('result-facebook')).toHaveTextContent('Facebook: Post published on Facebook');
    const igResult = screen.getByTestId('result-instagram');
    expect(igResult).toHaveTextContent('Instagram: Not posted');
    expect(igResult).toHaveTextContent('Reconnect this Instagram account before publishing.');
    // The text stays for the retry, and Facebook is unticked so it is not posted twice.
    expect(screen.getByLabelText('Post text')).toHaveValue('Open your Eko Kiosk');
    expect(screen.getByRole('checkbox', { name: 'Post on Facebook' })).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByRole('checkbox', { name: 'Post on Instagram' })).toHaveAttribute('aria-checked', 'true');
  });

  it('a video goes to Facebook as an upload and to Instagram as a reel from its link', async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/facebook/videos') && init?.method === 'PUT') return { status: 201, body: { id: 'fbva_1', byteSize: 2048, contentType: 'video/mp4' } };
      if (url.endsWith('/facebook/pages/fbp_1/posts') && init?.method === 'POST') return { status: 201, body: { ...fbPost, type: 'video' } };
      if (url.endsWith('/integrations/instagram/publications') && init?.method === 'POST') return { status: 201, body: { ...igPub, kind: 'reel' } };
      return undefined;
    });
    renderPage();
    fireEvent.click(await screen.findByRole('tab', { name: 'Video' }));
    fireEvent.change(screen.getByLabelText('Choose a video'), { target: { files: [new File([new Uint8Array(8)], 'v.mp4', { type: 'video/mp4' })] } });
    expect(await screen.findByText('v.mp4')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Video link for Instagram'), { target: { value: 'https://cdn.example.com/v.mp4' } });
    fireEvent.click(screen.getByRole('button', { name: 'Publish on both' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Yes, publish' }));
    expect(await screen.findByText('All done')).toBeInTheDocument();
    const fbBody = JSON.parse(String(posts(calls).find((c) => c.url.includes('/facebook/'))!.init!.body));
    const igBody = JSON.parse(String(posts(calls).find((c) => c.url.includes('/instagram/'))!.init!.body));
    expect(fbBody.videoAssetId).toBe('fbva_1');
    expect(igBody).toMatchObject({ kind: 'reel', items: [{ type: 'video', url: 'https://cdn.example.com/v.mp4' }], shareToFeed: true });
  });
});
