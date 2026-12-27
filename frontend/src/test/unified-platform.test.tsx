/**
 * Unified Facebook + Instagram (docs/UNIFIED_PLATFORM_PLAN.md, Part C), demo mode: old Ad Studio / Ad leads links
 * redirect, the Leads page has platform tabs with counts and opens the right drawer, the dashboard platform switch
 * lives in the URL and changes the numbers, and Campaigns has platform chips and a Drafts view.
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { ADS_TABS } from '@/features/ads/AdsTabs';
import { clearQueryCache } from '@/hooks/useQuery';
import { demoDashboardSummary } from '@/services/dashboard';
import { demoUnifiedLeads } from '@/services/unifiedLeads';
import { leadOrigin } from '@/types/unifiedLeads';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 15000 });
preloadPages(() => import('@/pages/DashboardPage'));

function renderAt(path: string) {
  const router = createMemoryRouter(withProviders(routes), {
    initialEntries: [path],
  });
  render(<RouterProvider router={router} />);
  return router;
}

const inr = (v: number) => `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: v < 1000 ? 2 : 0 }).format(v)}`;

beforeEach(() => clearQueryCache());

describe('redirects and tabs', () => {
  it('sends /ads/studio to New campaign and keeps ?draft=', async () => {
    const router = renderAt('/ads/studio?draft=ads_missing');
    await waitFor(() => expect(router.state.location.pathname).toBe('/campaigns/new'));
    expect(router.state.location.search).toBe('?draft=ads_missing');
    expect(await screen.findByRole('heading', { name: 'Not found' })).toBeInTheDocument();
  });

  it('sends /ads/leads to the Facebook tab of Leads and keeps the status filter', async () => {
    const router = renderAt('/ads/leads?status=esaf_pitch');
    await waitFor(() => expect(router.state.location.pathname).toBe('/leads'));
    const params = new URLSearchParams(router.state.location.search);
    expect(params.get('platform')).toBe('facebook');
    expect(params.get('qualification')).toBe('esaf_pitch');
  });

  it('has no Ad Studio or Ad leads tab in the Ads module', () => {
    const targets = ADS_TABS.map((tab) => tab.to);
    expect(targets).not.toContain('/ads/studio');
    expect(targets).not.toContain('/ads/leads');
  });

  it('opens the New campaign page from the Campaigns page button', async () => {
    const router = renderAt('/campaigns');
    const main = await screen.findByRole('main');
    fireEvent.click(await within(main).findByRole('button', { name: 'New campaign' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/campaigns/new'));
    expect(
      await screen.findByRole('radiogroup', {
        name: 'Where should this campaign run?',
      }),
    ).toBeInTheDocument();
  });
});

describe('Leads page: All / Facebook / Instagram', () => {
  it('shows platform tabs with counts and filters the rows', async () => {
    const all = demoUnifiedLeads();
    expect(all.counts.facebook).toBeGreaterThan(0);
    expect(all.counts.instagram).toBeGreaterThan(0);
    // An Instagram ad lead counts as an Instagram lead, together with comment / DM leads.
    expect(demoUnifiedLeads({ platform: 'instagram', pageSize: 500 }).items.some((l) => l.kind === 'ad')).toBe(true);

    const router = renderAt('/leads');
    const tabs = await screen.findByRole('tablist', {
      name: 'Leads by platform',
    });
    const fbTab = await within(tabs).findByRole('tab', {
      name: new RegExp(`Facebook leads\\s*${all.counts.facebook}`),
    });
    expect(
      within(tabs).getByRole('tab', {
        name: new RegExp(`All leads\\s*${all.counts.all}`),
      }),
    ).toBeInTheDocument();
    expect(
      within(tabs).getByRole('tab', {
        name: new RegExp(`Instagram leads\\s*${all.counts.instagram}`),
      }),
    ).toBeInTheDocument();

    fireEvent.click(fbTab);
    await waitFor(() => expect(router.state.location.search).toContain('platform=facebook'));
    await waitFor(() => {
      // Every row on the Facebook tab is counted under Facebook, and its chip says why (lead form, tag or Meta's own value).
      const chips = screen.getAllByTestId('lead-attribution-chip');
      expect(chips.length).toBeGreaterThan(0);
      expect(chips.every((c) => c.getAttribute('data-counted-under') === 'facebook')).toBe(true);
      expect(chips.every((c) => c.textContent?.startsWith('Meta ad · Facebook'))).toBe(true);
    });
    expect(screen.getAllByText('Facebook lead form').length).toBeGreaterThan(0);
  }, 30000);

  it('opens the lead-form drawer for an ad lead and the Instagram drawer for an Instagram lead', async () => {
    const adLead = demoUnifiedLeads({ platform: 'facebook' }).items[0];
    renderAt(`/leads?platform=facebook&lead=${encodeURIComponent(adLead.id)}`);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Lead form lead')).toBeInTheDocument();
    expect(within(dialog).getByText('Facebook lead')).toBeInTheDocument();
    expect(within(dialog).getByRole('region', { name: 'SBI / ESAF fit' })).toBeInTheDocument();
    expect(within(dialog).getByText('Form answers')).toBeInTheDocument();
    expect(within(dialog).getByText('Ad form')).toBeInTheDocument();
  }, 30000);

  it('shows the origin as a second chip and filters by origin (kept in the URL)', async () => {
    expect(leadOrigin({ kind: 'ad', sourceLabel: 'Instagram lead form' })).toBe('ad_form');
    expect(leadOrigin({ kind: 'instagram', sourceLabel: 'Instagram comment' })).toBe('comment');
    expect(leadOrigin({ kind: 'instagram', sourceLabel: 'Instagram DM' })).toBe('dm');
    expect(leadOrigin({ kind: 'instagram', sourceLabel: 'Instagram bio link' })).toBe('website');

    const router = renderAt('/leads');
    await screen.findAllByTestId('lead-origin-chip');
    fireEvent.change(screen.getByRole('combobox', { name: 'Filter by origin' }), { target: { value: 'comment' } });
    await waitFor(() => expect(router.state.location.search).toContain('origin=comment'));
    await waitFor(() => {
      const chips = screen.getAllByTestId('lead-origin-chip').map((c) => c.textContent);
      expect(chips.length).toBeGreaterThan(0);
      expect(chips.every((c) => c?.endsWith('Comment'))).toBe(true);
    });
    // Comment leads are Instagram leads.
    expect(screen.getAllByTestId('lead-attribution-chip').every((c) => c.getAttribute('data-counted-under') === 'instagram')).toBe(true);
  }, 30000);

  it('keeps old ?lead=<id> links working (Instagram lead drawer)', async () => {
    renderAt('/leads?lead=lead-sunita-devi');
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('region', { name: 'SBI / ESAF fit' })).toBeInTheDocument();
    expect(within(dialog).getByText('Instagram lead')).toBeInTheDocument();
  }, 30000);
});

describe('Dashboard platform switch', () => {
  // Transform the lazily-loaded Dashboard once first: its cold load (it now also carries the live Instagram sections)
  // could outlast the find timeout when this file runs after the others.
  beforeAll(async () => {
    await import('@/pages/DashboardPage');
  }, 60000);

  it('shows combined Total spent with the split, both lead counts and the cost comparison for All', async () => {
    const s = demoDashboardSummary('all');
    const fb = s.byPlatform.facebook.adSpendInr!;
    const ig = s.byPlatform.instagram.adSpendInr!;
    expect(fb + ig).toBe(s.kpis.adSpendInr);
    renderAt('/dashboard');
    const ads = await screen.findByTestId('ads-kpis');
    expect(within(ads).getByText('Total spent')).toBeInTheDocument();
    expect(within(ads).getByText(inr(fb + ig))).toBeInTheDocument();
    expect(within(ads).getByTestId('spent-split')).toHaveTextContent(`Facebook ${inr(fb)} · Instagram ${inr(ig)}`);
    const leads = screen.getByTestId('platform-leads');
    expect(within(leads).getByText('Facebook leads')).toBeInTheDocument();
    expect(within(leads).getByText('Instagram leads')).toBeInTheDocument();
    expect(screen.getByText('Facebook vs Instagram cost')).toBeInTheDocument();
  }, 30000);

  it('keeps the platform in the URL, keeps the combined total and hides Instagram-only sections for Facebook', async () => {
    const s = demoDashboardSummary('facebook');
    const total = s.byPlatform.facebook.adSpendInr! + s.byPlatform.instagram.adSpendInr!;
    const router = renderAt('/dashboard?platform=facebook');
    const ads = await screen.findByTestId('ads-kpis');
    expect(within(ads).getByText(inr(total))).toBeInTheDocument();
    expect(within(ads).getByTestId('spent-split')).toHaveTextContent(`Facebook ${inr(s.byPlatform.facebook.adSpendInr!)} of ${inr(total)}`);
    // Cost per lead follows the selected platform.
    expect(within(ads).getByText(inr(s.byPlatform.facebook.costPerLeadInr!))).toBeInTheDocument();
    expect(within(screen.getByTestId('platform-kpis')).getByText('Facebook leads')).toBeInTheDocument();
    expect(screen.queryByTestId('platform-leads')).toBeNull();
    expect(screen.getAllByText('Instagram only').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('tab', { name: /Instagram/ }));
    await waitFor(() => expect(router.state.location.search).toBe('?platform=instagram'));
    const igAds = await screen.findByTestId('ads-kpis');
    await waitFor(() => expect(within(igAds).getByTestId('spent-split')).toHaveTextContent(/^Instagram ₹.* of ₹/));
    expect(within(screen.getByTestId('platform-kpis')).getByText('Instagram leads')).toBeInTheDocument();
    expect(screen.queryByText('Instagram only')).toBeNull();
  }, 30000);
});

describe('Campaigns: platform chips and drafts', () => {
  it('filters by platform (Both campaigns count for each) and lists drafts grouped by platform', async () => {
    const router = renderAt('/campaigns');
    const chips = await screen.findByRole('tablist', {
      name: 'Filter by platform',
    });
    fireEvent.click(within(chips).getByRole('tab', { name: /Facebook/ }));
    await waitFor(() => expect(router.state.location.search).toContain('platform=facebook'));
    expect(await screen.findByText('Eko Kiosk Festival Drive')).toBeInTheDocument(); // facebook
    expect(screen.getByText('SBI CSP Mitra Recruitment')).toBeInTheDocument(); // both
    expect(screen.queryByText('SBI CSP October Campaign')).toBeNull(); // instagram only

    fireEvent.click(screen.getByRole('tab', { name: /Ad drafts/ }));
    await waitFor(() => expect(router.state.location.search).toContain('view=drafts'));
    expect(await screen.findByRole('region', { name: 'Facebook' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Facebook + Instagram' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Instagram' })).toBeNull();
  }, 30000);
});
