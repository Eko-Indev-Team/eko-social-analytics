/**
 * Unit 5 (P0-1, P0-2, P0-3, X-13, DEMO-2) in the interface, api mode with a mocked fetch (synthetic data only):
 * success is shown only after Meta confirmed it, an unconfirmed change is shown as such (with "Check with Meta" and
 * a person's resolution), spending needs eligibility + an explicit budget confirmation, repeated clicks never send a
 * change twice (idempotency key kept across a network retry), Meta-managed campaigns pause through Meta, the
 * special ad category stays visibly undeclared until declared, and switching workspace wipes the previous data.
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { AudiencePicker } from '@/features/ad-studio/AudiencePicker';
import { act, configure, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { categoryConflicts } from '@/features/ad-studio/specialCategory';
import { LiveAdControls } from '@/features/ad-studio/LiveAdControls';
import { StudioDestinationStep, StudioTargetingStep, useStudioForm } from '@/features/ad-studio/StudioBuilder';
import { demoStudioOptions } from '@/data/adStudio';
import { useCampaignActions } from '@/features/campaigns/useCampaignActions';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';
import NewCampaignPage from '@/pages/campaigns/NewCampaignPage';
import type { AdsOperation, Draft, Eligibility, StudioOptions } from '@/types/adStudio';
import type { Campaign } from '@/types/domain';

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
const OWNER = ['read', 'write', 'accounts:manage', 'ads:manage'];
const EDITOR = ['read', 'write'];

type Handler = (url: string, init?: RequestInit) => { status?: number; body: unknown } | 'network' | undefined;
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

function mockFetch(handler: Handler, permissions = OWNER) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, init });
      if (url.endsWith('/auth/me')) return json(200, me(permissions));
      const r = handler(url, init);
      if (r === 'network') throw new TypeError('Failed to fetch');
      return r ? json(r.status ?? 200, r.body) : json(404, { error: { code: 'not_found', message: 'Not found' } });
    }),
  );
  return calls;
}

const posts = (calls: { url: string; init?: RequestInit }[], suffix: string) => calls.filter((c) => c.init?.method === 'POST' && c.url.endsWith(suffix));
const header = (init: RequestInit | undefined, name: string) => (init?.headers as Record<string, string> | undefined)?.[name];

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path: path.split('?')[0], element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

const options: StudioOptions = {
  ...demoStudioOptions,
  notes: [],
  capabilities: { ...demoStudioOptions.capabilities, livePublish: true, livePublishMissing: [] },
  specialAdCategories: ['NONE', 'FINANCIAL_PRODUCTS_SERVICES', 'EMPLOYMENT', 'HOUSING'],
  spendingPolicy: { maxDailyBudget: 800, currency: 'INR', configured: true, note: null, updatedAt: null, updatedBy: 'Test Owner', message: null },
};

const op = (over: Partial<AdsOperation> = {}): AdsOperation => ({
  id: 'aop_1', draftId: 'ads_abc', operation: 'activate', state: 'confirmed', initiatedBy: 'member', initiatedByName: 'Test Owner', errorClass: null,
  errorMessage: null, providerIds: {}, evidence: [], reconcileAttempts: 0, lastReconciledAt: null, nextReconcileAt: null, attemptStartedAt: '2026-12-10T05:00:00Z',
  resolution: null, evidenceKind: 'provider', allowedOutcomes: [], ...over,
});

const draft = (over: Partial<Draft> = {}): Draft => ({
  id: 'ads_abc', platform: 'facebook', campaignId: null, status: 'active', mode: 'live', createdAt: '2026-11-20T10:00:00Z', updatedAt: '2026-11-20T10:00:00Z',
  createdByName: 'Test Owner', headline: 'Open a CSP', angle: 'general_opportunity', objective: 'traffic', copySource: 'locked_caption', districts: [], pincodeCount: 0,
  dailyBudget: 500, hasImage: true, imageUrl: 'https://cdn.example.com/ad.jpg',
  metaIds: { campaignId: '111', adSetId: '222', imageHash: 'h', creativeId: '333', adId: '444' }, error: null,
  brief: { product: 'CSP', description: '', objective: 'traffic', tone: '', visual_style: '', language: 'hindi', angle: 'general_opportunity' },
  copy: {
    headlineLine1: 'Open a CSP', headlineLine2: '', subheading: '', primaryText: 'Open a CSP', description: '', bullets: [], ctaText: demoStudioOptions.ctas[0].text,
    cta: demoStudioOptions.ctas[0].metaType, headline: 'Open a CSP', angle: 'general_opportunity', source: 'locked_caption', captionIndex: 1, aiModel: null, note: null,
    guardrails: { ok: true, violations: [], removedPhrases: [], ctaReplaced: false },
  },
  targeting: {
    districts: [], removed: [], anchors: [], villages: [], pincodes: [], unresolvedDistricts: [], ageMin: 21, ageMax: 45, gender: 'all', dailyBudget: 500, scheduleDays: 7,
    placements: 'advantage', metaTargeting: {}, notes: [],
  },
  destination: { type: 'website', url: 'https://example.com', number: null },
  guardrails: { maxDailySpend: 500, targetCpa: null },
  imageSource: 'upload',
  payload: {
    campaign: { name: 'CSP', objective: 'OUTCOME_TRAFFIC', status: 'PAUSED' }, ad_set: {}, ad_creative: {}, ad: {}, ad_image: { upload: 'picture' },
    review: { unresolved_districts: [], placements: 'advantage', schedule_days: 7, schedule_note: '', call_whatsapp_number: null },
  },
  canPublish: false, canActivate: false, publishedAt: '2026-12-01T00:00:00Z', activatedAt: '2026-12-02T00:00:00Z', publishedWith: 'server', notes: [],
  operation: op(), providerState: { objects: { campaign: { id: '111', status: 'ACTIVE', effective_status: 'ACTIVE' } }, source: 'read_back', read_at: '2026-12-10T05:00:00Z' },
  specialAdCategory: { status: 'declared', categories: ['NONE'], declared_by: 'Test Owner' },
  compatibility: { objective: 'traffic', destination: 'website', status: 'supported', reason: null },
  canPause: true, canResume: false, canDeclareCategory: false, canResolve: false, workspaceDemo: false, ...over,
});

const eligibility = (eligible: boolean): Eligibility => ({
  action: 'resume', eligible, account: null, evaluatedAt: '2026-12-10T05:00:00Z', blocking: eligible ? [] : ['account_status'],
  checks: [
    { key: 'credential', status: 'ok', message: 'Facebook business connection (workspace credential).', required: true },
    eligible
      ? { key: 'account_status', status: 'ok', message: 'The ad account is active.', required: true }
      : { key: 'account_status', status: 'unknown', message: 'The ad account status could not be read from Meta. Spending stays blocked.', required: true },
  ],
});

function studioApi(state: { draft: Draft }, extra: Handler = () => undefined): Handler {
  return (url, init) => {
    const r = extra(url, init);
    if (r) return r;
    if (url.endsWith('/ads/studio/options')) return { body: options };
    if (url.includes('/ads/studio/drafts?')) return { body: [] };
    if (url.endsWith('/ads/studio/drafts/ads_abc/insights'))
      return { body: { draftId: 'ads_abc', mode: 'live', available: false, source: 'none', metrics: null, advice: [], guardrails: { maxDailySpend: 500, targetCpa: null }, fetchedAt: null, note: 'No results.' } };
    if (url.endsWith('/ads/studio/drafts/ads_abc')) return { body: state.draft };
    return undefined;
  };
}

const open = () => renderAt('/campaigns/new?draft=ads_abc', <NewCampaignPage />);

describe('provider-backed pause / resume (P0-1)', () => {
  it('shows Meta’s statuses, and says "paused" only after Meta confirmed it, with an idempotency key', async () => {
    const state = { draft: draft() };
    const calls = mockFetch(
      studioApi(state, (url, init) => {
        if (url.endsWith('/delivery') && init?.method === 'POST') {
          state.draft = draft({ status: 'built', canPause: false, canResume: true, operation: op({ operation: 'pause' }),
            providerState: { objects: { campaign: { id: '111', status: 'PAUSED', effective_status: 'CAMPAIGN_PAUSED' } }, source: 'read_back', read_at: '2026-12-10T06:00:00Z' } });
          return { body: state.draft };
        }
        return undefined;
      }),
    );
    open();
    expect(await screen.findByText('On Meta (set)')).toBeInTheDocument();
    expect(screen.getAllByText('ACTIVE').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Pause on Meta' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Pause on Meta' }));
    expect(await screen.findByText('Meta confirmed: the ad is paused')).toBeInTheDocument();
    const sent = posts(calls, '/ads/studio/drafts/ads_abc/delivery');
    expect(sent).toHaveLength(1);
    expect(JSON.parse(String(sent[0].init?.body))).toEqual({ status: 'paused' });
    expect(header(sent[0].init, 'Idempotency-Key')).toMatch(/.{8,}/);
    expect(await screen.findByText('CAMPAIGN_PAUSED')).toBeInTheDocument();
  });

  it('never claims a status Meta did not confirm', async () => {
    mockFetch(studioApi({ draft: draft({ providerState: null }) }));
    open();
    expect((await screen.findAllByText('Not confirmed')).length).toBe(2);
  });

  const resumable = () => draft({ status: 'built', canPause: false, canResume: true });
  const resumeApi = (eligible: boolean) => (state: { draft: Draft }) =>
    studioApi(state, (url, init) => {
      if (url.includes('/eligibility?action=resume')) return { body: eligibility(eligible) };
      if (url.endsWith('/delivery') && init?.method === 'POST') return { body: draft({ operation: op({ operation: 'resume' }) }) };
      return undefined;
    });

  it('resuming with unknown eligibility information is blocked (the confirmation stays disabled)', async () => {
    const calls = mockFetch(resumeApi(false)({ draft: resumable() }));
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Resume on Meta' }));
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText(/could not be read from Meta/)).toBeInTheDocument();
    expect(within(dialog).getByText('Spending is blocked')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /Yes, spend up to/ })).toBeDisabled();
    expect(posts(calls, '/delivery')).toHaveLength(0);
  });

  it('resuming when eligible sends the confirmed daily budget', async () => {
    const calls = mockFetch(resumeApi(true)({ draft: resumable() }));
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Resume on Meta' }));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByRole('button', { name: /Yes, spend up to/ })).toBeEnabled());
    fireEvent.click(within(dialog).getByRole('button', { name: /Yes, spend up to/ }));
    await waitFor(() => expect(posts(calls, '/delivery')).toHaveLength(1));
    expect(JSON.parse(String(posts(calls, '/delivery')[0].init?.body))).toEqual({ status: 'active', confirmDailyBudget: 500 });
  });

  it('a retry after a network error replays the same intent (same idempotency key); double clicks send once', async () => {
    const state = { draft: draft() };
    let fail = true;
    const calls = mockFetch(
      studioApi(state, (url, init) => {
        if (url.endsWith('/delivery') && init?.method === 'POST') {
          if (fail) {
            fail = false;
            return 'network';
          }
          return { body: draft({ status: 'built', canPause: false, operation: op({ operation: 'pause' }) }) };
        }
        return undefined;
      }),
    );
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Pause on Meta' }));
    const dialog = await screen.findByRole('dialog');
    const confirmButton = within(dialog).getByRole('button', { name: 'Pause on Meta' });
    fireEvent.click(confirmButton);
    fireEvent.click(confirmButton); // a double click while the first request is in flight
    await waitFor(() => expect(posts(calls, '/delivery')).toHaveLength(1));
    expect(await screen.findByText('Could not change the ad')).toBeInTheDocument();
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Pause on Meta' }));
    await waitFor(() => expect(posts(calls, '/delivery')).toHaveLength(2));
    const [first, second] = posts(calls, '/delivery');
    expect(header(second.init, 'Idempotency-Key')).toBe(header(first.init, 'Idempotency-Key'));
  });
});

describe('unresolved operations (P0-2 / ADS-R)', () => {
  const unresolved = () =>
    draft({
      status: 'unresolved', canPause: false, canResolve: true, error: 'Meta did not confirm this change (activate).',
      operation: op({ state: 'unknown', allowedOutcomes: ['applied', 'not_applied'], evidenceKind: null }),
    });

  it('shows the unconfirmed change, blocks every action, and offers "Check with Meta" (read-only)', async () => {
    const calls = mockFetch(
      studioApi({ draft: unresolved() }, (url, init) => {
        if (url.endsWith('/operations/aop_1/reconcile') && init?.method === 'POST')
          return { body: { decided: false, message: 'no_match_found', operation: op({ state: 'unknown' }) } };
        return undefined;
      }),
    );
    open();
    expect(await screen.findByText('Not confirmed by Meta')).toBeInTheDocument();
    expect(screen.getAllByText(/NADIA will not resend it/).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Start the ad' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Check with Meta' }));
    expect(await screen.findByText('Still not confirmed')).toBeInTheDocument();
    expect(posts(calls, '/reconcile')).toHaveLength(1);
    expect(calls.filter((c) => c.url.endsWith('/delivery'))).toHaveLength(0);
  });

  it('an Owner records what Ads Manager shows (explicit confirmation); it is shown as a person’s, not Meta’s', async () => {
    const state = { draft: unresolved() };
    const calls = mockFetch(
      studioApi(state, (url, init) => {
        if (url.endsWith('/operations/aop_1/resolve') && init?.method === 'POST') {
          state.draft = draft({ status: 'built', operation: op({ state: 'manually_resolved', evidenceKind: 'human',
            resolution: { kind: 'human', outcome: 'not_applied', statement: 'Checked: still paused (synthetic).', by: 'Test Owner', at: '2026-12-10T07:00:00Z' } }) });
          return { body: state.draft.operation };
        }
        return undefined;
      }),
    );
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Record what Ads Manager shows' }));
    const dialog = await screen.findByRole('dialog');
    const record = within(dialog).getByRole('button', { name: 'Record outcome' });
    expect(record).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('What did you find?'), { target: { value: 'not_applied' } });
    fireEvent.change(within(dialog).getByLabelText('What you checked'), { target: { value: 'Checked: still paused (synthetic).' } });
    expect(record).toBeDisabled(); // not confirmed yet
    fireEvent.click(within(dialog).getByLabelText('I checked this in Meta Ads Manager myself'));
    fireEvent.click(record);
    await waitFor(() => expect(posts(calls, '/resolve')).toHaveLength(1));
    expect(JSON.parse(String(posts(calls, '/resolve')[0].init?.body))).toMatchObject({ outcome: 'not_applied', confirm: true });
    expect(await screen.findByText('Resolved by a person, not confirmed by Meta')).toBeInTheDocument();
  });

  it('members without ads:manage see the state but no action', async () => {
    mockFetch(studioApi({ draft: unresolved() }), EDITOR);
    open();
    expect(await screen.findByText('Not confirmed by Meta')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Check with Meta' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Record what Ads Manager shows' })).not.toBeInTheDocument();
  });
});

describe('compliance (X-13 / D-12) and demo workspaces (DEMO-2)', () => {
  it('an undeclared category is visible and blocks publishing; declaring needs a basis and a confirmation', async () => {
    const state = {
      draft: draft({ mode: 'dry_run', status: 'built', canPublish: false, canDeclareCategory: true, operation: null, providerState: null, activatedAt: null,
        specialAdCategory: { status: 'undeclared', note: 'D-12' } }),
    };
    const calls = mockFetch(
      studioApi(state, (url, init) => {
        if (url.endsWith('/special-ad-category') && init?.method === 'POST') {
          state.draft = { ...state.draft, specialAdCategory: { status: 'declared', categories: ['NONE'], declared_by: 'Test Owner' }, canPublish: true };
          return { body: state.draft };
        }
        return undefined;
      }),
    );
    open();
    expect(await screen.findByText('Not declared yet')).toBeInTheDocument();
    expect(screen.getByText('Declare the special ad category first.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish (paused)' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Declare category' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByLabelText('NONE'));
    fireEvent.change(within(dialog).getByLabelText('Basis for this declaration'), { target: { value: 'Per Eko compliance guidance (synthetic).' } });
    expect(within(dialog).getByRole('button', { name: 'Record declaration' })).toBeDisabled();
    fireEvent.click(within(dialog).getByLabelText('I confirm this follows Eko’s compliance decision'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Record declaration' }));
    await waitFor(() => expect(posts(calls, '/special-ad-category')).toHaveLength(1));
    expect(JSON.parse(String(posts(calls, '/special-ad-category')[0].init?.body))).toEqual({ categories: ['NONE'], statement: 'Per Eko compliance guidance (synthetic).', confirm: true });
  });

  it('a demonstration workspace says nothing is sent to Meta and offers no live action', async () => {
    mockFetch(studioApi({ draft: draft({ workspaceDemo: true, canPause: false }) }));
    open();
    expect(await screen.findByText('Demonstration workspace: nothing is sent to Meta from here.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pause on Meta' })).toBeDisabled();
  });
});

describe('campaigns managed by Meta and workspace isolation', () => {
  const managed = (over: Partial<Campaign> = {}) =>
    ({
      id: 'cmp-1', code: '#CAM-1', name: 'Synthetic', objective: 'Lead Generation', focus: 'Lead Generation', status: 'active', startDate: null, endDate: null,
      platform: 'facebook', accountId: null, creativesCount: 0, owner: 'Test Owner', targetRegions: [], hashtags: [], metrics: null, health: null,
      meta: { managedByMeta: true, draftId: 'ads_abc', desiredStatus: 'active', configuredStatus: 'ACTIVE', effectiveStatus: 'ACTIVE', statusSource: 'read_back',
        statusReadAt: null, operation: null, dailyBudget: 500, draftStatus: 'active' },
      ...over,
    }) as unknown as Campaign;

  function wrapper({ children }: { children: React.ReactNode }) {
    const router = createMemoryRouter(withProviders([{ path: '/', element: <>{children}</> }]), { initialEntries: ['/'] });
    return <RouterProvider router={router} />;
  }

  it('pauses through Meta (never a local status change) and refuses an in-bulk resume', async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith('/campaigns/cmp-1/meta-status') && init?.method === 'POST') return { body: managed({ status: 'paused' }) };
      return undefined;
    });
    const { result } = renderHook(() => useCampaignActions(), { wrapper });
    await waitFor(() => expect(result.current).toBeTruthy());
    await act(async () => {
      expect(await result.current.setStatus([managed()], 'paused')).toBe(true);
    });
    expect(posts(calls, '/campaigns/cmp-1/meta-status')).toHaveLength(1);
    expect(calls.some((c) => c.init?.method === 'PATCH')).toBe(false);
    await act(async () => {
      expect(await result.current.setStatus([managed({ status: 'paused' })], 'active')).toBe(false);
    });
    expect(posts(calls, '/meta-status')).toHaveLength(1); // resuming spends money: confirmed on the ad, never in bulk
  });

  it('switching workspace wipes the previous workspace’s ad data', async () => {
    let workspace = 'ws-1';
    mockFetch((url) => (workspace === 'ws-1' ? studioApi({ draft: draft() })(url) : undefined));
    open();
    expect(await screen.findByText('Pause on Meta')).toBeInTheDocument();
    workspace = 'ws-2';
    act(() => clearQueryCache()); // what the auth context does on a workspace change or sign-out
    await waitFor(() => expect(screen.queryByText('Pause on Meta')).not.toBeInTheDocument());
    expect(screen.queryByText('111')).not.toBeInTheDocument();
  });
});

describe('special ad category restrictions in the interface (X-13)', () => {
  const rules = { restricted: ['FINANCIAL_PRODUCTS_SERVICES', 'EMPLOYMENT', 'HOUSING'], notSupported: [], ageMin: 18, ageMax: 65, gender: 'all' as const,
    postalCodes: false, minRadiusKm: 24.2, docs: '', verifiedLive: false };

  it('lists every conflict for a restricted category and none for NONE / undecided', () => {
    const targeting = { ageMin: 21, ageMax: 45, gender: 'female', pincodeCount: 2, radiiKm: [12, 25] };
    expect(categoryConflicts(rules, 'EMPLOYMENT', targeting).map((c) => c.rule)).toEqual(['age', 'gender', 'postal_code', 'radius']);
    expect(categoryConflicts(rules, 'NONE', targeting)).toEqual([]);
    expect(categoryConflicts(rules, '', targeting)).toEqual([]);
    expect(categoryConflicts(undefined, 'EMPLOYMENT', targeting)).toEqual([]);
  });

  it('the builder locks restricted controls, explains why, and changes the choices only when asked', async () => {
    mockFetch(() => undefined);
    const opts: StudioOptions = { ...options, specialAdCategoryRules: rules };
    function Harness() {
      const form = useStudioForm(opts);
      return <StudioTargetingStep form={form} />;
    }
    renderAt('/', <Harness />);
    const age = (await screen.findByLabelText('Min age')) as HTMLInputElement;
    fireEvent.change(age, { target: { value: '25' } });
    fireEvent.change(screen.getByLabelText('Gender'), { target: { value: 'female' } });
    fireEvent.change(screen.getByLabelText('Special ad category (intended)'), { target: { value: 'FINANCIAL_PRODUCTS_SERVICES' } });
    expect(await screen.findByText('Restricted category: Meta limits the targeting')).toBeInTheDocument();
    expect(screen.getByLabelText('Min age')).toBeDisabled();
    expect(screen.getByLabelText('Gender')).toBeDisabled();
    // Existing choices are not modified silently: they are listed, and kept until the person applies the restrictions.
    expect(screen.getByText(/Ages must be 18–65\+ for this category \(now 25–45\)/)).toBeInTheDocument();
    expect(screen.getByText('This category cannot target one gender.')).toBeInTheDocument();
    expect((screen.getByLabelText('Min age') as HTMLInputElement).value).toBe('25');
    fireEvent.click(screen.getByRole('button', { name: 'Apply restrictions to my choices' }));
    await waitFor(() => expect((screen.getByLabelText('Min age') as HTMLInputElement).value).toBe('18'));
    expect((screen.getByLabelText('Gender') as HTMLSelectElement).value).toBe('all');
    expect(screen.queryByText('This category cannot target one gender.')).not.toBeInTheDocument();
  });

  it('a declared category whose restrictions the targeting breaks shows the server’s violations and keeps publishing blocked', async () => {
    const d = draft({ mode: 'dry_run', status: 'built', canPublish: false, canDeclareCategory: true, operation: null, providerState: null, activatedAt: null,
      specialAdCategory: { status: 'declared', categories: ['EMPLOYMENT'], declared_by: 'Test Owner' } });
    d.payload.review.special_ad_category_violations = [{ rule: 'gender', message: 'A special ad category ad cannot target one gender.' }];
    mockFetch(studioApi({ draft: d }));
    open();
    expect(await screen.findByText('This ad’s targeting breaks the declared category’s restrictions')).toBeInTheDocument();
    expect(screen.getByText('A special ad category ad cannot target one gender.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Publish (paused)' })).toBeDisabled();
  });
});

describe('Batch 6: schedule, lifetime budget, bids and placements (P1-7, P1-8, P1-9)', () => {
  function Harness({ onInput }: { onInput: (v: unknown) => void }) {
    const form = useStudioForm(options);
    onInput(form.targetingInput);
    return <StudioTargetingStep form={form} />;
  }

  it('the wizard sends manual positions, a lifetime budget with an end time, and a bid cap; it explains what is missing', async () => {
    mockFetch(() => undefined);
    let input: Record<string, unknown> = {};
    renderAt('/', <Harness onInput={(v) => (input = v as Record<string, unknown>)} />);
    fireEvent.change(await screen.findByLabelText('Budget type'), { target: { value: 'lifetime' } });
    expect(await screen.findByTestId('delivery-error')).toHaveTextContent('A lifetime budget needs an end time.');
    expect(screen.getByRole('button', { name: 'Preview targeting' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('End (optional)'), { target: { value: '2030-01-10T18:00' } });
    fireEvent.change(screen.getByLabelText('Lifetime budget (₹)'), { target: { value: '3000' } });
    fireEvent.change(screen.getByLabelText('Bid strategy'), { target: { value: 'COST_CAP' } });
    expect(await screen.findByTestId('delivery-error')).toHaveTextContent('A bid cap or cost cap needs a bid amount.');
    fireEvent.change(screen.getByLabelText('Bid amount (₹)'), { target: { value: '90' } });
    fireEvent.change(screen.getByLabelText('Placements'), { target: { value: 'manual' } });
    expect(await screen.findByTestId('delivery-error')).toHaveTextContent('Manual placements need at least one position.');
    fireEvent.click(within(screen.getByTestId('positions-instagram')).getByLabelText('Reels'));
    await waitFor(() => expect(screen.queryByTestId('delivery-error')).not.toBeInTheDocument());
    expect(input).toMatchObject({
      budgetType: 'lifetime', lifetimeBudget: 3000, bidStrategy: 'COST_CAP', bidAmount: 90, placements: 'manual',
      instagramPositions: ['reels'], facebookPositions: null, endTime: new Date('2030-01-10T18:00').toISOString(),
    });
  });

  it('Batch 17 (P1-8): the wizard can put the budget on the campaign (CBO) and says what that means', async () => {
    mockFetch(() => undefined);
    let input: Record<string, unknown> = {};
    renderAt('/', <Harness onInput={(v) => (input = v as Record<string, unknown>)} />);
    expect(await screen.findByLabelText('Budget set on')).toHaveValue('ad_set');
    expect(input).toMatchObject({ budgetLevel: 'ad_set' });
    expect(screen.queryByTestId('budget-level-note')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Budget set on'), { target: { value: 'campaign' } });
    expect(await screen.findByTestId('budget-level-note')).toHaveTextContent('a bid or cost cap stays on the ad set');
    await waitFor(() => expect(input).toMatchObject({ budgetLevel: 'campaign' }));
    const strategies = Array.from((screen.getByLabelText('Bid strategy') as HTMLSelectElement).options).map((o) => o.value);
    expect(strategies).toEqual(['LOWEST_COST_WITHOUT_CAP', 'LOWEST_COST_WITH_BID_CAP', 'COST_CAP']); // MIN_ROAS deferred
  });

  it('Batch 17 (P1-10): interests picked from Meta’s search are sent as detailed targeting ids', async () => {
    mockFetch((url) =>
      url.includes('/ads/studio/interests?q=finance&kind=interests')
        ? { body: { q: 'finance', kind: 'interests', available: true, reason: null, note: 'From Meta.',
            results: [{ kind: 'interests', id: '6003000000001', name: 'Personal finance', path: ['Interests', 'Personal finance'], audienceLower: null, audienceUpper: null }] } }
        : undefined,
    );
    let input: Record<string, unknown> = {};
    renderAt('/', <Harness onInput={(v) => (input = v as Record<string, unknown>)} />);
    fireEvent.change(await screen.findByLabelText('Interests and behaviours (optional)'), { target: { value: 'finance' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Add' }));
    await waitFor(() => expect(input).toMatchObject({ detailedTargeting: [{ kind: 'interests', id: '6003000000001', name: 'Personal finance' }] }));
    expect(screen.getByTestId('audience-chosen')).toHaveTextContent('Personal finance');
  });

  it('Batch 17 (P1-10): a special ad category ad offers no interests or behaviours (D-12 fails closed)', async () => {
    mockFetch(() => undefined);
    renderAt('/', <AudiencePicker value={[]} onChange={() => undefined} restricted />);
    expect(await screen.findByTestId('audience-restricted')).toBeInTheDocument();
    expect(screen.queryByLabelText('Interests and behaviours (optional)')).toBeNull();
  });

  it('the start confirmation states the most a lifetime budget can spend and when it ends', async () => {
    const lifetime = draft({
      status: 'built', canPause: false, canActivate: true, dailyBudget: 600,
      payload: {
        ...draft().payload,
        review: { ...draft().payload.review, budget_type: 'lifetime', lifetime_budget: 3000, max_total_spend: 3000, end_time: '2030-01-10T12:30:00+00:00' },
      },
    });
    mockFetch(studioApi({ draft: lifetime }, (url) => (url.includes('/eligibility') ? { body: eligibility(true) } : undefined)));
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Start the ad' }));
    const dialog = await screen.findByRole('dialog');
    const text = within(dialog).getByTestId('start-total-spend').textContent ?? '';
    expect(text).toContain('at most ₹3,000 in total');
    expect(text).toContain('₹600 per day');
    expect(within(dialog).queryByText(/There is no end date/)).not.toBeInTheDocument();
  });
});

describe('Batch 7: the ad account a new ad publishes to (P1-24)', () => {
  const accounts: StudioOptions['adAccounts'] = [
    { id: '42', name: 'Main account', environment: 'production', isDefault: true },
    { id: '43', name: 'Test account', environment: 'sandbox', isDefault: false },
  ];
  function Harness({ opts, onAccount }: { opts: StudioOptions; onAccount: (v: string) => void }) {
    const form = useStudioForm(opts);
    onAccount(form.adAccountId);
    return <StudioDestinationStep form={form} />;
  }

  it('offers the selected accounts with their labels; the default sends nothing, another account is named', async () => {
    mockFetch(() => undefined);
    let chosen = 'unset';
    renderAt('/', <Harness opts={{ ...options, adAccounts: accounts }} onAccount={(v) => (chosen = v)} />);
    const picker = (await screen.findByLabelText('Ad account')) as HTMLSelectElement;
    expect(within(picker).getByRole('option', { name: 'Main account · Production · Default' })).toBeInTheDocument();
    expect(within(picker).getByRole('option', { name: 'Test account · Sandbox' })).toBeInTheDocument();
    expect(chosen).toBe('');
    fireEvent.change(picker, { target: { value: '43' } });
    await waitFor(() => expect(chosen).toBe('43'));
  });

  it('shows no picker with a single account', async () => {
    mockFetch(() => undefined);
    renderAt('/', <Harness opts={{ ...options, adAccounts: accounts.slice(0, 1) }} onAccount={() => undefined} />);
    expect(await screen.findByLabelText('Target cost per lead (₹)')).toBeInTheDocument();
    expect(screen.queryByLabelText('Ad account')).toBeNull();
  });
});

describe('Batch 12: live ad controls, rename and daily budget (P1-6)', () => {
  const patches = (calls: { url: string; init?: RequestInit }[]) =>
    calls.filter((c) => c.init?.method === 'PATCH' && c.url.endsWith('/ads/studio/drafts/ads_abc/business-campaign'));
  const changeApi = (state: { draft: Draft }, reply: (body: Record<string, unknown>) => { status?: number; body: unknown }) =>
    studioApi(state, (url, init) => (url.endsWith('/business-campaign') && init?.method === 'PATCH' ? reply(JSON.parse(String(init.body))) : undefined));

  it('renames the campaign and reports success only when Meta confirmed it (AC-P1-6a)', async () => {
    const state = { draft: draft() };
    const calls = mockFetch(changeApi(state, () => ({ body: draft({ operation: op({ operation: 'rename' }) }) })));
    open();
    const input = await screen.findByLabelText('Campaign name');
    fireEvent.change(input, { target: { value: 'CSP — December' } });
    fireEvent.click(screen.getByRole('button', { name: 'Rename on Meta' }));
    expect(await screen.findByText('Meta confirmed the new campaign name')).toBeInTheDocument();
    expect(patches(calls)).toHaveLength(1);
    expect(JSON.parse(String(patches(calls)[0].init?.body))).toEqual({ name: 'CSP — December' });
    expect(header(patches(calls)[0].init, 'Idempotency-Key')).toMatch(/.{8,}/);
  });

  it('a budget increase is sent only after the dialog, with the amount repeated (AC-P1-6b)', async () => {
    const state = { draft: draft() };
    const calls = mockFetch(changeApi(state, () => ({ body: draft({ dailyBudget: 600, operation: op({ operation: 'budget' }) }) })));
    open();
    fireEvent.change(await screen.findByLabelText('Daily budget (₹)'), { target: { value: '600' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change budget on Meta' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Raise the daily budget?')).toBeInTheDocument();
    expect(patches(calls)).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole('button', { name: /Yes, raise to/ }));
    expect(await screen.findByText('Meta confirmed the new daily budget')).toBeInTheDocument();
    expect(JSON.parse(String(patches(calls)[0].init?.body))).toEqual({ dailyBudget: 600, confirmDailyBudget: 600 });
  });

  it('cancelling the increase sends nothing; a decrease needs no dialog', async () => {
    const state = { draft: draft() };
    const calls = mockFetch(changeApi(state, () => ({ body: draft({ dailyBudget: 300, operation: op({ operation: 'budget' }) }) })));
    open();
    const input = await screen.findByLabelText('Daily budget (₹)');
    fireEvent.change(input, { target: { value: '700' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change budget on Meta' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect(patches(calls)).toHaveLength(0);
    fireEvent.change(input, { target: { value: '300' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change budget on Meta' }));
    await waitFor(() => expect(patches(calls)).toHaveLength(1));
    expect(JSON.parse(String(patches(calls)[0].init?.body))).toEqual({ dailyBudget: 300 });
  });

  it('shows a refusal and an unconfirmed change as such, never as success (AC-P1-6c failure)', async () => {
    const state = { draft: draft() };
    let n = 0;
    mockFetch(changeApi(state, () => (n++ === 0
      ? { status: 409, body: { error: { code: 'not_eligible', message: 'Spending is blocked by the limit.', details: { eligibility: eligibility(false) } } } }
      : { body: draft({ operation: op({ operation: 'rename', state: 'unknown' }), error: 'Meta did not answer.' }) })));
    open();
    fireEvent.change(await screen.findByLabelText('Daily budget (₹)'), { target: { value: '900' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change budget on Meta' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: /Yes, raise to/ }));
    expect(await screen.findByText('Spending is blocked')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Campaign name'), { target: { value: 'Other name' } });
    fireEvent.click(screen.getByRole('button', { name: 'Rename on Meta' }));
    expect(await screen.findByText('Meta did not confirm the change')).toBeInTheDocument();
    expect(screen.queryByText('Meta confirmed the new campaign name')).not.toBeInTheDocument();
  });

  it('without ads:manage the controls are disabled and nothing is sent (AC-P1-6c permission denied)', async () => {
    const calls = mockFetch(studioApi({ draft: draft() }), EDITOR);
    open();
    expect(await screen.findByLabelText('Campaign name')).toBeDisabled();
    expect(screen.getByLabelText('Daily budget (₹)')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Rename on Meta' })).toBeDisabled();
    expect(screen.getByText('Only an Admin or Owner can change ads on Meta.')).toBeInTheDocument();
    expect(patches(calls)).toHaveLength(0);
  });

  it('a lifetime-budget ad offers no daily budget edit', async () => {
    const d = draft();
    mockFetch(studioApi({ draft: { ...d, payload: { ...d.payload, review: { ...d.payload.review, budget_type: 'lifetime' } } } }));
    open();
    expect(await screen.findByText(/This ad has a lifetime budget/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Daily budget (₹)')).not.toBeInTheDocument();
  });
});

describe('Batch 13: Meta controls on campaign detail and the Ads table (P1-6)', () => {
  const summary = (d: Draft) => ({ ...d });
  const linked = (state: { draft: Draft }, lists: Record<string, Draft[]>, extra: Handler = () => undefined): Handler =>
    studioApi(state, (url, init) => {
      const r = extra(url, init);
      if (r) return r;
      for (const [q, list] of Object.entries(lists)) if (url.includes(`/ads/studio/drafts?limit=50&${q}`)) return { body: list.map(summary) };
      return undefined;
    });
  const patches = (calls: { url: string; init?: RequestInit }[]) => calls.filter((c) => c.init?.method === 'PATCH' && c.url.endsWith('/business-campaign'));

  it('the ad drawer finds the ad\'s draft by Meta ad id; a budget increase still needs the dialog and ads:manage', async () => {
    const state = { draft: draft() };
    const calls = mockFetch(
      linked(state, { 'metaAdId=444': [state.draft] }, (url, init) =>
        url.endsWith('/business-campaign') && init?.method === 'PATCH' ? { body: draft({ dailyBudget: 650, operation: op({ operation: 'budget' }) }) } : undefined,
      ),
    );
    renderAt('/ads', <LiveAdControls metaAdId="444" />);
    expect(await screen.findByText('Change on Meta')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Pause on Meta' })).toBeEnabled();
    fireEvent.change(await screen.findByLabelText('Daily budget (₹)'), { target: { value: '650' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change budget on Meta' }));
    const dialog = await screen.findByRole('dialog');
    expect(patches(calls)).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole('button', { name: /Yes, raise to/ }));
    expect(await screen.findByText('Meta confirmed the new daily budget')).toBeInTheDocument();
    expect(JSON.parse(String(patches(calls)[0].init?.body))).toEqual({ dailyBudget: 650, confirmDailyBudget: 650 });
    expect(calls.some((c) => c.url.includes('metaAdId=444'))).toBe(true);
  });

  it('an Editor sees the state but cannot change anything (permission denied, AC-P1-6c)', async () => {
    const state = { draft: draft() };
    const calls = mockFetch(linked(state, { 'campaignId=cmp_1': [state.draft] }), EDITOR);
    renderAt('/campaigns/cmp_1', <LiveAdControls campaignId="cmp_1" />);
    expect(await screen.findByText('Only an Admin or Owner can change ads on Meta.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Rename on Meta' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Change budget on Meta' })).toBeDisabled();
    expect(screen.getByText('Only an Admin or Owner can start or pause ads.')).toBeInTheDocument();
    expect(patches(calls)).toHaveLength(0);
  });

  it('a demonstration workspace never sends changes to Meta', async () => {
    const state = { draft: draft({ workspaceDemo: true }) };
    mockFetch(linked(state, { 'metaAdId=444': [state.draft] }));
    renderAt('/ads', <LiveAdControls metaAdId="444" />);
    expect(await screen.findByText('Demonstration workspace: names and budgets are not changed on Meta from here.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Rename on Meta' })).toBeDisabled();
  });

  it('an ad not published from NADIA gets no controls; a campaign without a live ad shows nothing', async () => {
    const state = { draft: draft() };
    const calls = mockFetch(linked(state, { 'metaAdId=999': [], 'campaignId=cmp_2': [draft({ mode: 'dry_run', status: 'built' })] }));
    renderAt('/ads', <LiveAdControls metaAdId="999" />);
    expect(await screen.findByTestId('live-ad-controls-none')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Rename on Meta' })).toBeNull();
    expect(calls.some((c) => c.url.endsWith('/ads/studio/drafts/ads_abc'))).toBe(false);
  });

  it('a campaign whose only draft is not live renders no Meta controls', async () => {
    const state = { draft: draft() };
    mockFetch(linked(state, { 'campaignId=cmp_2': [draft({ mode: 'dry_run', status: 'built' })] }));
    const { container } = renderAt('/campaigns/cmp_2', <LiveAdControls campaignId="cmp_2" />);
    await waitFor(() => expect(container.querySelector('[role="status"], .animate-pulse')).toBeNull());
    expect(screen.queryByText('Change on Meta')).toBeNull();
  });
});

describe('Batch 17: live ad set / ad edits (P1-13)', () => {
  const editPosts = (calls: { url: string; init?: RequestInit }[]) =>
    calls.filter((c) => c.init?.method === 'POST' && c.url.endsWith('/ads/studio/drafts/ads_abc/edits'));
  const offered = (over: Partial<NonNullable<Draft['editOptions']>> = {}) =>
    ({ adSet: ['targeting', 'end_time'], ad: ['name'], reason: null, notOffered: {}, ...over }) as NonNullable<Draft['editOptions']>;

  it('offers only what the server lists and sends one edit with an idempotency key (AC-P1-13c)', async () => {
    const state = { draft: draft({ editOptions: offered() }) };
    const calls = mockFetch(studioApi(state, (url, init) => (url.endsWith('/edits') && init?.method === 'POST'
      ? { body: draft({ editOptions: offered(), operation: op({ operation: 'edit' }) }) } : undefined)));
    open();
    expect(await screen.findByTestId('live-edit-controls')).toBeInTheDocument();
    expect(screen.queryByLabelText('Bid amount (₹)')).toBeNull(); // not listed → not offered
    fireEvent.change(screen.getByLabelText('Minimum age'), { target: { value: '25' } });
    fireEvent.change(screen.getByLabelText('Gender'), { target: { value: 'all' } });
    fireEvent.click(screen.getByRole('button', { name: 'Change audience on Meta' }));
    await waitFor(() => expect(editPosts(calls)).toHaveLength(1));
    const sent = editPosts(calls)[0];
    expect(JSON.parse(String(sent.init?.body))).toEqual({ object: 'ad_set', field: 'targeting', value: { ageMin: 25, ageMax: draft().targeting.ageMax, gender: 'all' } });
    expect(header(sent.init, 'Idempotency-Key')).toBeTruthy();
    expect(await screen.findByText('Meta confirmed the change')).toBeInTheDocument();
    expect(screen.getByTestId('live-edit-not-offered')).toHaveTextContent('replacing the creative');
  });

  it('nothing is offered when the server lists no edits, and a refusal is never shown as success (AC-P1-13b)', async () => {
    const state = { draft: draft({ editOptions: offered({ adSet: [], ad: [], reason: 'operation_open' }) }) };
    mockFetch(studioApi(state));
    open();
    expect(await screen.findByTestId('live-edit-none')).toBeInTheDocument();
    expect(screen.queryByLabelText('Minimum age')).toBeNull();
    expect(screen.queryByLabelText('Ad name')).toBeNull();
  });

  it('a Meta refusal is reported as an error', async () => {
    const state = { draft: draft({ editOptions: offered({ adSet: [] }) }) };
    mockFetch(studioApi(state, (url, init) => (url.endsWith('/edits') && init?.method === 'POST'
      ? { status: 502, body: { error: { code: 'meta_error', message: 'Meta refused the change.' } } } : undefined)));
    open();
    fireEvent.change(await screen.findByLabelText('Ad name'), { target: { value: 'New synthetic name' } });
    fireEvent.click(screen.getByRole('button', { name: 'Rename ad on Meta' }));
    expect(await screen.findByText('Could not change the ad')).toBeInTheDocument();
    expect(screen.queryByText('Meta confirmed the change')).not.toBeInTheDocument();
  });
});

describe('Batch 17: copies on Meta (P1-13)', () => {
  const copyPosts = (calls: { url: string; init?: RequestInit }[]) =>
    calls.filter((c) => c.init?.method === 'POST' && c.url.endsWith('/ads/studio/drafts/ads_abc/copies'));

  it('asks for confirmation, sends one copy request with an idempotency key, and reports the paused copy (AC-P1-13a)', async () => {
    const state = { draft: draft({ canCopy: true }) };
    const calls = mockFetch(studioApi(state, (url, init) => (url.endsWith('/copies') && init?.method === 'POST'
      ? { body: draft({ id: 'ads_copy', status: 'built', canCopy: false }) } : undefined)));
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Copy on Meta (paused)' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('PAUSED');
    expect(copyPosts(calls)).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create paused copy' }));
    await waitFor(() => expect(copyPosts(calls)).toHaveLength(1));
    expect(header(copyPosts(calls)[0].init, 'Idempotency-Key')).toBeTruthy();
    expect(await screen.findByText('Meta created a paused copy')).toBeInTheDocument();
  });

  it('is not offered when the server says no', async () => {
    mockFetch(studioApi({ draft: draft({ canCopy: false, copyBlocked: 'operation_open' }) }));
    open();
    expect(await screen.findByTestId('campaign-change-controls')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Copy on Meta (paused)' })).toBeNull();
  });
});

describe('Batch 17: previews (P1-12)', () => {
  const preview = (over: Record<string, unknown> = {}) => ({
    platform: 'facebook', format: 'feed', adFormat: 'MOBILE_FEED_STANDARD', source: 'meta', label: 'Meta preview',
    src: 'https://www.facebook.com/ads/api/preview_iframe.php?d=AQ&t=AQ', sandbox: 'allow-scripts allow-same-origin allow-popups',
    origins: ['https://www.facebook.com'], reason: null, note: 'Rendered by Meta.', ...over,
  });
  const withPreview = (body: unknown) => (url: string) => (url.includes('/ads/studio/drafts/ads_abc/preview?') ? { body } : undefined);

  it('frames Meta’s preview in a sandboxed iframe without a referrer (AC-P1-12b)', async () => {
    mockFetch(studioApi({ draft: draft() }, withPreview(preview())));
    open();
    const frame = await screen.findByTestId('meta-preview-frame');
    expect(frame).toHaveAttribute('sandbox', 'allow-scripts allow-same-origin allow-popups');
    expect(frame).toHaveAttribute('referrerpolicy', 'no-referrer');
    expect(frame.getAttribute('src')).toMatch(/^https:\/\/www\.facebook\.com\/ads\/api\/preview_iframe\.php/);
  });

  it('never frames a link outside the allowed origins, and labels the mock-up (AC-P1-12a)', async () => {
    mockFetch(studioApi({ draft: draft() }, withPreview(preview({ src: 'https://evil.example/x' }))));
    open();
    expect(await screen.findByTestId('preview-mockup')).toHaveTextContent('Not a Meta preview');
    expect(screen.queryByTestId('meta-preview-frame')).toBeNull();
  });
});

describe('Batch 17: audience estimate (P1-10)', () => {
  it('shows Meta’s estimate, or says it is unavailable (AC-P1-10b)', async () => {
    mockFetch(studioApi({ draft: draft() }, (url) => (url.endsWith('/ads/studio/drafts/ads_abc/estimate')
      ? { body: { lower: 12000, upper: 15000, ready: true, available: true, reason: null, note: 'Meta’s estimate.' } } : undefined)));
    open();
    expect(await screen.findByTestId('estimate-value')).toHaveTextContent('12,000 to 15,000 people a month');
  });

  it('an unreadable estimate is shown as unavailable', async () => {
    mockFetch(studioApi({ draft: draft() }, (url) => (url.endsWith('/ads/studio/drafts/ads_abc/estimate')
      ? { body: { lower: null, upper: null, ready: null, available: false, reason: 'unexpected_estimate', note: 'No estimate.' } } : undefined)));
    open();
    expect(await screen.findByTestId('estimate-value')).toHaveTextContent('Estimate unavailable');
  });
});
