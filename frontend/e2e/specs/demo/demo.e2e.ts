/**
 * The browser-only demonstration build (VITE_DATA_SOURCE=demo): no backend, no accounts, sample data that is labelled as
 * such. The confined browser context fails the test if the build tries to reach any non-loopback host.
 */
import { expect, test } from '../../support/fixtures';

test('the demo build says it has no accounts and opens the sample workspace without a server', async ({ page }) => {
  const apiCalls: string[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/v1/')) apiCalls.push(r.url()); });
  await page.goto('/login');
  await expect(page.getByText('Demo mode has no accounts')).toBeVisible();
  await page.getByRole('link', { name: 'Continue to the demo' }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  expect(apiCalls, 'the demo build must not call an API').toEqual([]);
});

test('sample screens in the demo build are labelled as sample data', async ({ page }) => {
  await page.goto('/activity');
  await expect(page.getByRole('heading', { name: 'Activity', level: 1 })).toBeVisible();
  await expect(page.getByTitle('Sample data, not from Instagram').first()).toBeVisible();
  await page.goto('/leads');
  await expect(page.getByTitle('Sample data, not from Instagram').first()).toBeVisible();
});

test('Ad Studio in the demo build sends nothing to Meta', async ({ page }) => {
  await page.goto('/campaigns/new');
  await expect(page.getByRole('heading', { name: 'New campaign', level: 1 })).toBeVisible();
  await expect(page.getByText('Saving is a dry run until you publish.', { exact: false })).toBeVisible();
});
