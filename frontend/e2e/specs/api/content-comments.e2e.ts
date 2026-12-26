/**
 * Unit 10 — real-data Content library and Comments (P1-2 slices A + B), against the real API and database with
 * synthetic synced rows (what the Instagram and Facebook syncs would store; Meta is never called): honest empty states
 * before any data; synced items with "Unavailable" / "Not applicable" instead of 0; server-side filters, sorting and
 * paging; the post details and their insight history; one comment list for both platforms; workspace isolation, roles
 * and the unchanged demo workspace.
 */
import { expect, test } from '../../support/fixtures';
import { PEOPLE } from '../../support/identities';

const BETA_ONLY = ['Beta-only synthetic post', 'Beta-only synthetic comment', 'beta_synthetic'];

test('before anything is synced, Content and Comments say so instead of showing numbers', async ({ page, signIn }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/content');
  await expect(page.getByTestId('synced-empty')).toHaveAttribute('data-kind', 'no_connection');
  await expect(page.getByTestId('synced-empty').getByText('No connected accounts')).toBeVisible();
  await expect(page.getByText(/October 2024|Sample data/)).toHaveCount(0);
  await page.goto('/comments');
  await expect(page.getByTestId('synced-empty')).toHaveAttribute('data-kind', 'no_connection');
});

test('the Content library lists synced posts of both platforms with honest metrics, server-side paging and filters', async ({ page, signIn, api, control }) => {
  expect(await control.seedUnit10()).toEqual({ alphaContent: 30, alphaComments: 4, betaContent: 1 });
  await signIn(page, PEOPLE.alphaOwner);
  const first = page.waitForRequest((r) => new URL(r.url()).pathname.endsWith('/content/synced'));
  await page.goto('/content');
  await first;
  await expect(page.getByText('Showing 1–24 of 30')).toBeVisible();
  await expect(page.getByRole('tab', { name: /^All\s*\(30\)/ })).toBeVisible();
  await expect(page.getByRole('tab', { name: /^Instagram\s*\(27\)/ })).toBeVisible();
  await expect(page.getByRole('tab', { name: /^Facebook\s*\(3\)/ })).toBeVisible();
  await expect(page.getByTestId('synced-last-sync')).toContainText('Last successful sync');
  await expect(page.getByRole('columnheader', { name: 'Views / impressions (Facebook)' })).toBeVisible();
  await expect(page.getByTestId('synced-facebook-metric-note')).toContainText('post media views');

  const reel = page.getByRole('row', { name: 'Alpha synthetic reel' });
  await expect(reel).toContainText('4,200'); // newest snapshot's views, not the older 3,000
  await expect(reel.locator('[data-metric-status="unavailable"]')).toHaveCount(2); // comments (not returned), reach (not in newest snapshot)
  await expect(reel.locator('[data-metric-status="not_applicable"]')).toHaveCount(1); // Facebook impressions
  await expect(reel.locator('[data-metric-status="reported"]').filter({ hasText: /^0$/ })).toHaveCount(1); // a reported 0 shares stays 0

  await page.getByRole('navigation', { name: 'Pages' }).getByRole('button', { name: 'Next' }).click();
  await expect(page.getByText('Showing 25–30 of 30')).toBeVisible();

  await page.getByRole('tab', { name: /^Facebook/ }).click();
  await expect(page.getByText('Showing 1–3 of 3')).toBeVisible();
  await page.getByRole('button', { name: /Reach/ }).click();
  await expect(page.getByTestId('synced-content-caption')).toHaveText(['Alpha page camp notice', 'Alpha page update', 'Alpha page old post']); // unavailable reach last
  await page.getByRole('tab', { name: /^All/ }).click();
  await page.getByRole('searchbox', { name: 'Search captions' }).fill('reel');
  await expect(page.getByText('Showing 1–1 of 1')).toBeVisible();

  const alpha = await api(page);
  const paged = await alpha.get('/content/synced?pageSize=10&page=3');
  expect([paged.status, paged.json.total, paged.json.items.length, paged.json.counts]).toEqual([200, 30, 10, { all: 30, instagram: 27, facebook: 3 }]);
  const reels = await alpha.get('/content/synced?format=reel');
  expect(reels.json.items.map((i: { id: string }) => i.id)).toEqual(['igm_e2e_reel']);
  expect(reels.json.items[0].metrics.reach).toEqual({ value: null, status: 'unavailable', capturedAt: null });
  expect((await alpha.get('/content/synced?sort=engagementRate')).status).toBe(422);
});

test('post details show the synced metrics, the Instagram insight history and lead to the post’s comments', async ({ page, signIn, control }) => {
  await control.seedUnit10();
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/content');
  await page.getByRole('row', { name: 'Alpha synthetic reel' }).click();
  await expect(page).toHaveURL(/\/content\/igm_e2e_reel$/);
  await expect(page.getByTestId('synced-metric-views')).toContainText('4,200');
  await expect(page.getByTestId('synced-metric-reach')).toContainText('Unavailable');
  await expect(page.getByTestId('synced-metric-impressions')).toContainText('Not applicable');
  await expect(page.getByRole('link', { name: /Open on Instagram/ })).toHaveAttribute('href', 'https://www.instagram.com/p/e2e40/');
  await expect(page.getByRole('cell', { name: '3,000' })).toBeVisible(); // the older snapshot in the history
  await expect(page.getByText('3 synced comments stored for this post')).toBeVisible();
  await page.getByRole('link', { name: /View comments/ }).click();
  await expect(page).toHaveURL(/\/comments\?postId=igm_e2e_reel/);
  await expect(page.getByTestId('synced-comments-post-filter')).toBeVisible();
  await expect(page.getByTestId('synced-comment')).toHaveCount(3);
  await page.goto('/content/igm_e2e_beta');
  await expect(page.getByText('Post not found')).toBeVisible();
});

test('Comments lists synced Instagram and Facebook comments in one list, filtered and paged by the server', async ({ page, signIn, api, control }) => {
  await control.seedUnit10();
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/comments');
  const items = page.getByTestId('synced-comment');
  await expect(items).toHaveCount(4);
  await expect(items.first()).toContainText('Spam synthetic link'); // newest first
  await expect(items.filter({ hasText: 'Where is the camp?' })).toHaveAttribute('data-platform', 'facebook');
  await expect(items.filter({ hasText: 'Please DM us' })).toContainText('Likes: unavailable');
  await expect(items.filter({ hasText: 'Please DM us' })).toContainText('Your account');
  await page.getByRole('combobox', { name: 'Visibility' }).selectOption('hidden');
  await expect(items).toHaveCount(1);
  await page.getByRole('combobox', { name: 'Visibility' }).selectOption('any');
  await page.getByRole('tab', { name: /^Facebook\s*\(1\)/ }).click();
  await expect(items).toHaveCount(1);
  await expect(page).toHaveURL(/platform=facebook/);
  await expect(page.getByText(/Sample data|sentiment/i)).toHaveCount(0); // no sample or AI panels in a live workspace

  // The Facebook reply / hide / delete screen is still its own tab.
  await page.getByRole('tab', { name: /Facebook replies/ }).click();
  await expect(page).toHaveURL(/tab=facebook/);

  const alpha = await api(page);
  const pg = await alpha.get('/comments/synced?pageSize=3&page=2');
  expect([pg.status, pg.json.total, pg.json.items.length]).toEqual([200, 4, 1]);
  const replies = await alpha.get('/comments/synced?thread=replies');
  expect(replies.json.items.map((c: { id: string }) => c.id)).toEqual(['igcm_e2e_1']);
  expect((await alpha.get('/comments/summary')).status).toBe(409); // AI over real comments stays out of scope
});

test('another workspace’s synced rows never appear; a Viewer can read (anonymous: backend tests)', async ({ page, signIn, api, control, browser }) => {
  await control.seedUnit10();
  await signIn(page, PEOPLE.alphaViewer);
  await page.goto('/content');
  await expect(page.getByText('Showing 1–24 of 30')).toBeVisible();
  for (const text of BETA_ONLY) await expect(page.getByText(text)).toHaveCount(0);
  await page.goto('/comments');
  await expect(page.getByTestId('synced-comment')).toHaveCount(4);
  for (const text of BETA_ONLY) await expect(page.getByText(text)).toHaveCount(0);

  const viewer = await api(page);
  const content = JSON.stringify((await viewer.get('/content/synced?pageSize=100')).json);
  const comments = JSON.stringify((await viewer.get('/comments/synced?pageSize=100')).json);
  for (const text of [...BETA_ONLY, 'igm_e2e_beta', 'igcm_e2e_beta']) {
    expect(content).not.toContain(text);
    expect(comments).not.toContain(text);
  }
  expect((await viewer.get('/content/synced/igm_e2e_beta')).status).toBe(404);
  expect((await viewer.get('/comments/synced?postId=igm_e2e_beta')).json.total).toBe(0);

  const betaPage = await browser.newPage();
  try {
    await signIn(betaPage, PEOPLE.betaOwner);
    const beta = await api(betaPage);
    const own = await beta.get('/content/synced');
    expect(own.json.items.map((i: { id: string }) => i.id)).toEqual(['igm_e2e_beta']);
    expect((await beta.get('/content/synced/igm_e2e_reel')).status).toBe(404);
  } finally {
    await betaPage.close();
  }

});

test('the demo workspace keeps its sample Content and Comments screens', async ({ page, signIn, api }) => {
  await signIn(page, PEOPLE.demoOwner);
  await page.goto('/content');
  await expect(page.getByRole('heading', { level: 1, name: 'Content' })).toBeVisible();
  await expect(page.getByTestId('live-content-library')).toHaveCount(0);
  await expect(page.getByTestId('synced-empty')).toHaveCount(0);
  await page.goto('/comments');
  await expect(page.getByTestId('live-comments')).toHaveCount(0);
  const demo = await api(page);
  expect((await demo.get('/content')).json.length).toBeGreaterThan(0);
  expect((await demo.get('/content/synced')).json.total).toBe(0); // a demo workspace never syncs
});
