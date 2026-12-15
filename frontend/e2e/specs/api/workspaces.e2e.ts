/**
 * Workspace and tenant isolation, demo/live separation, leads, notifications and dashboard honesty, against the real API
 * with two live synthetic workspaces (Alpha, Beta) and the seeded demonstration workspace.
 */
import { API_ORIGIN, expect, test } from '../../support/fixtures';
import { LEADS, PEOPLE } from '../../support/identities';

test('each workspace sees only its own leads, in the screen and at the API', async ({ page, signIn, api }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/leads');
  await expect(page.getByRole('tab', { name: 'All leads 3' })).toBeVisible();
  for (const name of LEADS.alpha) await expect(page.getByText(name).first()).toBeVisible();
  await expect(page.getByText(LEADS.beta[0])).toHaveCount(0);

  const alpha = await api(page);
  const search = await alpha.get(`/leads/unified?q=${encodeURIComponent('BetaOnly')}`);
  expect(search.status).toBe(200);
  expect(search.json.items).toEqual([]);
  // Another workspace's lead id is simply not found here (no existence leak), and nothing changes.
  const patch = await alpha.patch('/ads/leads/920000000000001', { esafResponse: 'yes' });
  expect(patch.status).toBe(404);
  await page.context().clearCookies();

  await signIn(page, PEOPLE.betaOwner);
  await page.goto('/leads');
  await expect(page.getByRole('tab', { name: 'All leads 1' })).toBeVisible();
  await expect(page.getByText(LEADS.beta[0]).first()).toBeVisible();
  for (const name of LEADS.alpha) await expect(page.getByText(name)).toHaveCount(0);
});

test('switching person in the same browser never shows the previous workspace\'s data', async ({ page, signIn }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/leads');
  await expect(page.getByText(LEADS.alpha[0]).first()).toBeVisible();
  await page.getByRole('button', { name: 'Account menu' }).click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();
  await expect(page).toHaveURL(/\/login/);

  await signIn(page, PEOPLE.betaOwner);
  await page.goto('/leads');
  await expect(page.getByText(LEADS.beta[0]).first()).toBeVisible();
  await expect(page.getByText(LEADS.alpha[0])).toHaveCount(0);
  await expect(page.getByText(PEOPLE.alphaOwner.workspaceName)).toHaveCount(0);
});

test('a lead\'s ESAF answer is saved by an Editor and kept after a reload; a Viewer sees names masked', async ({ page, signIn, control }) => {
  await signIn(page, PEOPLE.alphaEditor);
  await page.goto('/leads');
  const answer = () => page.getByRole('group', { name: 'ESAF answer for Ravi Synthetic' });
  await answer().getByRole('button', { name: 'Yes' }).click();
  await expect(page.getByText('ESAF answer saved').first()).toBeVisible();
  await page.reload();
  await expect(answer().getByRole('button', { name: 'Yes' })).toHaveAttribute('aria-pressed', 'true');
  const saved = await control.sql<{ esaf_response: string }>("select esaf_response from ads_leads where meta_lead_id = '910000000000002'");
  expect(saved).toEqual([{ esaf_response: 'yes' }]);
  await page.context().clearCookies();

  await signIn(page, PEOPLE.alphaViewer);
  await page.goto('/leads');
  await expect(page.getByRole('tab', { name: 'All leads 3' })).toBeVisible();
  for (const name of LEADS.alpha) await expect(page.getByText(name)).toHaveCount(0);
});

test('notifications are per workspace and per permission, and marking one read persists', async ({ page, signIn, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/notifications');
  await expect(page.getByRole('button', { name: 'Notifications (2 unread)' })).toBeVisible();
  await expect(page.getByRole('article', { name: 'Unread: Alpha synthetic sync failed' })).toBeVisible();
  await expect(page.getByText('Beta-only synthetic notification')).toHaveCount(0);

  await page.getByRole('button', { name: 'Mark as read: Alpha synthetic lead received' }).click();
  await expect(page.getByRole('button', { name: 'Notifications (1 unread)' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Notifications (1 unread)' })).toBeVisible();
  const read = await control.sql<{ n: number }>(
    "select count(*)::int as n from notifications where recipient_member_id = 'mem-e2e-alpha-owner' and read");
  expect(read[0].n).toBe(1);
  await page.context().clearCookies();

  // A Viewer does not manage accounts: the sync failure (accounts:manage) is not theirs to see.
  await signIn(page, PEOPLE.alphaViewer);
  await page.goto('/notifications');
  await expect(page.getByRole('article', { name: 'Unread: Alpha synthetic lead received' })).toBeVisible();
  await expect(page.getByText('Alpha synthetic sync failed')).toHaveCount(0);
});

const sampleBadge = (page: import('@playwright/test').Page) => page.getByTitle('Sample data, not from Instagram');

test('a live workspace shows missing sources as empty, never as sample or zero numbers', async ({ page, signIn }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/dashboard');
  await expect(page.getByText('These numbers are left empty, not guessed. Connect them to see real numbers.')).toBeVisible();
  // The seed has synced (synthetic) Meta ads but no Instagram account or Facebook Page.
  await expect(page.getByText('Not connected: Instagram, Facebook Page', { exact: true })).toBeVisible();
  await expect(sampleBadge(page)).toHaveCount(0);
  await expect(page.getByText('The rest of this page uses sample data.', { exact: false })).toHaveCount(0);
  await expect(page.getByText('@ekoindia')).toHaveCount(0);

  await page.goto('/activity');
  await expect(page.getByRole('heading', { name: 'Activity', level: 1 })).toBeVisible();
  await expect(sampleBadge(page)).toHaveCount(0);
});

test('the demonstration workspace is labelled as sample data', async ({ page, signIn }) => {
  await signIn(page, PEOPLE.demoOwner);
  await page.goto('/activity');
  await expect(sampleBadge(page).first()).toBeVisible();
  await page.goto('/dashboard');
  await expect(page.getByText('The rest of this page uses sample data.', { exact: false })).toBeVisible();
});

test('a failing API is shown as an error, not as empty or zero numbers', async ({ page, signIn }) => {
  await signIn(page, PEOPLE.alphaOwner);
  // Browser-side fault injection on one endpoint (the rest of the stack stays real).
  await page.route(`${API_ORIGIN}/api/v1/leads/unified**`, (route) => route.fulfill({ status: 500, contentType: 'application/json',
    body: JSON.stringify({ error: { code: 'internal_error', message: 'Synthetic failure', details: null } }) }));
  await page.goto('/leads');
  await expect(page.getByText(/Something went wrong|Could not load/).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: 'No leads yet' })).toHaveCount(0);
});
