/**
 * Facebook Page screens in api mode (mocked fetch): the connect states on the Accounts section (not set up, not
 * connected, waiting for Meta permission, expired, connected + disconnect), permission gating of the composer, the
 * request body for a new post, the optimistic comment rollback on failure, and the card's not-connected state.
 * Api mode never shows sample numbers.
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

import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { FacebookConnectSection } from '@/features/facebook/FacebookConnectSection';
import { FacebookCommentsTab } from '@/features/facebook/FacebookCommentsTab';
import { FacebookPageCard } from '@/features/facebook/FacebookPageCard';
import { facebookRoutes } from '@/features/facebook/routes';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';
import FacebookPage from '@/pages/facebook/FacebookPage';
import FacebookPostsPage from '@/pages/facebook/FacebookPostsPage';
import type { FacebookBusiness, FacebookComment, FacebookPage as FbPage, FacebookPost, FacebookStatus } from '@/types/facebook';

configure({ asyncUtilTimeout: 8000 });

const me = (permissions: string[]) => ({
  user: {
    id: 'usr_1',
    name: 'Test User',
    email: 'user@example.test',
    isPlatformAdmin: false,
  },
  member: {
    id: 'm1',
    name: 'Test User',
    email: 'user@example.test',
    role: 'Owner',
    access: 'Owner',
    status: 'active',
    lastActive: 'now',
  },
  workspace: { id: 'ws-1', name: 'Test Workspace' },
  role: 'Owner',
  permissions,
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
const ADMIN = ['read', 'write', 'accounts:manage', 'facebook:publish'];
const EDITOR = ['read', 'write', 'facebook:publish'];
const VIEWER = ['read'];

const fbPage = (over: Partial<FbPage> = {}): FbPage => ({
  id: 'fbp_1',
  pageId: '1234',
  name: 'Eko India',
  pictureUrl: null,
  category: 'Financial service',
  followersCount: 5120,
  fanCount: 5000,
  status: 'connected',
  grantedScopes: [],
  lastSyncedAt: '2026-11-29T10:00:00Z',
  lastError: null,
  ...over,
});
const status = (over: Partial<FacebookStatus> = {}): FacebookStatus => ({
  configured: true,
  pages: [fbPage()],
  ...over,
});

const post = (over: Partial<FacebookPost> = {}): FacebookPost => ({
  id: 'fbpost_1',
  fbPostId: '1234_1',
  message: 'Become an SBI CSP',
  permalink: 'https://www.facebook.com/1234/posts/1',
  createdTime: '2026-11-28T10:00:00Z',
  type: 'status',
  mediaUrl: null,
  likes: 10,
  comments: 2,
  shares: 1,
  reach: 900,
  impressions: 1200,
  engagedUsers: 40,
  status: 'published',
  scheduledPublishTime: null,
  ...over,
});
const comment = (over: Partial<FacebookComment> = {}): FacebookComment => ({
  id: 'fbc_1',
  fbCommentId: '1_1',
  postId: 'fbpost_1',
  parentId: null,
  authorName: 'Ramesh Kumar',
  message: 'How much investment?',
  createdTime: '2026-11-29T09:00:00Z',
  likeCount: 0,
  isHidden: false,
  repliedByPage: false,
  ...over,
});

type Handler = (url: string, init?: RequestInit) => { status?: number; body?: unknown } | undefined;
const json = (code: number, body: unknown) =>
  code === 204
    ? new Response(null, { status: 204 })
    : new Response(JSON.stringify(body), {
        status: code,
        headers: { 'Content-Type': 'application/json' },
      });

function mockFetch(handler: Handler, permissions = ADMIN) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, init });
      if (url.endsWith('/auth/me')) return json(200, me(permissions));
      const r = handler(url, init);
      return r ? json(r.status ?? 200, r.body) : json(404, { error: { code: 'not_found', message: 'Not found' } });
    }),
  );
  return calls;
}

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path: path.split('?')[0], element }]), { initialEntries: [path] });
  return { router, ...render(<RouterProvider router={router} />) };
}

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('Facebook connect section (api mode)', () => {
  const formsBusiness = (over: Partial<FacebookBusiness> = {}): FacebookBusiness => ({
    businessId: '80011', tokenType: 'system_user', status: 'connected', expiresAt: null, dataAccessExpiresAt: null,
    scopes: ['leads_retrieval', 'pages_manage_metadata'], missingScopes: [],
    pages: [{ id: '1010', name: 'Kiosk Page' }], adAccounts: [], pageId: '1010', adAccountId: null,
    forms: [
      { id: 'f1', name: 'Loan enquiry', status: 'ACTIVE' },
      { id: 'f2', name: 'Made in Ads Manager', status: 'ACTIVE', discoveredAt: '2026-12-17T08:00:00Z', source: 'sync' },
      { id: 'f3', name: 'Old form', status: 'ARCHIVED', missingSince: '2026-12-16T08:00:00Z' },
    ],
    formsStatus: {
      total: 3, missing: 1, lastRefreshedAt: '2026-12-17T08:00:00Z', lastAttemptedAt: '2026-12-17T08:00:00Z',
      lastError: 'pagination_incomplete', partial: true, lastTrigger: 'sync',
      storedLeads: 12, unattributedLeads: 4, pendingLeadEvents: 2,
      insightsLeads: 6, verifiedAttributedLeads: 9, uniquePeople: 10, leadsWithoutMobile: 1,
    },
    ...over,
  });

  it('shows the Page lead forms with counts and errors, and lets an Admin check for new forms (ADS-OAUTH-3)', async () => {
    const business = formsBusiness();
    const calls = mockFetch((url) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [], business, authTokenType: 'system_user', canManage: true }) };
      if (url.endsWith('/facebook/business/forms/refresh')) return { body: business };
    });
    renderAt('/accounts', <FacebookConnectSection />);
    const panel = await screen.findByTestId('lead-forms-panel');
    expect(panel).toHaveTextContent('Instant Forms: 3 (Loan enquiry, Made in Ads Manager)');
    expect(within(panel).getByTestId('lead-forms-missing')).toHaveTextContent('No longer listed by Meta (kept with their leads): 1');
    expect(within(panel).getByTestId('lead-forms-error')).toHaveTextContent('more forms than NADIA reads at once');
    expect(within(panel).getByTestId('lead-forms-leads')).toHaveTextContent('Leads stored from these forms: 12 · not linked to an ad: 4 · waiting for form check: 2');
    expect(within(panel).getByTestId('lead-forms-counts')).toHaveTextContent(
      "Meta-attributed: 9 · In Meta ad reports: 6 · People (by mobile): 10 · no mobile, not de-duplicated: 1 · Meta's ad reports have not caught up yet");
    fireEvent.click(within(panel).getByRole('button', { name: 'Check for new forms' }));
    await waitFor(() => expect(calls.some(({ url, init }) => url.endsWith('/facebook/business/forms/refresh') && init?.method === 'POST')).toBe(true));
  });

  it('hides the form check from people who cannot manage accounts', async () => {
    const business = formsBusiness({ formsStatus: { ...formsBusiness().formsStatus!, lastError: null, partial: false, missing: 0, unattributedLeads: 0, pendingLeadEvents: 0 } });
    mockFetch((url) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [], business, authTokenType: 'system_user', canManage: false }) };
    });
    renderAt('/accounts', <FacebookConnectSection />);
    const panel = await screen.findByTestId('lead-forms-panel');
    expect(within(panel).getByTestId('lead-forms-leads')).toHaveTextContent('Leads stored from these forms: 12');
    expect(within(panel).queryByTestId('lead-forms-error')).not.toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: 'Check for new forms' })).not.toBeInTheDocument();
  });

  it('selects delegated Page and ad account for the workspace', async () => {
    const business = {
      businessId: '80011', tokenType: 'system_user', status: 'connected', expiresAt: null, dataAccessExpiresAt: null,
      scopes: ['pages_manage_metadata'], missingScopes: ['leads_retrieval'],
      pages: [{ id: '1010', name: 'Shared Page' }], adAccounts: [{ id: '42', name: 'Shared ad account' }],
      forms: [], pageId: null, adAccountId: null,
    };
    const calls = mockFetch((url) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [], business, authTokenType: 'system_user' }) };
      if (url.endsWith('/facebook/business/assets')) return { body: business };
    });
    renderAt('/accounts', <FacebookConnectSection />);
    const page = await screen.findByRole('combobox', { name: 'Facebook Page' });
    fireEvent.change(page, { target: { value: '1010' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Ad account' }), { target: { value: '42' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save assets' }));
    await waitFor(() => {
      const request = calls.find(({ url, init }) => url.endsWith('/facebook/business/assets') && init?.method === 'PUT');
      expect(JSON.parse(String(request?.init?.body))).toEqual({ pageId: '1010', adAccountId: '42' });
    });
    expect(screen.getByText(/leads_retrieval/)).toBeInTheDocument();
  });

  it('saves a Page-only selection without an ad account and explains that Ads are unavailable', async () => {
    const business = {
      businessId: '80011', tokenType: 'system_user', status: 'connected', expiresAt: null, dataAccessExpiresAt: null,
      scopes: ['pages_show_list'], missingScopes: [], pages: [{ id: '1010', name: 'Kiosk Page' }], adAccounts: [],
      forms: [], pageId: null, adAccountId: null, adsAvailable: false,
    };
    const calls = mockFetch((url) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [], business, authTokenType: 'system_user' }) };
      if (url.endsWith('/facebook/business/assets')) return { body: { ...business, pageId: '1010' } };
    });
    renderAt('/accounts', <FacebookConnectSection />);
    fireEvent.change(await screen.findByRole('combobox', { name: 'Facebook Page' }), { target: { value: '1010' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Ad account' }), { target: { value: 'page-only' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save assets' }));
    await waitFor(() => {
      const request = calls.find(({ url, init }) => url.endsWith('/facebook/business/assets') && init?.method === 'PUT');
      expect(JSON.parse(String(request?.init?.body))).toEqual({ pageId: '1010' });
    });
  });

  it('lists the selected ad accounts with their labels and lets an Admin add, relabel and remove one (P1-24)', async () => {
    const business = {
      businessId: '80011', tokenType: 'system_user', status: 'connected', expiresAt: null, dataAccessExpiresAt: null,
      scopes: ['ads_read'], missingScopes: [], forms: [], pageId: '1010', adAccountId: '42', adsAvailable: true,
      pages: [{ id: '1010', name: 'Kiosk Page' }],
      adAccounts: [{ id: '42', name: 'Main account' }, { id: '43', name: 'Test account' }, { id: '44', name: 'Spare account' }],
      selectedAdAccounts: [
        { id: '42', name: 'Main account', environment: 'production' as const, isDefault: true },
        { id: '43', name: 'Test account', environment: 'sandbox' as const, isDefault: false },
      ],
    };
    const calls = mockFetch((url) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [], business, authTokenType: 'system_user' }) };
      if (url.includes('/facebook/business/ad-accounts/')) return { body: business };
    });
    renderAt('/accounts', <FacebookConnectSection />);
    const list = await screen.findByTestId('selected-ad-accounts');
    const main = within(list).getByTestId('ad-account-42');
    expect(within(main).getByText('Production')).toBeInTheDocument();
    expect(within(main).getByText('Default')).toBeInTheDocument();
    expect(within(main).queryByRole('button', { name: 'Stop using' })).toBeNull();
    expect(within(within(list).getByTestId('ad-account-43')).getByText('Sandbox')).toBeInTheDocument();
    // Only accounts not yet selected can be added.
    const add = within(list).getByRole('combobox', { name: 'Add an ad account' });
    expect(within(add).queryByRole('option', { name: 'Test account' })).toBeNull();
    fireEvent.change(add, { target: { value: '44' } });
    fireEvent.change(within(list).getByRole('combobox', { name: 'Label' }), { target: { value: 'production' } });
    fireEvent.click(within(list).getByRole('button', { name: 'Add ad account' }));
    await waitFor(() => {
      const request = calls.find(({ url, init }) => url.endsWith('/facebook/business/ad-accounts/44') && init?.method === 'PUT');
      expect(JSON.parse(String(request?.init?.body))).toEqual({ environment: 'production' });
    });
    fireEvent.click(within(within(list).getByTestId('ad-account-43')).getByRole('button', { name: 'Label as production' }));
    await waitFor(() => {
      const request = calls.find(({ url, init }) => url.endsWith('/facebook/business/ad-accounts/43') && init?.method === 'PUT');
      expect(JSON.parse(String(request?.init?.body))).toEqual({ environment: 'production' });
    });
    fireEvent.click(within(within(list).getByTestId('ad-account-43')).getByRole('button', { name: 'Stop using' }));
    await waitFor(() => expect(calls.some(({ url, init }) => url.endsWith('/facebook/business/ad-accounts/43') && init?.method === 'DELETE')).toBe(true));
  });

  it('chooses the Instagram identity for Kiosk ads and shows the Page webhook state', async () => {
    const business = {
      businessId: '80011', tokenType: 'system_user', status: 'connected', expiresAt: null, dataAccessExpiresAt: null,
      scopes: ['ads_management', 'ads_read', 'pages_manage_metadata'], missingScopes: [],
      pages: [{ id: '1010', name: 'Kiosk Page' }], adAccounts: [{ id: '42', name: 'Kiosk ads' }], forms: [],
      pageId: '1010', adAccountId: '42', adsAvailable: true, pageWebhookStatus: 'resubscribe_required',
      instagramIdentities: [{ id: '17841400000000777', username: 'kiosk_ig' }], instagramActorId: null,
    };
    const calls = mockFetch((url) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [], business, authTokenType: 'system_user' }) };
      if (url.endsWith('/facebook/business/instagram-identity')) return { body: { ...business, instagramActorId: '17841400000000777' } };
    });
    renderAt('/accounts', <FacebookConnectSection />);
    expect(await screen.findByTestId('facebook-webhook-status')).toHaveTextContent('Renew after reauthorization');
    expect(screen.getByRole('button', { name: 'Renew Page webhook subscription' })).toBeInTheDocument();
    expect(screen.queryByTestId('facebook-page-only')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'Instagram account for ads' }), { target: { value: '17841400000000777' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Instagram identity' }));
    await waitFor(() => {
      const request = calls.find(({ url, init }) => url.endsWith('/facebook/business/instagram-identity') && init?.method === 'PUT');
      expect(JSON.parse(String(request?.init?.body))).toEqual({ instagramActorId: '17841400000000777' });
    });
  });

  it('chooses the Pixel of the selected ad account for website-conversion ads (ADS-OAUTH-2)', async () => {
    const business = {
      businessId: '80011', tokenType: 'system_user', status: 'connected', expiresAt: null, dataAccessExpiresAt: null,
      scopes: ['ads_read'], missingScopes: [], pages: [{ id: '1010', name: 'Kiosk Page' }], adAccounts: [{ id: '42', name: 'Kiosk ads' }],
      forms: [], pageId: '1010', adAccountId: '42', adsAvailable: true, pixels: [{ id: '5550001', name: 'Kiosk site' }], pixelId: null,
    };
    const calls = mockFetch((url) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [], business, authTokenType: 'system_user' }) };
      if (url.endsWith('/facebook/business/pixel')) return { body: { ...business, pixelId: '5550001' } };
    });
    renderAt('/accounts', <FacebookConnectSection />);
    const select = await screen.findByRole('combobox', { name: 'Pixel for website-conversion ads' });
    expect(screen.getByRole('button', { name: 'Save Pixel' })).toBeDisabled();
    fireEvent.change(select, { target: { value: '5550001' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Pixel' }));
    await waitFor(() => {
      const request = calls.find(({ url, init }) => url.endsWith('/facebook/business/pixel') && init?.method === 'PUT');
      expect(JSON.parse(String(request?.init?.body))).toEqual({ pixelId: '5550001' });
    });
  });

  it('not set up: shows the missing server settings to an admin, and no connect button', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: { configured: false, pages: [] } } : undefined));
    renderAt('/accounts', <FacebookConnectSection />);
    expect(await screen.findByText('Facebook is not set up on this server')).toBeInTheDocument();
    expect(screen.getByText(/FACEBOOK_APP_ID/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Connect Facebook Page/ })).not.toBeInTheDocument();
  });

  it('not connected: an admin gets the connect URL and is sent to Facebook', async () => {
    const calls = mockFetch((url) =>
      url.endsWith('/facebook/status')
        ? { body: status({ pages: [] }) }
        : url.endsWith('/facebook/connect-url')
          ? {
              body: {
                authorizationUrl: 'https://www.facebook.com/v26.0/dialog/oauth?x=1',
              },
            }
          : undefined,
    );
    const assign = vi.fn();
    const original = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...original, assign },
    });
    try {
      renderAt('/accounts', <FacebookConnectSection />);
      expect(await screen.findByText('Not connected')).toBeInTheDocument();
      fireEvent.click(await screen.findByRole('button', { name: /Connect Facebook Page/ }));
      await waitFor(() => expect(assign).toHaveBeenCalledWith('https://www.facebook.com/v26.0/dialog/oauth?x=1'));
      expect(calls.some((c) => c.url.endsWith('/facebook/connect-url'))).toBe(true);
    } finally {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: original,
      });
    }
  });

  it('a member without accounts:manage cannot connect', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: status({ pages: [] }) } : undefined), EDITOR);
    renderAt('/accounts', <FacebookConnectSection />);
    expect(await screen.findByText(/Ask an owner or admin to connect it/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Connect Facebook Page/ })).toBeDisabled();
  });

  it('shows "Waiting for Meta permission" and "expired" with a reconnect button', async () => {
    mockFetch((url) =>
      url.endsWith('/facebook/status')
        ? {
            body: status({
              pages: [
                fbPage({
                  status: 'action_required',
                  missingScopes: ['read_insights'],
                }),
                fbPage({ id: 'fbp_2', name: 'Eko Old', status: 'expired' }),
              ],
            }),
          }
        : undefined,
    );
    renderAt('/accounts', <FacebookConnectSection />);
    expect(await screen.findByText('Waiting for Meta permission')).toBeInTheDocument();
    expect(screen.getByText(/\(read_insights\)/)).toBeInTheDocument();
    expect(screen.getByText('Login expired')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reconnect' })).toBeInTheDocument();
  });


  it('requires acknowledgement and binds provider removal to the preview generation', async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [fbPage()] }) };
      if (url.endsWith('/revocations')) return { body: [] };
      if (url.endsWith('/revocations/preview/facebook_page/fbp_1')) return { body: {
        revocation: { canRevoke: true, generation: 4 },
        ads: { openOperations: [{ id: 'aop_demo' }], adsMayContinue: true, runningAds: 1, runningDailyBudget: 250 },
      } };
      if (init?.method === 'DELETE') return { status: 204 };
      return undefined;
    });
    renderAt('/accounts', <FacebookConnectSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect' }));
    const dialog = within(await screen.findByRole('dialog'));
    const submit = await dialog.findByRole('button', { name: 'Yes, disconnect' });
    expect(submit).toBeDisabled();
    expect(dialog.getByText(/aop_demo/)).toBeInTheDocument();
    fireEvent.click(dialog.getByLabelText('Also remove all permissions at Meta'));
    expect(submit).toBeDisabled();
    fireEvent.click(dialog.getByLabelText('I understand the risk'));
    fireEvent.click(submit);
    expect(await screen.findByText('Facebook Page disconnected')).toBeInTheDocument();
    expect(calls.some(c => c.init?.method === 'DELETE' &&
      c.url.endsWith('/facebook/pages/fbp_1?acknowledge_ads=true&revoke=true&generation=4'))).toBe(true);
  });

  it('disconnect asks first and sends DELETE /facebook/pages/{id}', async () => {
    let pages = [fbPage()];
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages }) };
      if (url.endsWith('/revocations')) return { body: [] };
      if (url.endsWith('/revocations/preview/facebook_page/fbp_1')) return {
        body: { revocation: { shared: true, canRevoke: false }, ads: { openOperations: [], adsMayContinue: false } },
      };
      if (url.endsWith('/facebook/pages/fbp_1') && init?.method === 'DELETE') {
        pages = [];
        return { status: 204 };
      }
      return undefined;
    });
    renderAt('/accounts', <FacebookConnectSection />);
    expect(await screen.findByText('Connected')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
    const dialog = await screen.findByRole('dialog', {
      name: 'Disconnect Eko India?',
    });
    expect(await within(dialog).findByText('Another connection uses this login')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, disconnect' }));
    expect(await screen.findByText('Facebook Page disconnected')).toBeInTheDocument();
    expect(calls.some((c) => c.init?.method === 'DELETE' && c.url.endsWith('/facebook/pages/fbp_1'))).toBe(true);
    expect(await screen.findByText('Not connected')).toBeInTheDocument();
  });

  it('shows an error after a failed redirect back from Facebook and cleans the URL', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: status({ pages: [] }) } : undefined));
    const { router } = renderAt('/accounts?facebook=error&reason=no_pages', <FacebookConnectSection />);
    expect(await screen.findByText('No Facebook Page selected')).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });
});

describe('Facebook screens without a usable Page (api mode)', () => {
  it('Facebook Page shows the not-connected state and no numbers', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: status({ pages: [] }) } : undefined));
    renderAt('/facebook', <FacebookPage />);
    expect(await screen.findByText('No Facebook Page connected')).toBeInTheDocument();
    expect(screen.queryByText('Page views')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Setup guide/ })).toBeInTheDocument();
  });

  it('expired Page: the posts page offers Reconnect to an admin', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: status({ pages: [fbPage({ status: 'expired' })] }) } : undefined));
    renderAt('/facebook/posts', <FacebookPostsPage />);
    expect(await screen.findByText('The Facebook login has expired')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reconnect' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Publish' })).not.toBeInTheDocument();
  });

  it('dashboard card: "Waiting for Meta permission" and no numbers', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: status({ pages: [fbPage({ status: 'action_required' })] }) } : undefined));
    renderAt('/dashboard', <FacebookPageCard />);
    expect(await screen.findByText('Waiting for Meta permission')).toBeInTheDocument();
    expect(screen.queryByText('Engagements, 30 days')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Go to accounts/ })).toHaveAttribute('href', '/accounts');
  });

  it('dashboard card: not set up on the server', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: { configured: false, pages: [] } } : undefined));
    renderAt('/dashboard', <FacebookPageCard />);
    expect(await screen.findByText('Facebook is not set up on the server yet.')).toBeInTheDocument();
  });
});

describe('Facebook posts and comments (api mode)', () => {
  const api =
    (posts: FacebookPost[], extra: Handler = () => undefined): Handler =>
    (url, init) =>
      extra(url, init) ??
      (url.endsWith('/facebook/status')
        ? { body: status() }
        : url.includes('/facebook/pages/fbp_1/posts?') && (init?.method ?? 'GET') === 'GET'
          ? {
              body: {
                items: posts,
                total: posts.length,
                page: 1,
                pageSize: 20,
              },
            }
          : undefined);

  it('without facebook:publish the composer is disabled and posts cannot be deleted', async () => {
    mockFetch(api([post()]), VIEWER);
    renderAt('/facebook/posts', <FacebookPostsPage />);
    expect(await screen.findByText('Only an Editor, Admin or Owner can post on the Facebook Page.')).toBeInTheDocument();
    expect(screen.getByLabelText('Text')).toBeDisabled();
    expect(await screen.findByText('Become an SBI CSP')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete post' })).not.toBeInTheDocument();
  });

  it('a post created outside NADIA needs DELETE typed before it is deleted (B6)', async () => {
    const calls = mockFetch(
      api([post({ createdInNadia: false })], (url, init) =>
        init?.method === 'DELETE' && url.includes('/facebook/posts/fbpost_1') ? { body: { ok: true, id: 'fbpost_1' } } : undefined,
      ),
      ADMIN,
    );
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete post' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/This post was not created in NADIA/)).toBeInTheDocument();
    const confirm = within(dialog).getByRole('button', { name: 'Yes, delete' });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Type DELETE to confirm'), { target: { value: 'delete' } });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Type DELETE to confirm'), { target: { value: 'DELETE' } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'DELETE')).toBe(true));
    const sent = calls.find((c) => c.init?.method === 'DELETE')!;
    expect(sent.url).toContain('/facebook/posts/fbpost_1?confirm=DELETE');
  });

  it('a post created in NADIA is deleted without the typed confirmation', async () => {
    const calls = mockFetch(
      api([post({ createdInNadia: true })], (url, init) =>
        init?.method === 'DELETE' && url.includes('/facebook/posts/fbpost_1') ? { body: { ok: true, id: 'fbpost_1' } } : undefined,
      ),
      ADMIN,
    );
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete post' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByLabelText('Type DELETE to confirm')).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, delete' }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'DELETE')).toBe(true));
    expect(calls.find((c) => c.init?.method === 'DELETE')!.url).not.toContain('confirm=');
  });

  it('edits a published post with PATCH and shows the new text only after the server confirms (P1-21c)', async () => {
    const calls = mockFetch(
      api([post({ createdInNadia: true })], (url, init) =>
        init?.method === 'PATCH' && url.includes('/facebook/posts/fbpost_1') ? { body: post({ createdInNadia: true, message: 'Changed text' }) } : undefined,
      ),
      ADMIN,
    );
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit post' }));
    const dialog = await screen.findByRole('dialog');
    const save = within(dialog).getByRole('button', { name: 'Save on Facebook' });
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Post text'), { target: { value: 'Changed text' } });
    fireEvent.click(save);
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PATCH')).toBe(true));
    const sent = calls.find((c) => c.init?.method === 'PATCH')!;
    expect(JSON.parse(String(sent.init?.body))).toEqual({ message: 'Changed text' });
  });

  it('the server can switch posting off with canPublish: false', async () => {
    mockFetch(
      api([], (url) => (url.endsWith('/facebook/status') ? { body: status({ canPublish: false }) } : undefined)),
      ADMIN,
    );
    renderAt('/facebook/posts', <FacebookPostsPage />);
    expect(await screen.findByText('You cannot post right now')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled();
  });

  it('a picture-only post uploads the JPEG to PUT /facebook/assets and sends imageAssetId', async () => {
    const calls = mockFetch(
      api([], (url, init) => {
        if (url.endsWith('/facebook/assets') && init?.method === 'PUT')
          return { status: 201, body: { id: 'iga_1', byteSize: 3, width: 10, height: 10, previewUrl: '/api/v1/integrations/instagram/publish-assets/iga_1' } };
        if (url.endsWith('/facebook/pages/fbp_1/posts') && init?.method === 'POST') return { status: 201, body: post({ id: 'fbpo_2', type: 'photo' }) };
        return undefined;
      }),
      EDITOR,
    );
    renderAt('/facebook/posts', <FacebookPostsPage />);
    const file = new File([new Uint8Array([0xff, 0xd8, 0xff])], 'p.jpg', { type: 'image/jpeg' });
    fireEvent.change(await screen.findByLabelText('Choose a picture'), { target: { files: [file] } });
    expect(await screen.findByText('Picture added')).toBeInTheDocument();
    const upload = calls.find((c) => c.init?.method === 'PUT');
    expect((upload!.init!.headers as Record<string, string>)['Content-Type']).toBe('image/jpeg');
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Yes, publish' }));
    expect(await screen.findByText('Post published on Facebook')).toBeInTheDocument();
    const body = JSON.parse(String(calls.find((c) => c.init?.method === 'POST')!.init!.body));
    // The website-link first comment is on by default; the default text is the server's, so only `enabled` goes.
    expect(body).toEqual({ imageAssetId: 'iga_1', firstComment: { enabled: true } });
  });

  it('a daily repeat sends one POST /publishing/series with the rule, the post and a custom first comment', async () => {
    const calls = mockFetch(
      api([], (url, init) => {
        if (url.endsWith('/publishing/series') && init?.method === 'POST')
          return { status: 201, body: { id: 'pss_1', platform: 'facebook', status: 'active', rule: { frequency: 'daily', count: 3 }, timezone: 'Asia/Kolkata', createdAt: null, createdByName: null, byAgent: false, items: [1, 2, 3].map((n) => ({ ref: `psi_${n}`, occurrence: n, status: 'scheduled' })) } };
        return undefined;
      }),
      EDITOR,
    );
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.change(await screen.findByLabelText('Text'), { target: { value: 'Become an Eko Kiosk operator' } });
    fireEvent.click(screen.getByLabelText('Schedule'));
    const pad = (n: number) => String(n).padStart(2, '0');
    const localInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const first = new Date(Date.now() + 2 * 86_400_000);
    first.setHours(10, 0, 0, 0);
    fireEvent.change(screen.getByLabelText('Date and time'), { target: { value: localInput(first) } });
    fireEvent.click(screen.getByRole('tab', { name: 'Daily' }));
    fireEvent.change(screen.getByLabelText('Number of posts'), { target: { value: '3' } });
    expect(await screen.findByText(/3 posts, the last on/)).toBeInTheDocument();
    // The first-comment box is on by default; the text is edited.
    const comment = within(screen.getByTestId('first-comment-control')).getByRole('textbox');
    fireEvent.change(comment, { target: { value: 'Apply now: {link}' } });
    fireEvent.click(screen.getByRole('button', { name: 'Schedule repeating post' }));
    expect(await screen.findByText('Repeating post scheduled')).toBeInTheDocument();
    const sent = calls.find((c) => c.url.endsWith('/publishing/series'))!;
    const body = JSON.parse(String(sent.init!.body));
    expect(body).toMatchObject({ platform: 'facebook', pageId: 'fbp_1', repeat: { frequency: 'daily', count: 3 }, firstComment: { enabled: true, text: 'Apply now: {link}' } });
    expect(body.facebook).toMatchObject({ message: 'Become an Eko Kiosk operator' });
    expect(body.facebook.scheduledAt).toMatch(/T10:00:00[+-]\d{2}:\d{2}$/);
    expect(calls.some((c) => c.url.endsWith('/facebook/pages/fbp_1/posts') && c.init?.method === 'POST')).toBe(false);
  });

  it('a 409 facebook_token_expired reloads the status so the screen shows "expired"', async () => {
    let expired = false;
    mockFetch((url, init) => {
      if (url.endsWith('/facebook/status')) return { body: status({ pages: [fbPage({ status: expired ? 'expired' : 'connected' })] }) };
      if (url.includes('/facebook/pages/fbp_1/posts?')) return { body: { items: [], total: 0, page: 1, pageSize: 20 } };
      if (url.endsWith('/facebook/pages/fbp_1/posts') && init?.method === 'POST') {
        expired = true;
        return { status: 409, body: { error: { code: 'facebook_token_expired', message: 'The Facebook login has expired.' } } };
      }
      return undefined;
    }, EDITOR);
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.change(await screen.findByLabelText('Text'), { target: { value: 'Hello' } });
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Yes, publish' }));
    expect(await screen.findByText('Ask an Owner or Admin to reconnect Eko India.')).toBeInTheDocument();
  });

  it('an editor schedules a post: POST body has message, link and an ISO scheduledAt', async () => {
    const calls = mockFetch(
      api([], (url, init) =>
        url.endsWith('/facebook/pages/fbp_1/posts') && init?.method === 'POST'
          ? {
              status: 201,
              body: post({
                id: 'fbpost_9',
                status: 'scheduled',
                scheduledPublishTime: '2026-12-05T10:00:00Z',
              }),
            }
          : undefined,
      ),
      EDITOR,
    );
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.change(await screen.findByLabelText('Text'), {
      target: { value: '  Kiosk drive in Patna  ' },
    });
    fireEvent.change(screen.getByLabelText('Link (optional)'), {
      target: { value: 'https://eko.in/csp' },
    });
    fireEvent.click(screen.getByLabelText('Schedule'));
    const at = new Date(Date.now() + 3 * 86_400_000);
    const pad = (n: number) => String(n).padStart(2, '0');
    fireEvent.change(screen.getByLabelText('Date and time'), {
      target: {
        value: `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T10:00`,
      },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Schedule post' }));
    expect(await screen.findByText('Post scheduled')).toBeInTheDocument();
    const sent = calls.find((c) => c.init?.method === 'POST');
    const body = JSON.parse(String(sent!.init!.body));
    expect(body.message).toBe('Kiosk drive in Patna');
    expect(body.link).toBe('https://eko.in/csp');
    expect(body.scheduledAt).toMatch(/^\d{4}-\d\d-\d\dT10:00:00[+-]\d\d:\d\d$/);
    expect(body.imageAssetId).toBeUndefined();
  });

  it('comments: a failed hide is rolled back with an error toast; a reply posts the message', async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/facebook/status')) return { body: status() };
      if (url.includes('/facebook/pages/fbp_1/comments?status=unreplied'))
        return {
          body: { items: [comment()], total: 1, page: 1, pageSize: 25 },
        };
      if (url.endsWith('/facebook/comments/fbc_1/hide'))
        return {
          status: 502,
          body: {
            error: { code: 'meta_error', message: 'Meta did not respond.' },
          },
        };
      if (url.endsWith('/facebook/comments/fbc_1/reply') && init?.method === 'POST') return { body: comment({ repliedByPage: true, ourReply: 'Call us' }) };
      return undefined;
    }, EDITOR);
    renderAt('/comments', <FacebookCommentsTab />);
    const row = await screen.findByRole('listitem', {
      name: 'Comment by Ramesh Kumar',
    });
    fireEvent.click(within(row).getByRole('button', { name: 'Hide' }));
    expect(within(row).getByText('Hidden')).toBeInTheDocument(); // optimistic
    expect(await screen.findByText('Could not hide the comment')).toBeInTheDocument();
    expect(screen.getByText('Meta did not respond.')).toBeInTheDocument();
    await waitFor(() => expect(within(screen.getByRole('listitem', { name: 'Comment by Ramesh Kumar' })).queryByText('Hidden')).not.toBeInTheDocument());

    fireEvent.click(within(screen.getByRole('listitem', { name: 'Comment by Ramesh Kumar' })).getByRole('button', { name: 'Reply' }));
    fireEvent.change(screen.getByLabelText('Reply to Ramesh Kumar'), {
      target: { value: 'Call us' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send reply' }));
    expect(await screen.findByText('Reply sent')).toBeInTheDocument();
    const sent = calls.find((c) => c.url.endsWith('/facebook/comments/fbc_1/reply'));
    expect(JSON.parse(String(sent!.init!.body))).toEqual({
      message: 'Call us',
    });
  });

  it('a read-only member sees comments without action buttons', async () => {
    mockFetch((url) => (url.endsWith('/facebook/status') ? { body: status() } : url.includes('/comments?') ? { body: [comment()] } : undefined), VIEWER);
    renderAt('/comments', <FacebookCommentsTab />);
    expect(await screen.findByRole('listitem', { name: 'Comment by Ramesh Kumar' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reply' })).not.toBeInTheDocument();
  });
});

describe('facebookRoutes', () => {
  it('exports /facebook and /facebook/posts', () => {
    expect(facebookRoutes.map((r) => r.path)).toEqual(['/facebook', '/facebook/posts']);
  });
});

describe('Facebook sync controls (P2-7, api mode)', () => {
  const job = (status: 'queued' | 'running' | 'succeeded' | 'failed', over = {}) => ({
    id: 'fsj_1', status, trigger: 'manual', queuedAt: '2026-12-18T10:00:00Z', startedAt: null, finishedAt: status === 'failed' ? '2026-12-18T10:01:00Z' : null,
    retryCount: 0, maxRetries: 3, nextRetryAt: null, errorCategory: null, errorMessage: null, ...over,
  });

  it('"Sync now" queues the server job, then follows it until it ends', async () => {
    let polls = 0;
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/facebook/pages/fbp_1/sync') && init?.method === 'POST')
        return { status: 202, body: { queued: true, pageId: 'fbp_1', jobId: 'fsj_1', status: 'queued', deduplicated: false } };
      if (url.endsWith('/facebook/status')) {
        polls += 1;
        const active = calls.some((c) => c.init?.method === 'POST') && polls <= 3 ? job('running') : null;
        return { body: status({ canPublish: true, pages: [fbPage({ sync: { active, last: null } })] }) };
      }
      return undefined;
    });
    renderAt('/facebook', <FacebookPage />);
    fireEvent.click(await screen.findByTestId('fb-sync-now'));
    expect(await screen.findByText('Sync queued')).toBeInTheDocument();
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith('/facebook/pages/fbp_1/sync'))).toHaveLength(1));
    expect(await screen.findByText('Syncing…')).toBeInTheDocument();
    expect(screen.getByTestId('fb-sync-now')).toBeDisabled();
    // The status is re-read while the job is active; once it has no active job the button is back.
    await waitFor(() => expect(screen.getByTestId('fb-sync-now')).toHaveTextContent('Sync now'), { timeout: 15000 });
    expect(screen.getByTestId('fb-sync-now')).toBeEnabled();
  }, 25000);

  it('a member without facebook:publish sees "Sync now" disabled with the reason, and nothing is sent', async () => {
    const calls = mockFetch((url) => (url.endsWith('/facebook/status') ? { body: status({ canPublish: false }) } : undefined), VIEWER);
    renderAt('/facebook', <FacebookPage />);
    const btn = await screen.findByTestId('fb-sync-now');
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'You need permission to publish on Facebook to sync the Page.');
    fireEvent.click(btn);
    expect(calls.some((c) => c.url.includes('/sync'))).toBe(false);
  });

  it('explains a server without background jobs (503 sync_unavailable) and shows the last failed sync', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/facebook/pages/fbp_1/sync') && init?.method === 'POST')
        return { status: 503, body: { error: { code: 'sync_unavailable', message: 'Background jobs are not configured (REDIS_URL).' } } };
      if (url.endsWith('/facebook/status'))
        return { body: status({ canPublish: true, pages: [fbPage({ sync: { active: null, last: job('failed', { errorMessage: 'Token expired' }) } })] }) };
      return undefined;
    });
    renderAt('/facebook', <FacebookPage />);
    expect(await screen.findByTestId('fb-sync-failed')).toHaveTextContent('Token expired');
    fireEvent.click(screen.getByTestId('fb-sync-now'));
    expect(await screen.findByText('Could not start a sync')).toBeInTheDocument();
    expect(screen.getByText('Background jobs are not set up on the server, so a sync cannot be queued.')).toBeInTheDocument();
  });

  it('refreshes one published post from Facebook', async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/facebook/posts/fbpost_1/sync') && init?.method === 'POST') return { body: post({ likes: 11 }) };
      if (url.endsWith('/facebook/status')) return { body: status({ canPublish: true }) };
      if (url.includes('/facebook/pages/fbp_1/posts')) return { body: { items: [post()], total: 1, page: 1, pageSize: 20 } };
      return undefined;
    }, EDITOR);
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh post from Facebook' }));
    expect(await screen.findByText('Post refreshed')).toBeInTheDocument();
    expect(calls.filter((c) => c.url.endsWith('/facebook/posts/fbpost_1/sync') && c.init?.method === 'POST')).toHaveLength(1);
  });
});
