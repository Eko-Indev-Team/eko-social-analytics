/**
 * Website sign-ups in the Facebook vs Instagram cost card (docs/UNIFIED_PLATFORM_PLAN.md, "Website sign-ups per platform"):
 * sign-ups and cost per sign-up per platform, a "not known" note, the old card when the server sends no sign-ups, and the
 * demo data adding up.
 */
import { render, screen, within } from '@testing-library/react';
import { PlatformCostComparison } from '@/features/ads/PlatformCostComparison';
import { demoAdsSummary } from '@/services/ads';
import { demoDashboardSummary } from '@/services/dashboard';

const base = { spend: 225, leads: 1, cpl: 225 };

describe('website sign-ups in the platform split', () => {
  it('shows sign-ups, cost per sign-up and the not-known note', () => {
    render(
      <PlatformCostComparison
        split={{
          facebook: { ...base, websiteSignups: 2, costPerSignup: 112.5 },
          instagram: { spend: 120, leads: 1, cpl: 120, websiteSignups: 0, costPerSignup: null },
          signupsPlatformUnknown: 3,
        }}
      />,
    );
    const fb = screen.getByTestId('cost-facebook');
    expect(within(fb).getByTestId('signups-facebook')).toHaveTextContent('Website signups2');
    expect(within(fb).getByTestId('cps-facebook')).toHaveTextContent('Cost per sign-up₹112.5');
    const ig = screen.getByTestId('cost-instagram');
    expect(within(ig).getByTestId('signups-instagram')).toHaveTextContent('Website signups0');
    expect(within(ig).getByTestId('cps-instagram')).toHaveTextContent('Cost per sign-up—'); // no sign-ups: "—", never ₹0
    expect(screen.getByTestId('signups-unknown')).toHaveTextContent('Website sign-ups not known: 3');
  });

  it('keeps the old card when the server sends no sign-ups, and hides a zero not-known note', () => {
    const { unmount } = render(<PlatformCostComparison split={{ facebook: base, instagram: base }} />);
    expect(screen.queryByTestId('signups-facebook')).toBeNull();
    expect(screen.queryByTestId('signups-unknown')).toBeNull();
    unmount();
    render(<PlatformCostComparison split={{ facebook: { ...base, websiteSignups: 1, costPerSignup: 225 }, instagram: base, signupsPlatformUnknown: 0 }} />);
    expect(screen.getByTestId('signups-facebook')).toBeInTheDocument();
    expect(screen.queryByTestId('signups-unknown')).toBeNull();
  });

  it('demo numbers add up', () => {
    const ads = demoAdsSummary();
    const split = ads.byPlatform!;
    const fb = split.facebook.websiteSignups ?? 0;
    const ig = split.instagram.websiteSignups ?? 0;
    expect(fb + ig + (split.signupsPlatformUnknown ?? 0)).toBe(ads.websiteSignups);
    expect(split.facebook.costPerSignup).toBe(Math.round(((split.facebook.spend ?? 0) / fb) * 100) / 100);
    const dash = demoDashboardSummary('all');
    expect(dash.byPlatform.facebook.websiteSignups).toBe(fb);
    expect(dash.byPlatform.instagram.websiteSignups).toBe(ig);
    expect(dash.kpis.websiteSignups).toBe(ads.websiteSignups);
    expect(dash.signupsPlatformUnknown).toBe(split.signupsPlatformUnknown);
  });
});
