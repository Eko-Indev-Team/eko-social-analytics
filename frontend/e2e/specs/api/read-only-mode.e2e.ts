/**
 * Wave 0 B5 — server-enforced read-only integration mode, against the real API, database and the simulated Meta. The isolated
 * stack starts live (its journeys exercise writes against the mock); this journey switches the API process to read_only
 * (the production default) and back. In read-only mode the app says why changes at Meta are unavailable, and the server
 * refuses them even when asked directly, so nothing reaches Meta.
 */
import { expect, test } from '../../support/fixtures';
import { PEOPLE } from '../../support/identities';
import { running } from '../../support/ads';

const BANNER = 'Read-only integration mode';

test('read-only mode explains itself and refuses every change at Meta, from the screen and the API', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const d = await running(await api(page)); // an ad that is live on (the simulated) Meta, created while the server was live
  await page.goto('/dashboard');
  await expect(page.getByTestId('integration-read-only')).toHaveCount(0);

  expect(await control.integrationMode('read_only')).toEqual({ mode: 'read_only' });
  const before = (await control.writes()).length;
  await page.goto(`/campaigns/new?draft=${d.id}`);
  await expect(page.getByRole('heading', { name: 'Campaign draft', level: 1 })).toBeVisible();
  await expect(page.getByText(BANNER)).toBeVisible();
  await expect(page.getByTestId('integration-read-only')).toContainText('does not change anything there');

  // A person who tries anyway is told why, and nothing is sent.
  await page.getByRole('button', { name: 'Pause on Meta' }).click();
  await page.getByRole('dialog', { name: 'Pause this ad on Meta?' }).getByRole('button', { name: 'Pause on Meta' }).click();
  await expect(page.getByText(/read-only integration mode/).first()).toBeVisible();
  await expect(page.getByText('Meta confirmed: the ad is paused')).toHaveCount(0);

  const client = await api(page);
  expect((await client.get('/auth/me')).json).toMatchObject({ integrationMode: 'read_only' });
  for (const [method, path, body] of [
    ['post', `/ads/studio/drafts/${d.id}/delivery`, { status: 'paused' }],
    ['patch', `/ads/studio/drafts/${d.id}/business-campaign`, { dailyBudget: 300 }],
    ['post', '/facebook/business/subscribe', undefined],
    ['delete', '/facebook/business/subscribe', undefined],
  ] as const) {
    const res = method === 'post' ? await client.post(path, body) : method === 'patch' ? await client.patch(path, body) : await client.del(path);
    expect(res.status, `${method} ${path}`).toBe(409);
    expect(res.json.error.code).toBe('integration_read_only');
  }
  // Reads still work.
  expect((await client.get(`/ads/studio/drafts/${d.id}`)).status).toBe(200);
  expect((await control.writes()).slice(before), 'nothing was sent to Meta').toEqual([]);

  // Lifting the mode on the server removes the notice.
  await control.integrationMode('live');
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Campaign draft', level: 1 })).toBeVisible();
  await expect(page.getByText(BANNER)).toHaveCount(0);
});
