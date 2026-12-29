import type { ReactNode } from 'react';
import { render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { BalanceFigures, money } from '@/features/ads/AdAccountBalanceCard';
import { clearQueryCache } from '@/hooks/useQuery';
import { I18nProvider } from '@/i18n/I18nContext';
import { demoAccountBalance } from '@/data/adStudio';
import type { AdAccountBalance } from '@/types/adStudio';

const inEnglish = (node: ReactNode) => render(<I18nProvider initial="en">{node}</I18nProvider>);

const live = (over: Partial<AdAccountBalance> = {}): AdAccountBalance => ({
  ...demoAccountBalance(),
  sample: false,
  source: 'meta',
  outstandingBalance: 12450.5,
  gstPercent: 18,
  gstAmount: 2241.09,
  outstandingWithGst: 14691.59,
  amountSpent: 86320.5,
  adAccountId: 'act_42',
  asOf: '2026-12-29T06:30:00+00:00',
  ...over,
});

describe('Outstanding balance card', () => {
  beforeEach(() => clearQueryCache());

  it('shows the amount due, GST and the total with the estimate line and the as-of time', () => {
    inEnglish(<BalanceFigures data={live()} />);
    const figures = screen.getByTestId('ad-balance-figures');
    expect(within(figures).getByText('Amount due (Meta)')).toBeInTheDocument();
    expect(within(figures).getByText('₹12,450.50')).toBeInTheDocument();
    expect(within(figures).getByText('GST')).toBeInTheDocument();
    expect(within(figures).getByText('₹2,241.09')).toBeInTheDocument();
    expect(within(figures).getByText('18% of the amount due')).toBeInTheDocument();
    expect(within(figures).getByText('Total with GST')).toBeInTheDocument();
    expect(within(figures).getByText('₹14,691.59')).toBeInTheDocument();
    expect(within(figures).getByText('Spent so far: ₹86,320.50')).toBeInTheDocument();
    const note = screen.getByTestId('ad-balance-note');
    expect(note).toHaveTextContent('Estimate: check your Meta invoice');
    expect(note).toHaveTextContent(/As of 29 Dec 2026/);
  });

  it('shows no GST figures for an account not billed in rupees', () => {
    inEnglish(<BalanceFigures data={live({ currency: 'USD', outstandingBalance: 50, gstPercent: null, gstAmount: null, outstandingWithGst: null })} />);
    const figures = screen.getByTestId('ad-balance-figures');
    expect(within(figures).getByText(/^(US)?\$50\.00$/)).toBeInTheDocument();
    expect(within(figures).getByText('GST is estimated only for ad accounts billed in rupees (INR).')).toBeInTheDocument();
    expect(within(figures).getAllByText('—')).toHaveLength(2);
  });

  it('says why when Meta cannot be read and never shows a zero', () => {
    inEnglish(
      <BalanceFigures
        data={live({ available: false, reason: 'meta_unavailable', outstandingBalance: null, gstPercent: null, gstAmount: null, outstandingWithGst: null, amountSpent: null })}
      />,
    );
    expect(screen.getByText('Outstanding balance unavailable')).toBeInTheDocument();
    expect(screen.getByText('Meta could not be read just now. Try again later; this is not a zero.')).toBeInTheDocument();
    expect(screen.queryByTestId('ad-balance-figures')).not.toBeInTheDocument();
    expect(screen.queryByText(/₹0/)).not.toBeInTheDocument();
  });

  it('formats a missing amount as a dash', () => {
    expect(money(null, 'INR')).toBe('—');
    expect(money(0, 'INR')).toBe('₹0.00');
  });

  it('appears on the Ads dashboard with sample figures marked as sample (demo mode)', async () => {
    const router = createMemoryRouter(withProviders(routes), { initialEntries: ['/ads'] });
    render(<RouterProvider router={router} />);
    const card = await screen.findByTestId('ad-balance-card', {}, { timeout: 15000 });
    expect(within(card).getByText('Outstanding balance')).toBeInTheDocument();
    expect(await within(card).findByText('₹14,691.00')).toBeInTheDocument();
    expect(within(card).getByText('Sample data')).toBeInTheDocument();
  });
});
