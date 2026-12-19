/**
 * Account and credential lifecycle against the real API and a simulated Meta (the backend's outbound HTTP is pinned to the
 * mock provider in-process; Meta's consent page is answered by a browser route that sends the browser straight back to the
 * real callback, as Meta would after the person clicks "Continue").
 */
import { API_ORIGIN, expect, test, type Control } from '../../support/fixtures';
import { PEOPLE } from '../../support/identities';
import type { Page } from '@playwright/test';

/** Meta's OAuth dialog, simulated: approve and redirect to the callback with the state NADIA put in the dialog URL. */
async function approveAtMeta(page: Page) {
  await page.route('https://www.facebook.com/**', async (route) => {
    const url = new URL(route.request().url());
    const state = url.searchParams.get('state') ?? '';
    const redirect = url.searchParams.get('redirect_uri') ?? '';
    expect(redirect.startsWith(`${API_ORIGIN}/`), 'the dialog must send Meta back to this run\'s API').toBe(true);
    await route.fulfill({ status: 302, headers: { location: `${redirect}?code=e2e-synthetic-code&state=${encodeURIComponent(state)}` } });
  });
}

async function connectFacebook(page: Page) {
  await approveAtMeta(page);
  await page.goto('/accounts');
  await page.getByRole('button', { name: 'Connect Facebook Page' }).click();
  // E2E-1: the page reads `facebook=connected&pages=2` once and then removes them (replace), so a fast page can clear
  // them before a URL poll sees them. Assert what reading them produces instead (the success notice), then the cleanup.
  await expect(page.getByText('Facebook Page connected', { exact: true }).first()).toBeVisible();
  await expect(page).toHaveURL(/\/accounts(?:\?(?!.*facebook=).*)?$/);
}

const pagesInDb = (control: Control) =>
  control.sql<{ page_id: string; status: string; has_token: boolean }>(
    "select page_id, status::text as status, token_ciphertext is not null as has_token from facebook_pages order by page_id");

test('an owner connects the Facebook Page through Meta\'s consent and the first sync is queued', async ({ page, signIn, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await connectFacebook(page);
  await expect(page.getByText('Alpha Synthetic Page').first()).toBeVisible();

  const rows = await pagesInDb(control);
  expect(rows.map((r) => r.page_id)).toEqual(['1010', '2020']);
  expect(rows.every((r) => r.has_token)).toBe(true);
  // Stored tokens are encrypted: the synthetic page token never appears in clear text in the database.
  const clear = await control.sql("select count(*)::int as n from facebook_pages where token_ciphertext like '%e2e-synthetic-page-token%'");
  expect(clear[0].n).toBe(0);
  // Only the code exchange and reads reached "Meta"; the first sync went to the (recording) job queue, not to Celery.
  expect(await control.writes((r) => r.path !== '/oauth/access_token' && r.path !== 'oauth/access_token')).toEqual([]);
  expect((await control.network()).dispatched.length).toBeGreaterThan(0);
});

test('a Viewer cannot start a connection, in the screen and at the API', async ({ page, signIn, api }) => {
  await signIn(page, PEOPLE.alphaViewer);
  await page.goto('/accounts');
  await expect(page.getByRole('button', { name: 'Connect Facebook Page' })).toBeDisabled();
  await expect(page.getByText('Ask an owner or admin to connect it.')).toBeVisible();
  const res = await (await api(page)).get('/facebook/connect-url');
  expect(res.status).toBe(403);
});

test('disconnecting in NADIA only is shown as a local disconnect, never as a confirmed removal at Meta', async ({ page, signIn, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await connectFacebook(page);

  await page.getByRole('button', { name: 'Disconnect' }).first().click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('Disconnect in NADIA only')).toBeVisible();
  // Both Pages came from one Facebook login: removing permissions at Meta would cut the other Page off too.
  await expect(dialog.getByText('Another connection uses this login')).toBeVisible();
  await expect(dialog.getByRole('checkbox', { name: 'Also remove all permissions at Meta' })).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Yes, disconnect' }).click();
  await expect(dialog).toBeHidden();

  await expect(page.getByText('Disconnected in NADIA').first()).toBeVisible();
  await expect(page.getByText('Meta confirmed removal')).toHaveCount(0);
  // Nothing was sent to Meta's permissions edge.
  expect(await control.writes((r) => r.path.includes('permissions'))).toEqual([]);
  const rows = await pagesInDb(control);
  expect(rows.find((r) => r.page_id === '1010')?.has_token).toBe(false);
});

/** Disconnect the first listed Page in NADIA only (the other Page still uses the login), leaving one Page on the grant. */
async function leaveOnePageOnTheGrant(page: Page) {
  await page.getByRole('button', { name: 'Disconnect' }).first().click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('Another connection uses this login')).toBeVisible();
  await dialog.getByRole('button', { name: 'Yes, disconnect' }).click();
  await expect(dialog).toBeHidden();
}

async function disconnectAndRevoke(page: Page) {
  await page.getByRole('button', { name: 'Disconnect' }).first().click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('checkbox', { name: 'Also remove all permissions at Meta' }).check();
  await dialog.getByRole('button', { name: 'Yes, disconnect' }).click();
  await expect(dialog).toBeHidden({ timeout: 15_000 });
}

const permissionDeletes = (control: Control) => control.writes((r) => r.method === 'DELETE' && r.path.endsWith('/permissions'));

test('removing access at Meta is shown as confirmed only after Meta confirms it', async ({ page, signIn, control }) => {
  await control.config({ meta_grant_revocation_enabled: true });
  await signIn(page, PEOPLE.alphaOwner);
  await connectFacebook(page);
  await leaveOnePageOnTheGrant(page);
  expect(await permissionDeletes(control)).toEqual([]);

  await disconnectAndRevoke(page);
  await expect(page.getByText('Meta confirmed removal')).toBeVisible();
  const deletes = await permissionDeletes(control);
  expect(deletes).toHaveLength(1);
  expect(deletes[0].authorization, 'revocation uses the app token, never a stored user token in the URL').toBe('bearer');
});

test('an unanswered removal is shown as unconfirmed, is never resent, and can only be recorded by a person as such', async ({ page, signIn, control }) => {
  await control.config({ meta_grant_revocation_enabled: true });
  await signIn(page, PEOPLE.alphaOwner);
  await connectFacebook(page);
  await leaveOnePageOnTheGrant(page);
  await control.scenario([{ method: 'DELETE', path: 'permissions$', mode: 'timeout' }]);

  await disconnectAndRevoke(page);
  await expect(page.getByText('Removal unconfirmed. Reconnect blocked.').first()).toBeVisible();
  await expect(page.getByText('Meta confirmed removal')).toHaveCount(0);

  // A person records what they did at Meta: shown as their record, never as Meta's confirmation.
  await page.getByRole('button', { name: 'Record removal' }).click();
  await page.getByRole('button', { name: 'I removed NADIA at Meta' }).click();
  await expect(page.getByText('Manually recorded').first()).toBeVisible();
  await expect(page.getByText('Meta confirmed removal')).toHaveCount(0);
  expect(await permissionDeletes(control), 'the unanswered removal must not be sent again').toHaveLength(1);
  const rows = await control.sql<{ state: string; kind: string }>(
    "select state, resolution->>'kind' as kind from credential_revocations where resolution is not null");
  expect(rows).toEqual([{ state: 'unknown', kind: 'human' }]);
});

test('only members who manage accounts can see or record removals', async ({ page, signIn, api }) => {
  await signIn(page, PEOPLE.alphaEditor);
  const client = await api(page);
  expect((await client.get('/revocations')).status).toBe(403);
  expect((await client.post('/revocations/rev_e2e_missing/resolve', { confirm: true, statement: 'provider_settings' })).status).toBe(403);
});

test('a credential Meta no longer accepts is flagged for reconnection, not shown as healthy', async ({ page, signIn, control }) => {
  await signIn(page, PEOPLE.alphaOwner);
  await connectFacebook(page);
  await control.scenario([], { tokenValid: false });
  await control.credentialCheck();

  await page.reload();
  await expect(page.getByText('Authorization no longer valid: reconnect required')).toHaveCount(2);
  await expect(page.getByText('Authorization valid', { exact: true })).toHaveCount(0);
  const health = await control.sql<{ status: string; error_code: string }>("select status, error_code from credential_health where kind = 'facebook_page'");
  expect(health).toEqual([{ status: 'invalid', error_code: 'token_invalid' }, { status: 'invalid', error_code: 'token_invalid' }]);
  // The check only reads (debug_token); it never writes to Meta.
  expect(await control.writes((r) => !r.path.startsWith('oauth/'))).toEqual([]);
});
