/**
 * Advertising safety (P0-1/P0-2/X-13) through the real Ad Studio screens, API and a simulated Meta Marketing API. No real
 * campaign exists and no money can be spent: every Marketing API call is answered by the in-process mock.
 */
import { expect, test, type Control, type MockRequest } from '../../support/fixtures';
import { PEOPLE } from '../../support/identities';
import { published, ready, running, spendingLimit, type Draft } from '../../support/ads';
import type { Page } from '@playwright/test';

const statusWrites = async (control: Control, status?: 'ACTIVE' | 'PAUSED') =>
  (await control.writes((r) => {
    const s = (r.body as { status?: string } | null)?.status;
    return /^\d+$/.test(r.path) && s !== undefined && (!status || s === status);
  })).map((r: MockRequest) => ({ path: r.path, status: (r.body as { status: string }).status }));

const campaignOf = (d: Draft) => (d.metaIds as { campaignId: string }).campaignId;

async function openDraft(page: Page, d: Draft) {
  await page.goto(`/campaigns/new?draft=${d.id}`);
  await expect(page.getByRole('heading', { name: 'Campaign draft', level: 1 })).toBeVisible();
}

test('publishing creates every Meta object paused, and NADIA does not show the ad as running', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const d = await ready(await api(page));
  await openDraft(page, d);
  await page.getByRole('button', { name: 'Publish (paused)' }).click();
  const dialog = page.getByRole('dialog', { name: 'Create this ad on Meta?' });
  await expect(dialog.getByText('Everything is created PAUSED: nothing is spent until you start it.', { exact: false })).toBeVisible();
  await dialog.getByRole('button', { name: 'Create paused' }).dblclick();

  await expect(page.getByText('Confirmed by Meta', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start the ad' })).toBeVisible();
  const creates = await control.writes((r) => /^act_4242\/(campaigns|adsets|ads)$/.test(r.path));
  expect(creates.map((r) => r.path), 'one set of objects, even after a double click').toEqual(['act_4242/campaigns', 'act_4242/adsets', 'act_4242/ads']);
  expect(creates.every((r) => (r.body as { status: string }).status === 'PAUSED')).toBe(true);
  expect(await statusWrites(control, 'ACTIVE')).toEqual([]);
});

test('without a workspace spending limit nothing can start spending', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const d = await published(await api(page));
  await openDraft(page, d);
  await expect(page.getByText('Not set: nothing can start spending.')).toBeVisible();
  await page.getByRole('button', { name: 'Start the ad' }).click();
  const dialog = page.getByRole('dialog', { name: 'Start spending money?' });
  await expect(dialog.getByText('Spending is blocked')).toBeVisible();
  await expect(dialog.getByText('Every check must pass. Unknown information blocks spending.')).toBeVisible();
  await expect(dialog.getByRole('button', { name: /^Yes, spend up to/ })).toBeDisabled();
  expect(await statusWrites(control, 'ACTIVE')).toEqual([]);
});

test('starting spends money only after an explicit confirmation, and a double click starts it once', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const client = await api(page);
  const d = await published(client);
  await spendingLimit(client, 1000);
  await openDraft(page, d);

  await page.getByRole('button', { name: 'Start the ad' }).click();
  const dialog = page.getByRole('dialog', { name: 'Start spending money?' });
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  expect(await statusWrites(control, 'ACTIVE'), 'cancelling must not start anything').toEqual([]);

  await page.getByRole('button', { name: 'Start the ad' }).click();
  await dialog.getByRole('button', { name: /^Yes, spend up to/ }).dblclick();
  await expect(page.getByText('Meta confirmed: the ad is running')).toBeVisible();
  const campaign = campaignOf(d);
  expect((await statusWrites(control, 'ACTIVE')).filter((w) => w.path === campaign), 'one start, not two').toHaveLength(1);
});

test('pausing changes only the campaign on Meta and shows paused once Meta confirms', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const d = await running(await api(page));
  const before = (await control.writes()).length;
  await openDraft(page, d);

  await page.getByRole('button', { name: 'Pause on Meta' }).click();
  const dialog = page.getByRole('dialog', { name: 'Pause this ad on Meta?' });
  await dialog.getByRole('button', { name: 'Pause on Meta' }).click();
  await expect(page.getByText('Meta confirmed: the ad is paused')).toBeVisible();
  const after = (await control.writes()).slice(before);
  expect(after.map((r) => ({ path: r.path, body: r.body }))).toEqual([{ path: campaignOf(d), body: { status: 'PAUSED' } }]);
  await expect(page.getByRole('button', { name: 'Resume on Meta' })).toBeVisible();
});

test('an unanswered pause is shown as unconfirmed, blocks every other change, and is never resent', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const d = await running(await api(page));
  await control.scenario([{ method: 'POST', path: `^${campaignOf(d)}$`, mode: 'timeout' }]);
  await openDraft(page, d);

  await page.getByRole('button', { name: 'Pause on Meta' }).click();
  await page.getByRole('dialog', { name: 'Pause this ad on Meta?' }).getByRole('button', { name: 'Pause on Meta' }).click();
  await expect(page.getByText('Meta did not confirm this change').first()).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText('Meta confirmed: the ad is paused')).toHaveCount(0);
  await page.reload();
  await expect(page.getByText('Meta did not confirm this change').first()).toBeVisible();
  // Nothing else can be changed until the outcome is known: in the screen and at the API.
  await expect(page.getByText('Wait until Meta confirms the last change (or check it with Meta).')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start the ad' })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Pause on Meta', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Resume on Meta', exact: true })).toHaveCount(0);
  const again = await (await api(page)).post(`/ads/studio/drafts/${d.id}/delivery`, { status: 'paused' });
  expect(again.status, JSON.stringify(again.json)).toBeGreaterThanOrEqual(400);
  expect(await statusWrites(control, 'PAUSED'), 'the unconfirmed pause must not be resent').toEqual([{ path: campaignOf(d), status: 'PAUSED' }]);
});

test('checking with Meta settles an unconfirmed pause from what Meta reports, without resending it', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const d = await running(await api(page));
  // Meta applies the pause but the answer never arrives.
  await control.scenario([{ method: 'POST', path: `^${campaignOf(d)}$`, mode: 'timeout_after_apply', times: 1 }]);
  await openDraft(page, d);
  await page.getByRole('button', { name: 'Pause on Meta' }).click();
  await page.getByRole('dialog', { name: 'Pause this ad on Meta?' }).getByRole('button', { name: 'Pause on Meta' }).click();
  await expect(page.getByText('Meta did not confirm this change').first()).toBeVisible({ timeout: 20_000 });

  // The product refuses to read back sooner than 60 s after an ambiguous write: the clock control must not hide that rule.
  const [pending] = await control.sql<{ id: string }>(
    "SELECT id FROM ads_operations WHERE state IN ('unknown', 'reconciliation_required')");
  const early = await (await api(page)).post(`/ads/studio/operations/${pending.id}/reconcile`);
  expect(early.json).toMatchObject({ decided: false, message: 'too_early' });
  const order = async () => (await control.sql<{ id: string }>(
    'SELECT id FROM ads_operations ORDER BY attempt_started_at DESC NULLS LAST, created_at DESC, id DESC')).map((r) => r.id);
  const before = await order();
  // Move the clock instead of waiting 60 s. Every operation of the draft moves together, so their order is unchanged.
  expect((await control.ageAdsOperations(90)).moved).toBe(1);
  expect(await order()).toEqual(before);
  await page.getByRole('button', { name: 'Check with Meta', exact: true }).click();
  await expect(page.getByText('Meta did not confirm this change')).toHaveCount(0);
  await expect(page.getByRole('term').filter({ hasText: 'In NADIA' }).locator('+ dd')).toHaveText('Paused');
  await expect(page.getByRole('term').filter({ hasText: 'On Meta (set)' }).locator('+ dd')).toHaveText('PAUSED');
  await expect(page.getByRole('button', { name: 'Resume on Meta' })).toBeEnabled();
  // The settled operation is still the newest one shown (the clock move kept the operations' order).
  await expect(page.getByText(/^Pause · /)).toBeVisible();
  expect(await statusWrites(control, 'PAUSED'), 'settled by reading, never by resending').toHaveLength(1);
});

test('a person can record what Ads Manager shows; it is shown as theirs, never as Meta\'s confirmation', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const d = await running(await api(page));
  await control.scenario([{ method: 'POST', path: `^${campaignOf(d)}$`, mode: 'timeout' }]);
  await openDraft(page, d);
  await page.getByRole('button', { name: 'Pause on Meta' }).click();
  await page.getByRole('dialog', { name: 'Pause this ad on Meta?' }).getByRole('button', { name: 'Pause on Meta' }).click();
  await expect(page.getByText('Meta did not confirm this change').first()).toBeVisible({ timeout: 20_000 });
  const writesBefore = (await control.writes()).length;

  await page.getByRole('button', { name: 'Record what Ads Manager shows' }).click();
  const dialog = page.getByRole('dialog', { name: 'Record what Meta Ads Manager shows' });
  await dialog.getByRole('combobox', { name: 'What did you find?' }).selectOption({ label: 'The change was applied' });
  const record = dialog.getByRole('button', { name: 'Record outcome' });
  await dialog.getByRole('textbox', { name: /What you checked/ }).fill('Campaign shows Paused in Ads Manager (synthetic E2E check).');
  await expect(record, 'the explicit confirmation is required').toBeDisabled();
  await dialog.getByText('I checked this in Meta Ads Manager myself').click();
  await record.click();

  await expect(page.getByText('Resolved by a person, not confirmed by Meta').first()).toBeVisible();
  await expect(page.getByText('Meta did not confirm this change')).toHaveCount(0);
  expect((await control.writes()).length, 'recording an outcome sends nothing to Meta').toBe(writesBefore);
  const rows = await control.sql<{ state: string; kind: string; outcome: string; by: string }>(
    "select state, resolution->>'kind' as kind, resolution->>'outcome' as outcome, resolution->>'by' as by from ads_operations where operation = 'pause'");
  expect(rows).toEqual([{ state: 'manually_resolved', kind: 'human', outcome: 'applied', by: 'Olivia Owner' }]);
});

for (const who of ['alphaEditor', 'alphaViewer'] as const) {
  test(`${PEOPLE[who].access}: cannot start or pause ads, in the screen or at the API`, async ({ page, signIn, api, control }) => {
    // An Owner prepares a running ad, then signs out; the restricted member signs in on the same (confined) browser.
    await signIn(page, PEOPLE.alphaOwner);
    const d = await running(await api(page));
    await page.context().clearCookies();

    await signIn(page, PEOPLE[who]);
    await openDraft(page, d);
    await expect(page.getByText('Only an Admin or Owner can start or pause ads.').first()).toBeVisible();
    const client = await api(page);
    const before = (await control.writes()).length;
    expect((await client.post(`/ads/studio/drafts/${d.id}/delivery`, { status: 'paused' })).status).toBe(403);
    expect((await client.post(`/ads/studio/drafts/${d.id}/activate`, { confirmDailyBudget: 400 })).status).toBe(403);
    expect((await control.writes()).length).toBe(before);
  });
}
