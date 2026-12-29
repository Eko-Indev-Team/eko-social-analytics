/**
 * The campaign form's "Instagram account" dropdown in a live workspace (api mode, mocked fetch): it lists the workspace's
 * connected Instagram account from /integrations/instagram/accounts (a live workspace has no sample accounts in
 * /accounts), and an account that is not connected is shown disabled.
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0 },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { render, screen } from '@testing-library/react';
import { AccountFields } from '@/features/campaigns/CampaignFormFields';
import { emptyCampaignForm } from '@/features/campaigns/campaignUtils';
import { accountService } from '@/services/accounts';

const connection = (id: string, username: string, status: string, name: string | null = null) => ({
  id, source: 'instagram_api', igUserId: `ig-${id}`, username, name, accountType: 'BUSINESS', profilePictureUrl: null, followersCount: 10,
  followsCount: 1, mediaCount: 1, status, grantedScopes: ['instagram_business_basic'], connectedAt: '2026-12-01T08:00:00Z',
  tokenExpiresAt: null, lastSyncedAt: null, lastSyncAttemptAt: null, lastSyncStatus: null, lastErrorCode: null, lastErrorMessage: null,
  insightsAvailable: true, commentsAvailable: true,
});

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

function stubApi(samples: unknown[], connections: unknown[]) {
  const fn = vi.fn((url: string) => {
    const path = url.replace('http://api.test/api/v1', '').split('?')[0];
    if (path === '/accounts') return Promise.resolve(json(200, samples));
    if (path === '/integrations/instagram/accounts') return Promise.resolve(json(200, connections));
    return Promise.resolve(json(503, { error: { code: 'unavailable', message: 'not under test', details: {} } }));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

describe('campaign Instagram account options', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('lists the live workspace connection when there are no sample accounts', async () => {
    stubApi([], [connection('igc_live1', 'ekobharat', 'connected', 'Eko Bharat'), connection('igc_old', 'old_brand', 'needs_reauth')]);
    const options = await accountService.campaignOptions();
    expect(options).toEqual([
      { id: 'igc_live1', displayName: 'Eko Bharat', handle: 'ekobharat', status: 'connected' },
      { id: 'igc_old', displayName: 'old_brand', handle: 'old_brand', status: 'needs_reauth' },
    ]);
  });

  it('keeps the demo workspace sample accounts', async () => {
    stubApi([{ id: 'acc-ekoindia', displayName: 'Eko India', handle: 'ekoindia', status: 'connected' }], []);
    expect(await accountService.campaignOptions()).toEqual([{ id: 'acc-ekoindia', displayName: 'Eko India', handle: 'ekoindia', status: 'connected' }]);
  });

  it('shows a connected account as selectable and one that is not connected as disabled', () => {
    render(
      <AccountFields
        values={emptyCampaignForm('', 'instagram')}
        errors={{}}
        onChange={() => {}}
        accounts={[
          { id: 'igc_live1', displayName: 'Eko Bharat', handle: 'ekobharat', status: 'connected' },
          { id: 'igc_old', displayName: 'old_brand', handle: 'old_brand', status: 'needs_reauth' },
        ]}
      />,
    );
    const live = screen.getByRole('option', { name: 'Eko Bharat (@ekobharat)' }) as HTMLOptionElement;
    const old = screen.getByRole('option', { name: /old_brand \(@old_brand\).*not connected/ }) as HTMLOptionElement;
    expect(live.disabled).toBe(false);
    expect(old.disabled).toBe(true);
  });
});
