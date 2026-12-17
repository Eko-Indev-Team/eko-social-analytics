/**
 * Unit 11 — dashboard metric accuracy and the real-data dashboard (METRICS-1 Wave 1), against the real API and database
 * with synthetic synced rows (what the Instagram, Facebook Page and Meta Ads syncs would store; Meta is never called):
 * one card per account, no summed reach, views apart from ad impressions, partial and unavailable numbers that say why,
 * ads per currency labelled lifetime, a repeat lead-form submitter counted once, real Growth and Best posts, workspace
 * isolation, and the unchanged demo dashboard.
 */
import { expect, test } from '../../support/fixtures';
import { PEOPLE } from '../../support/identities';

test('before anything is synced, the live dashboard says so and shows no sample numbers', async ({ page, signIn, api }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/dashboard');
  await expect(page.getByTestId('live-dashboard')).toBeVisible();
  // Alpha's base seed has one synced ad and no organic account: no account cards, no invented numbers.
  await expect(page.getByTestId('dash-source-instagram')).toHaveCount(0);
  await expect(page.getByTestId('dash-source-facebook')).toHaveCount(0);
  await expect(page.getByText('No growth data yet')).toBeVisible();
  const alpha = await api(page);
  expect((await alpha.get('/dashboard/summary')).status).toBe(409);
});

test('the live dashboard shows each account apart, with honest statuses, per-currency ads and de-duplicated leads', async ({ page, signIn, api, control }) => {
  expect(await control.seedUnit11()).toEqual({ alphaAds: 4, alphaAdLeads: 3, betaAds: 1 });
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/dashboard');
  await expect(page.getByTestId('dash-period')).toContainText('28 complete days, Asia/Kolkata');

  const ig = page.getByTestId('dash-source-instagram');
  await expect(ig.getByTestId('dash-reach')).toContainText('5,000');
  await expect(ig.getByTestId('dash-views')).toContainText('9,000');
  await expect(ig.getByTestId('dash-engagement')).toContainText('4.00%');

  const fb = page.getByTestId('dash-source-facebook');
  await expect(fb.getByTestId('dash-reach')).toHaveAttribute('data-metric-status', 'unavailable'); // daily unique counts are never added
  await expect(fb.getByTestId('dash-views')).toHaveAttribute('data-metric-status', 'partial'); // 20 of 28 days synced
  await expect(fb.getByTestId('dash-views')).toContainText('1,000');
  await expect(fb.getByText('Views / impressions (Facebook)')).toBeVisible();

  const inr = page.locator('[data-testid="dash-ads"][data-currency="INR"]');
  const usd = page.locator('[data-testid="dash-ads"][data-currency="USD"]');
  await expect(inr.getByText('Lifetime').first()).toBeVisible();
  await expect(inr.getByTestId('dash-spend')).toHaveAttribute('data-metric-status', 'partial'); // the failed read is excluded and named
  await expect(inr.getByTestId('dash-spend')).toContainText('Unit 11 ad 1003');
  await expect(inr.getByTestId('dash-spend')).toContainText('1,400');
  await expect(inr.getByTestId('dash-cpl')).toContainText('333'); // 1,000 lead-ad spend ÷ 3 leads, not 1,400 ÷ 3
  await expect(usd.getByTestId('dash-spend')).toContainText('50');
  await expect(page.getByText(/9,99,999|999,999/)).toHaveCount(0); // Beta's ad never reaches Alpha

  const alpha = await api(page);
  const m = await alpha.get('/dashboard/metrics');
  expect(m.json.leads.adLeadSubmissions.value - m.json.leads.adLeadPeople.value).toBe(1); // one person, two submissions
  await expect(page.getByText(/1 repeat form submissions by the same people are counted once\./)).toBeVisible();

  await expect(page.getByTestId('dash-growth-instagram-reach')).toBeVisible();
  await expect(page.getByTestId('dash-growth-facebook-followers')).toBeVisible();
  await expect(page.getByTestId('dash-best-instagram')).toContainText('Alpha dashboard top post');

  await page.getByRole('tab', { name: '7 days' }).click();
  await expect(page).toHaveURL(/days=7/);
  await expect(ig.getByTestId('dash-reach')).toHaveAttribute('data-metric-status', 'unavailable'); // Instagram stores 28-day totals only
  await expect(ig.getByText('Instagram reports this for 28 days only').first()).toBeVisible();
});

test('the demo workspace keeps its sample dashboard', async ({ page, signIn }) => {
  await signIn(page, PEOPLE.demoOwner);
  await page.goto('/dashboard');
  await expect(page.getByTestId('platform-kpis')).toBeVisible();
  await expect(page.getByTestId('live-dashboard')).toHaveCount(0);
});
