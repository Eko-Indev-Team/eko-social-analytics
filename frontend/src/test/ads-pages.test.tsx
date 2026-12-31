import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { clearQueryCache } from '@/hooks/useQuery';
import { adsService } from '@/services/ads';
import { adsDataService } from '@/services/adsData';
import { adsReportsService } from '@/services/adsReports';
import { unifiedLeadsService } from '@/services/unifiedLeads';
import type { Permission } from '@/types/auth';

/** Permissions the test takes away (demo mode otherwise grants everything). */
const denied = new Set<Permission>();
vi.mock('@/app/AuthContext', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/app/AuthContext')>();
  return {
    ...mod,
    useAuth: () => {
      const value = mod.useAuth();
      return { ...value, can: (p: Permission) => !denied.has(p) && value.can(p) };
    },
  };
});

function renderAt(path: string) {
  const router = createMemoryRouter(withProviders(routes), { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

describe('Ads dashboard (demo mode)', () => {
  beforeEach(() => {
    clearQueryCache();
    denied.clear();
  });

  it('shows the sync status, numbers, lead quality and the ads table; opens an ad', async () => {
    const router = renderAt('/ads');
    expect(await screen.findByRole('heading', { level: 1, name: 'Ads' }, { timeout: 15000 })).toBeInTheDocument();
    const banner = (await screen.findByText(/Last synced/)).closest('[role="status"]') as HTMLElement;
    expect(within(banner).getByRole('button', { name: /Sync now/ })).toBeInTheDocument();
    expect((await screen.findAllByText('Total spent')).length).toBeGreaterThan(0);
    expect(screen.getByText('Facebook vs Instagram cost')).toBeInTheDocument();
    expect(screen.getAllByTestId('spent-split')[0]).toHaveTextContent(/^Facebook ₹.* · Instagram ₹/);
    expect(screen.getByText('How good are the leads?')).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Ads pages' })).toBeInTheDocument();

    const row = await screen.findByRole('row', { name: /Open ad Demo ad · CSP shop owner \(Hindi\)/ });
    fireEvent.click(row);
    const drawer = await screen.findByRole('dialog');
    expect(await within(drawer).findByText('8 pincodes targeted')).toBeInTheDocument();
    expect(within(drawer).getByText('Age and gender')).toBeInTheDocument();
    expect(await within(drawer).findByText('Leads from this ad')).toBeInTheDocument();
    expect(within(drawer).getByRole('button', { name: /Download Excel/ })).toBeInTheDocument();
    expect(router.state.location.search).toContain('ad=');
  }, 30000);

  it('search narrows the ads table', async () => {
    renderAt('/ads');
    const search = await screen.findByRole('searchbox', { name: 'Search ads' }, { timeout: 15000 });
    await screen.findByRole('row', { name: /Demo ad · Punjab villages/ });
    fireEvent.change(search, { target: { value: 'Punjab' } });
    await waitFor(() => expect(screen.queryByRole('row', { name: /CSP shop owner/ })).toBeNull());
    expect(screen.getByRole('row', { name: /Demo ad · Punjab villages/ })).toBeInTheDocument();
  }, 30000);

  it('hides Sync now without ads:manage and the download without ads:leads', async () => {
    denied.add('ads:manage');
    denied.add('ads:leads');
    renderAt('/ads');
    const banner = (await screen.findByText(/Last synced/, undefined, { timeout: 15000 })).closest('[role="status"]') as HTMLElement;
    expect(within(banner).queryByRole('button', { name: /Sync now/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Download all leads/ })).toBeNull();
  }, 30000);

  it('tells an admin how to connect Meta when it is not configured', async () => {
    const spy = vi.spyOn(adsService, 'status').mockResolvedValue({
      configured: false, signupsConfigured: false, studioPublishConfigured: false, lastSyncedAt: null, lastSyncStatus: null,
      lastErrorCode: null, lastErrorMessage: null, tokenExpired: false, currentJob: null, adCount: 0, leadCount: 0, canSync: true, canSeeLeads: true,
    });
    renderAt('/ads');
    expect(await screen.findByText('Meta Ads is not connected yet', undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText(/connects a Facebook business and selects an ad account/)).toBeInTheDocument();
    expect(screen.queryByText(/META_ADS_ACCESS_TOKEN/)).not.toBeInTheDocument();
    spy.mockRestore();
  }, 30000);

  it('never shows a broken workspace connection as healthy, even with stored ads (ADS-OAUTH-1)', async () => {
    const spy = vi.spyOn(adsService, 'status').mockResolvedValue({
      configured: false, signupsConfigured: false, studioPublishConfigured: false, lastSyncedAt: '2026-11-10T10:00:00Z', lastSyncStatus: 'succeeded',
      lastErrorCode: null, lastErrorMessage: null, tokenExpired: false, currentJob: null, adCount: 12, leadCount: 40, canSync: true, canSeeLeads: true,
      connection: { configured: false, via: 'workspace', status: 'needs_attention', accountId: 'act_5550000000000042', reason: 'Reauthorize the Facebook business connection.' },
    });
    renderAt('/ads');
    expect(await screen.findByText('The Meta Ads connection needs attention', undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText(/Reauthorize the Facebook business connection\./)).toBeInTheDocument();
    expect(screen.queryByText(/Last synced/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Sync now' })).not.toBeInTheDocument();
    spy.mockRestore();
  }, 30000);

  it('shows a red banner when the Meta token expired', async () => {
    const spy = vi.spyOn(adsService, 'status').mockResolvedValue({
      configured: true, signupsConfigured: false, studioPublishConfigured: false, lastSyncedAt: '2026-11-10T10:00:00Z', lastSyncStatus: 'failed',
      lastErrorCode: 'TOKEN_EXPIRED', lastErrorMessage: 'expired', tokenExpired: true, currentJob: null, adCount: 12, leadCount: 40, canSync: true, canSeeLeads: true,
    });
    renderAt('/ads');
    expect(await screen.findByRole('alert', undefined, { timeout: 15000 })).toHaveTextContent('The Meta token has expired');
    spy.mockRestore();
  }, 30000);
});

describe('Ad form leads on the one Leads page (demo mode)', () => {
  beforeEach(() => {
    clearQueryCache();
    denied.clear();
  });

  it('redirects the old Ad leads link, filters by fit and records a Pitch ESAF answer', async () => {
    const router = renderAt('/ads/leads?status=esaf_pitch');
    expect(await screen.findByRole('heading', { level: 1, name: 'Leads' }, { timeout: 15000 })).toBeInTheDocument();
    expect(router.state.location.search).toContain('qualification=esaf_pitch');
    const groups = await screen.findAllByRole('group', { name: /ESAF answer for Demo Lead/ });
    const group = groups[0];
    const name = group.getAttribute('aria-label')!.replace('ESAF answer for ', '');
    fireEvent.click(within(group).getByRole('button', { name: /Yes/ }));
    expect(await screen.findByText('ESAF answer saved')).toBeInTheDocument();
    // The lead leaves the "Pitch ESAF" filter (to ESAF strong or Check details).
    await waitFor(() => expect(screen.queryByRole('group', { name: `ESAF answer for ${name}` })).toBeNull());
  }, 30000);

  it('opens an ad-form lead with its reasons in plain words and the form answers', async () => {
    renderAt('/leads?origin=ad_form&qualification=not_qualified');
    const rows = await screen.findAllByRole('row', { name: /Open lead Demo Lead/ }, { timeout: 15000 });
    fireEvent.click(rows[0]);
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('Highest education')).toBeInTheDocument();
    expect(within(dialog).getAllByText(/Studied below 12th|Cannot invest|Pincode is outside the SBI area/).length).toBeGreaterThan(0);
  }, 30000);

  it('masks contact details and hides the ESAF buttons without ads:leads / write', async () => {
    denied.add('ads:leads');
    denied.add('write');
    const spy = vi.spyOn(unifiedLeadsService, 'list').mockResolvedValue({
      items: [
        {
          id: 'ad:1', kind: 'ad', platform: 'facebook', name: null, phoneMasked: '•••••• 0001', location: null, pincode: '273001', sourceLabel: 'Facebook lead form',
          campaignId: null, campaignName: 'Demo', adName: 'Demo ad', createdAt: '2026-11-18T04:30:00Z', status: null, qualificationStatus: 'esaf_pitch', esafResponse: null,
        },
      ],
      total: 1,
      counts: { all: 1, facebook: 1, instagram: 0 },
    });
    renderAt('/leads?platform=facebook');
    expect(await screen.findByText('Some names and phone numbers are hidden', undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(await screen.findByText('•••••• 0001')).toBeInTheDocument();
    expect(screen.getByText('Hidden')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Yes$/ })).toBeNull();
    spy.mockRestore();
  }, 30000);
});

describe('NADIA Leads: SBI / ESAF fit (demo mode)', () => {
  beforeEach(() => {
    clearQueryCache();
    denied.clear();
  });

  it('recomputes the status after saving answers', async () => {
    renderAt('/leads?lead=lead-sunita-devi');
    const section = await screen.findByRole('region', { name: 'SBI / ESAF fit' }, { timeout: 15000 });
    expect(within(section).getByText('Pitch ESAF')).toBeInTheDocument();
    const selects = within(section).getAllByRole('combobox');
    fireEvent.change(selects[1], { target: { value: 'yes' } }); // Said yes to ESAF?
    fireEvent.click(within(section).getByRole('button', { name: 'Save answers' }));
    await waitFor(() => expect(within(section).getByText('Strongly qualified · ESAF')).toBeInTheDocument());
  }, 30000);
});

describe('Ads dashboard: unreadable insights (M-18)', () => {
  beforeEach(() => clearQueryCache());

  it('names ads whose insights could not be read and shows "—", never 0', async () => {
    const realSummary = await adsService.summary();
    const realList = await adsService.list();
    const failed = { ...realList[0], metrics: { ...realList[0].metrics, spend: null, impressions: null, reach: null, clicks: null, ctr: null, cpc: null, cpm: null, leads: null, insightsStatus: 'failed' as const } };
    const summary = vi.spyOn(adsService, 'summary').mockResolvedValue({ ...realSummary, insightsComplete: false, insightsMissing: [{ adId: failed.id, adName: failed.adName, status: 'failed' }] });
    const list = vi.spyOn(adsService, 'list').mockResolvedValue([failed]);
    renderAt('/ads');
    expect(await screen.findByText('Numbers for 1 ads could not be read from Meta', undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText((text) => text.includes('left out of the totals below') && text.includes(failed.adName ?? failed.id))).toBeInTheDocument();
    const row = await screen.findByRole('row', { name: (name) => name.includes(`Open ad ${failed.adName}`) });
    expect(within(row).getByTitle("Meta did not return this ad's numbers at the last refresh")).toHaveTextContent('—');
    expect(within(row).queryByText('₹0')).toBeNull();
    summary.mockRestore();
    list.mockRestore();
  }, 30000);
});

describe('Ads Overview and Experiments: unreadable insights (M-18)', () => {
  beforeEach(() => clearQueryCache());
  const missing = [{ adId: '9001', adName: 'Ad that failed', status: 'failed' as const }];

  it('Overview names the ads left out of the Lead Form count', async () => {
    const real = await adsReportsService.overview();
    const spy = vi.spyOn(adsReportsService, 'overview').mockResolvedValue({ ...real, insightsMissing: missing });
    renderAt('/ads/overview');
    expect(await screen.findByText('Numbers for 1 ads could not be read from Meta', undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText((text) => text.includes('left out of the comparison') && text.includes('Ad that failed'))).toBeInTheDocument();
    spy.mockRestore();
  }, 30000);

  it('Experiments names the ads left out of every experiment', async () => {
    const real = await adsReportsService.experiments();
    const spy = vi.spyOn(adsReportsService, 'experiments').mockResolvedValue({ ...real, insightsMissing: missing });
    renderAt('/ads/experiments');
    expect(await screen.findByText('Numbers for 1 ads could not be read from Meta', undefined, { timeout: 15000 })).toBeInTheDocument();
    spy.mockRestore();
  }, 30000);

  it('Experiments shows no notice when every ad was read', async () => {
    const real = await adsReportsService.experiments();
    const spy = vi.spyOn(adsReportsService, 'experiments').mockResolvedValue({ ...real, insightsMissing: [] });
    renderAt('/ads/experiments');
    await screen.findByText((text) => text.startsWith('Experiments already run'), undefined, { timeout: 15000 });
    expect(screen.queryByText(/could not be read from Meta/)).toBeNull();
    spy.mockRestore();
  }, 30000);
});

describe('Ads dashboard: totals for a date range (M-9)', () => {
  beforeEach(() => clearQueryCache());

  it('shows the default range, refetches for a chosen range and states the day basis', async () => {
    const spy = vi.spyOn(adsDataService, 'totals');
    renderAt('/ads');
    expect(await screen.findByText('Ads in a date range', undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(await screen.findByTestId('ads-period-label')).toHaveTextContent(/both days included.*own calendar day/);
    expect(spy).toHaveBeenCalledWith({});
    // The default From is today minus 30 days: pick a different day so the change is real whatever today is.
    const from = screen.getByLabelText('From') as HTMLInputElement;
    const since = from.value === '2026-11-20' ? '2026-11-21' : '2026-11-20';
    fireEvent.change(from, { target: { value: since } });
    await waitFor(() => expect(spy).toHaveBeenLastCalledWith({ since }));
    expect(await screen.findByRole('button', { name: 'Last 30 days' })).toBeInTheDocument();
    spy.mockRestore();
  }, 30000);

  it('keeps currencies apart and never shows unread days as zero', async () => {
    const m = { impressions: 1000, clicks: 50, linkClicks: 40, leads: 5, spend: 250, ctr: 5, cpc: 5, cpm: 250, cpl: 50, reach: null, reachStatus: 'not_additive' as const, daysWithData: 7 };
    const spy = vi.spyOn(adsDataService, 'totals').mockResolvedValue({
      since: '2026-12-01', until: '2026-12-07', defaultRange: false, timezone: 'Asia/Kolkata', dayBasis: 'ad_account_timezone', complete: false,
      groups: [
        { currency: 'INR', accountIds: ['1'], coverage: 'full', metrics: m },
        { currency: 'USD', accountIds: ['2'], coverage: 'none', metrics: null },
      ],
      accounts: [],
    });
    renderAt('/ads');
    const groups = await screen.findAllByTestId('ads-period-group', undefined, { timeout: 15000 });
    expect(groups).toHaveLength(2);
    expect(within(groups[0]).getByText('INR')).toBeInTheDocument();
    expect(within(groups[0]).getByText(/the same person can be counted on several days/)).toBeInTheDocument();
    expect(within(groups[1]).getByText('No days read yet')).toBeInTheDocument();
    expect(within(groups[1]).getByText(/No stored days in this range/)).toBeInTheDocument();
    expect(within(groups[1]).queryByText('$0')).toBeNull();
    spy.mockRestore();
  }, 30000);
});
