/**
 * Privacy administration and Meta data deletion against the real API (P0-5, P0-6; docs/PRIVACY.md). Retention purges are
 * switched off in this run, as they are by default; a deletion request is signed by the test with the run's synthetic
 * Facebook app secret (the same value backend/e2e/mock_meta.py gives the isolated API), so no control endpoint is added and
 * nothing reaches Meta.
 */
import { createHmac } from 'node:crypto';
import { API_ORIGIN, expect, test, type Control } from '../../support/fixtures';
import { PEOPLE } from '../../support/identities';
import type { APIRequestContext, Page } from '@playwright/test';

const SYNTHETIC_FACEBOOK_APP_SECRET = 'e2e-synthetic-facebook-app-secret'; // backend/e2e/mock_meta.py APP_SECRET
const LOGIN_USER_ID = '7700001'; // backend/e2e/mock_meta.py LOGIN_USER_ID

const b64url = (data: Buffer | string) => Buffer.from(data).toString('base64url');
function signedRequest(payload: Record<string, unknown>, secret = SYNTHETIC_FACEBOOK_APP_SECRET) {
  const body = b64url(JSON.stringify({ algorithm: 'HMAC-SHA256', ...payload }));
  return `${b64url(createHmac('sha256', secret).update(body).digest())}.${body}`;
}

async function deletionRequest(request: APIRequestContext, signed: string) {
  const res = await request.post(`${API_ORIGIN}/api/v1/integrations/facebook/data-deletion`, { form: { signed_request: signed } });
  return { status: res.status(), json: await res.json().catch(() => null) };
}

async function connectFacebook(page: Page) {
  await page.route('https://www.facebook.com/**', async (route) => {
    const url = new URL(route.request().url());
    const redirect = url.searchParams.get('redirect_uri') ?? '';
    expect(redirect.startsWith(`${API_ORIGIN}/`)).toBe(true);
    await route.fulfill({ status: 302, headers: { location: `${redirect}?code=e2e-synthetic-code&state=${encodeURIComponent(url.searchParams.get('state') ?? '')}` } });
  });
  await page.goto('/accounts');
  await page.getByRole('button', { name: 'Connect Facebook Page' }).click();
  await expect(page.getByText('Facebook Page connected', { exact: true }).first()).toBeVisible(); // E2E-1: not the URL, which the page clears
}

const receipts = (control: Control) => control.sql<{ n: number }>('select count(*)::int as n from instagram_data_deletion_requests');

test('an owner sees retention switched off and every class kept until a policy is approved', async ({ page, signIn, api }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/settings?tab=privacy');
  await expect(page.getByText(/Retention purges are switched off/)).toBeVisible();
  // Four configurable classes, none with a policy yet (Batch 8 added customer messages).
  await expect(page.getByText('Not configured (kept)')).toHaveCount(4);
  await expect(page.getByText('No deletion requests have reached this workspace.')).toBeVisible();
  const overview = (await (await api(page)).get('/privacy')).json;
  expect(overview.purgeEnabled).toBe(false);
  expect(overview.holdReleaseEnabled).toBe(false);
  expect(overview.classes.filter((c: { policy: unknown }) => c.policy !== null)).toEqual([]);
});

test('editors and viewers have no privacy tab and are refused at the API; an admin may read but not change', async ({ page, signIn, api }) => {
  for (const person of [PEOPLE.alphaEditor, PEOPLE.alphaViewer]) {
    await signIn(page, person);
    await page.goto('/settings');
    await expect(page.getByRole('tab', { name: 'Security' })).toBeVisible();
    await expect(page.getByRole('tab', { name: 'Privacy' })).toHaveCount(0);
    expect((await (await api(page)).get('/privacy')).status).toBe(403);
    await page.context().clearCookies();
  }
  await signIn(page, PEOPLE.alphaAdmin);
  const admin = await api(page);
  expect((await admin.get('/privacy')).status).toBe(200);
  expect((await admin.put('/privacy/policies/lead_pii', { action: 'retain' })).status).toBe(403);
  expect((await admin.post('/privacy/holds', { reason: 'litigation' })).status).toBe(403);
});

test('an owner sets an approved policy, previews it, and a purge is refused while purges are switched off', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/settings?tab=privacy');
  await page.locator('tr[data-class="lead_pii"]').getByRole('button', { name: 'Change' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Policy', { exact: true }).selectOption('anonymise');
  await dialog.getByLabel(/Remove after/).fill('90');
  await dialog.getByLabel(/Approval reference/).fill('E2E-SYNTHETIC-APPROVAL');
  await dialog.getByLabel(/to confirm a stricter policy/).fill('lead_pii');
  await dialog.getByRole('button', { name: 'Save policy' }).click();
  await expect(dialog).toBeHidden();
  await expect(page.locator('tr[data-class="lead_pii"]')).toContainText('90 days');
  const rows = await control.sql<{ action: string; retain_days: number; approval_reference: string }>(
    "select action, retain_days, approval_reference from data_retention_policies where workspace_id = 'ws-e2e-alpha'");
  expect(rows).toEqual([{ action: 'anonymise', retain_days: 90, approval_reference: 'E2E-SYNTHETIC-APPROVAL' }]);

  const leadsBefore = await control.sql("select count(*)::int as n, count(name)::int as named from ads_leads");
  await page.getByRole('button', { name: 'Preview' }).click();
  await expect(page.getByLabel('Preview results').locator('[data-preview="lead_pii"]')).toBeVisible();
  await expect(page.getByLabel('Preview results').getByText(/Protected records kept: unresolved ad changes \d+ · open or unknown permission removals \d+/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Run this purge' })).toHaveCount(0);

  const owner = await api(page);
  const preview = (await owner.get('/privacy/retention/preview')).json;
  const lead = preview.classes.find((c: { data_class: string }) => c.data_class === 'lead_pii');
  const run = await owner.post('/privacy/retention/run', { dataClass: 'lead_pii', digest: lead.digest ?? '0'.repeat(64), cutoff: lead.cutoff, confirm: 'lead_pii' });
  expect(run.status, JSON.stringify(run.json)).toBe(403);
  expect(run.json.error.details.reason).toBe('purge_disabled');
  expect(await control.sql("select count(*)::int as n, count(name)::int as named from ads_leads")).toEqual(leadsBefore);
});

test('an owner places a legal hold; releasing it is switched off', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/settings?tab=privacy');
  await page.getByLabel('Hold scope').selectOption('audience_content');
  await page.getByLabel('Hold reason').selectOption('regulatory');
  await page.getByRole('button', { name: 'Place hold' }).click();
  const list = page.getByRole('list', { name: 'Legal holds' });
  await expect(list.locator('[data-hold="active"]')).toContainText('Regulatory');
  await expect(page.getByText(/Releasing holds is switched off/)).toBeVisible();
  const [hold] = await control.sql<{ id: string }>("select id from legal_holds where workspace_id = 'ws-e2e-alpha' and released_at is null");
  const release = await (await api(page)).post(`/privacy/holds/${hold.id}/release`, { confirm: 'RELEASE HOLD', note: 'synthetic' });
  expect(release.status).toBe(403);
  expect((await control.sql("select count(*)::int as n from legal_holds where released_at is null"))[0].n).toBe(1);
});

test('a signed Meta deletion request removes the credential in the matching workspace only and gives a public receipt', async ({ page, signIn, control, playwright }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await connectFacebook(page);
  expect((await control.sql<{ n: number }>("select count(*)::int as n from facebook_pages where provider_user_id = :u and token_ciphertext is not null", { u: LOGIN_USER_ID }))[0].n).toBeGreaterThan(0);

  const anonymous = await playwright.request.newContext(); // Meta calls without a session or CSRF token
  try {
    const forged = await deletionRequest(anonymous, signedRequest({ user_id: LOGIN_USER_ID, issued_at: Math.floor(Date.now() / 1000) }, 'not-the-app-secret'));
    expect(forged.status).toBeGreaterThanOrEqual(400);
    expect((await receipts(control))[0].n).toBe(0);

    const accepted = await deletionRequest(anonymous, signedRequest({ user_id: LOGIN_USER_ID, issued_at: Math.floor(Date.now() / 1000) }));
    expect(accepted.status, JSON.stringify(accepted.json)).toBe(200);
    const code: string = accepted.json.confirmationCode ?? accepted.json.confirmation_code;
    expect(code).toMatch(/^[a-f0-9]{8,64}$/);

    const status = await anonymous.get(`${API_ORIGIN}/api/v1/integrations/facebook/data-deletion/${code}`);
    const view = await status.json();
    expect(['completed', 'partially_completed']).toContain(view.status);
    expect(JSON.stringify(view)).not.toContain(LOGIN_USER_ID);
    expect(JSON.stringify(view)).not.toContain('ws-e2e-alpha');
    expect(view.scope).toMatch(/backups/);
  } finally {
    await anonymous.dispose();
  }

  expect((await control.sql<{ n: number }>("select count(*)::int as n from facebook_pages where token_ciphertext is not null"))[0].n).toBe(0);
  const [receipt] = await control.sql<{ workspaces: string[] }>(
    "select array(select jsonb_object_keys(workspace_outcomes)) as workspaces from instagram_data_deletion_requests");
  expect(receipt.workspaces).toEqual(['ws-e2e-alpha']);

  await page.goto('/settings?tab=privacy');
  await expect(page.locator('[data-receipt-state]')).toHaveCount(1);
  await expect(page.locator('[data-receipt-state]')).toContainText('facebook');

  await page.context().clearCookies();
  await signIn(page, PEOPLE.betaOwner);
  await page.goto('/settings?tab=privacy');
  await expect(page.getByText('No deletion requests have reached this workspace.')).toBeVisible();
  await expect(page.locator('[data-receipt-state]')).toHaveCount(0);
});

test('a deletion request for an identity no workspace has stays pending and changes nothing', async ({ control, playwright }) => {
  const anonymous = await playwright.request.newContext();
  try {
    const res = await deletionRequest(anonymous, signedRequest({ user_id: '7799999', issued_at: Math.floor(Date.now() / 1000) }));
    expect(res.status).toBe(200);
    const code: string = res.json.confirmationCode ?? res.json.confirmation_code;
    const view = await (await anonymous.get(`${API_ORIGIN}/api/v1/integrations/facebook/data-deletion/${code}`)).json();
    expect(view.status).toBe('pending');
    expect(view.classes).toBeNull();
  } finally {
    await anonymous.dispose();
  }
  const [row] = await control.sql<{ state: string; ws: number }>(
    "select state, (select count(*) from jsonb_object_keys(coalesce(workspace_outcomes, '{}'::jsonb)))::int as ws from instagram_data_deletion_requests");
  expect(row).toEqual({ state: 'pending', ws: 0 });
});
