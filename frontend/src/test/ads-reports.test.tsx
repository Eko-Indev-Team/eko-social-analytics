/**
 * Ads reports + Ad Studio in demo mode: Experiments rendering, Performance awards, and the Ad Studio
 * guardrail → dry-run flow (the build only prepares the Meta requests; live publish stays unavailable).
 */
import { configure, fireEvent, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { clearQueryCache } from '@/hooks/useQuery';
import AdsExperimentsPage from '@/pages/ads/AdsExperimentsPage';
import AdsPerformancePage from '@/pages/ads/AdsPerformancePage';
import NewCampaignPage from '@/pages/campaigns/NewCampaignPage';
import { checkCopy } from '@/services/adStudio';
import { campaignService } from '@/services/campaigns';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path: path.split('?')[0], element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => clearQueryCache());

describe('Ads experiments page', () => {
  it('shows each experiment with question, results table, learning, verdict, confidence and don\'t-repeat', async () => {
    renderAt('/ads/experiments', <AdsExperimentsPage />);
    const card = await screen.findByTestId('experiment-geo');
    expect(within(card).getByText('1. Narrow vs. broad pincode lists')).toBeInTheDocument();
    expect(within(card).getByText(/Does targeting fewer pincodes/)).toBeInTheDocument();
    expect(within(card).getByText('Mixed result')).toBeInTheDocument();
    expect(within(card).getByText('High confidence')).toBeInTheDocument();
    // Cells are formatted by column kind: money (₹), percent, count.
    expect(within(card).getByText('₹4,200')).toBeInTheDocument();
    expect(within(card).getByText('32.9%')).toBeInTheDocument();
    expect(within(card).getByText("Don't repeat:")).toBeInTheDocument();
    expect(screen.getByText('Mistakes to avoid')).toBeInTheDocument();
    expect(screen.getByText('What competitors and the market do')).toBeInTheDocument();
    expect(screen.getAllByText(/as of Oct 19, 2026/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('Sample data').length).toBeGreaterThan(0);
  });
});

describe('Ads performance page', () => {
  it('shows the best ad, the award cards and the lead status counts', async () => {
    renderAt('/ads/performance', <AdsPerformancePage />);
    expect(await screen.findByText('Best ad so far')).toBeInTheDocument();
    expect(screen.getByText('Cheapest result')).toBeInTheDocument();
    expect(screen.getByText('Lead Form leads by status')).toBeInTheDocument();
    expect(screen.getAllByText('Pitch ESAF').length).toBeGreaterThan(0);
    expect(screen.getByText('Every ad, ranked')).toBeInTheDocument();
  });
});

describe('Ad Studio', () => {
  it('rejects banned wording and unapproved CTAs like the server does', () => {
    const base = { headlineLine1: 'a', headlineLine2: '', subheading: 'b', primaryText: 'c', description: 'd', bullets: [], ctaText: 'आज ही आवेदन करें' };
    expect(checkCopy(base, 'general_opportunity')).toEqual([]);
    expect(checkCopy({ ...base, bullets: ['please check eligibility'] })[0]).toMatch(/Check Eligibility/);
    expect(checkCopy({ ...base, ctaText: 'Click here' })[0]).toMatch(/approved phrases/);
  });

  const next = () => fireEvent.click(screen.getByRole('button', { name: 'Next' }));

  /** New campaign → platform, basics, account and brief, ending on "The words". */
  async function walkToWords(platform: RegExp, name: string) {
    renderAt('/campaigns/new', <NewCampaignPage />);
    fireEvent.click(await screen.findByRole('radio', { name: platform }));
    next();
    fireEvent.change(await screen.findByLabelText(/^Name/), { target: { value: name } });
    next();
    await screen.findByRole('heading', { name: 'Account' });
    next();
    next();
    await screen.findByRole('button', { name: 'Use this caption' });
  }

  it('blocks banned wording, then saves a dry-run draft linked to a new campaign and shows what would be sent', async () => {
    await walkToWords(/^Instagram/, 'IG wizard test');
    fireEvent.click(screen.getByRole('button', { name: 'Use this caption' }));
    const line2 = await screen.findByLabelText('Headline line 2');
    expect(screen.getByText('Approved caption', { selector: 'span' })).toBeInTheDocument();

    fireEvent.change(line2, { target: { value: 'Check Eligibility' } });
    const alert = await screen.findByText(/wording is not allowed/);
    expect(alert).toBeInTheDocument();
    expect(screen.getByText('Custom')).toBeInTheDocument();
    next();
    expect(await screen.findByText('Fix the wording problems first.')).toBeInTheDocument();

    fireEvent.change(line2, { target: { value: '' } });
    next();
    fireEvent.click(await screen.findByRole('button', { name: 'Demo District A' }));
    next(); // destination (website)
    next(); // picture
    next(); // check and save
    expect(await screen.findByText('IG wizard test')).toBeInTheDocument();
    // Live publishing is not available in demo mode: the publish button is disabled and the reason is shown.
    expect(screen.getByRole('button', { name: 'Save and publish to Meta (paused)' })).toBeDisabled();
    expect(screen.getByText(/Live publishing is not set up/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save as draft' }));

    expect(await screen.findByText('What would be sent to Meta')).toBeInTheDocument();
    expect(screen.getAllByText('Dry run').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/nothing was sent to Meta/).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Publish (paused)' })).toBeDisabled();
    // Dry runs never get example numbers.
    expect(await screen.findByText(/SocialBoard does not show example numbers/)).toBeInTheDocument();

    const created = (await campaignService.list('instagram')).find((c) => c.name === 'IG wizard test');
    expect(created).toMatchObject({ platform: 'instagram', status: 'draft' });
    expect(created?.studioDraftId).toBeTruthy();
  }, 30000);

  it('builds a Facebook lead-form draft with the SBI / ESAF questions and needs a privacy link', async () => {
    await walkToWords(/^Facebook/, 'FB lead form test');
    fireEvent.click(screen.getByRole('button', { name: 'Use this caption' }));
    await screen.findByLabelText('Headline line 2');
    next();
    next(); // targeting → destination
    fireEvent.click(await screen.findByRole('radio', { name: /^Meta lead form/ }));
    expect(screen.getAllByTestId('lead-form-question')).toHaveLength(6);
    expect(screen.getByDisplayValue('Can you invest ₹3–5 lakh?')).toBeInTheDocument();
    // Remove the last question, add one, and try to go on without a privacy link.
    fireEvent.click(screen.getByRole('button', { name: 'Remove question 6' }));
    expect(screen.getByText(/Some qualification questions were removed/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add a question' }));
    fireEvent.change(screen.getByLabelText('Question 6'), { target: { value: 'Do you run a shop?' } });
    next();
    expect(await screen.findByRole('alert')).toHaveTextContent(/privacy policy link/);
    fireEvent.change(screen.getByLabelText(/^Privacy policy link/), { target: { value: 'https://eko.in/privacy' } });
    next(); // picture
    next(); // check and save
    expect(await screen.findByText('Meta lead form (6 questions)')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save as draft' }));
    expect(await screen.findByText('What would be sent to Meta')).toBeInTheDocument();
    expect(screen.getByText(/Do you run a shop\?/)).toBeInTheDocument();
    expect(screen.getByText(/Privacy policy: https:\/\/eko\.in\/privacy/)).toBeInTheDocument();
    const created = (await campaignService.list('facebook')).find((c) => c.name === 'FB lead form test');
    expect(created).toMatchObject({ platform: 'facebook', accountId: null });
  }, 30000);
});
