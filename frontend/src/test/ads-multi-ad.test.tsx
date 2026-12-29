import type { ReactNode } from 'react';
import { render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { ExistingTargetCard, ExternalControlHelp } from '@/features/ad-studio/MultiAd';
import { clearQueryCache } from '@/hooks/useQuery';
import { I18nProvider } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { Draft, ExistingAdSet, ExistingTarget, ExistingTargets } from '@/types/adStudio';

const inEnglish = (node: ReactNode) => render(<I18nProvider initial="en">{node}</I18nProvider>);

const openAddAds = () => {
  const router = createMemoryRouter(withProviders(routes), { initialEntries: ['/campaigns/add-ads'] });
  render(<RouterProvider router={router} />);
};

const targets = (over: Partial<ExistingTargets> = {}): ExistingTargets => ({
  externalAdsControl: 'full',
  maxAds: 4,
  recommendedMax: 4,
  campaigns: [
    {
      id: '555',
      name: 'ESAF - Agent Leads',
      status: 'ACTIVE',
      effectiveStatus: 'ACTIVE',
      objective: 'OUTCOME_LEADS',
      accountId: '42',
      currency: 'INR',
      dailyBudget: null,
      lifetimeBudget: null,
      owner: 'external',
      createAllowed: true,
      adSets: [{ id: '777', name: 'ESAF - Agent Leads', status: 'ACTIVE', effectiveStatus: 'ACTIVE', optimizationGoal: 'OFFSITE_CONVERSIONS', dailyBudget: 1000, lifetimeBudget: null, activeAds: 3 }],
    },
  ],
  ...over,
});

const adSet = (over: Partial<ExistingAdSet> = {}): ExistingAdSet => ({
  campaignId: '555',
  campaignName: 'ESAF - Agent Leads',
  campaignObjective: 'OUTCOME_LEADS',
  campaignStatus: 'ACTIVE',
  adSetId: '777',
  adSetName: 'ESAF - Agent Leads',
  adSetStatus: 'ACTIVE',
  optimizationGoal: 'OFFSITE_CONVERSIONS',
  billingEvent: 'IMPRESSIONS',
  bidStrategy: null,
  destinationType: 'WEBSITE',
  promotedObject: {},
  specialAdCategories: ['NONE'],
  budgetLevel: 'ad_set',
  budgetKind: 'daily',
  budgetAmount: 1000,
  sharedDailyBudget: 1000,
  activeAds: 3,
  recommendedMax: 4,
  platform: 'both',
  supported: true,
  reason: null,
  campaignOwner: 'external',
  externalAdsControl: 'full',
  createAllowed: true,
  readAt: '2026-12-29T06:30:00+00:00',
  ...over,
});

const target = (over: Partial<ExistingTarget> = {}): ExistingTarget => ({
  campaignId: '555',
  campaignName: 'ESAF - Agent Leads',
  adSetId: '777',
  adSetName: 'Agent Leads ad set',
  optimizationGoal: 'OFFSITE_CONVERSIONS',
  destinationType: 'WEBSITE',
  promotedObject: {},
  specialAdCategories: [],
  budgetLevel: 'ad_set',
  budgetKind: 'daily',
  budgetAmount: 1000,
  sharedDailyBudget: 1000,
  activeAds: 3,
  newAds: 2,
  adsAfter: 5,
  recommendedMax: 4,
  overRecommended: true,
  campaignOwner: 'external',
  externalAdsControl: 'off',
  createAllowed: false,
  readAt: null,
  ...over,
});

describe('Several ads, one budget', () => {
  beforeEach(() => clearQueryCache());
  afterEach(() => vi.restoreAllMocks());

  it('shows the Owner setting card on the Add ads screen when the setting is not Full (sample data: Off)', async () => {
    openAddAds();
    const needed = await screen.findByTestId('external-control-needed', {}, { timeout: 15000 });
    expect(within(needed).getByText('New ads need the setting "Campaigns created in Ads Manager" set to Full')).toBeInTheDocument();
    expect(within(needed).getByText('It is Off now.', { exact: false })).toBeInTheDocument();
    expect(await within(needed).findByText('Campaigns created in Ads Manager')).toBeInTheDocument(); // the ExternalControlCard itself
    expect(await screen.findByText('No synced campaigns yet')).toBeInTheDocument();
  });

  it('hides the setting card when it is Full and shows the shared budget and the 4-ad warning', async () => {
    vi.spyOn(adStudioService, 'existingTargets').mockResolvedValue(targets());
    const read = vi.spyOn(adStudioService, 'existingTarget').mockResolvedValue(adSet());
    openAddAds();
    const live = await screen.findByTestId('live-ad-set', {}, { timeout: 15000 });
    expect(read).toHaveBeenCalledWith('777');
    expect(within(live).getByTestId('shared-budget')).toHaveTextContent('These ads share ₹1,000/day');
    expect(within(live).getByText('3 + 1 = 4')).toBeInTheDocument();
    expect(within(live).queryByText(/More than 4 ads would share this budget/)).not.toBeInTheDocument();
    expect(screen.queryByTestId('external-control-needed')).not.toBeInTheDocument();
    screen.getByRole('button', { name: /Add an ad/ }).click();
    expect(await within(live).findByText('More than 4 ads would share this budget')).toBeInTheDocument();
  });

  it('shows the Pause only explanation', () => {
    inEnglish(<ExternalControlHelp control="pause_only" />);
    expect(screen.getByText('It is Pause only now.', { exact: false })).toBeInTheDocument();
  });

  it('summarises the existing ad set on the draft: read-only budget, counts, warning and the setting', () => {
    inEnglish(<ExistingTargetCard draft={{ existingTarget: target() } as unknown as Draft} />);
    const card = screen.getByTestId('existing-target-card');
    expect(within(card).getByTestId('shared-budget')).toHaveTextContent('These ads share ₹1,000/day');
    expect(within(card).getByText('3 + 2 = 5')).toBeInTheDocument();
    expect(within(card).getByText('More than 4 ads would share this budget')).toBeInTheDocument();
    expect(within(card).getByText('Only the workspace Owner can change it.', { exact: false })).toBeInTheDocument();
  });

  it('shows no setting help on the draft once the setting is Full', () => {
    inEnglish(<ExistingTargetCard draft={{ existingTarget: target({ externalAdsControl: 'full', createAllowed: true, overRecommended: false }) } as unknown as Draft} />);
    expect(screen.queryByText(/Only the workspace Owner can change it/)).not.toBeInTheDocument();
    expect(screen.queryByText(/More than 4 ads/)).not.toBeInTheDocument();
  });
});
