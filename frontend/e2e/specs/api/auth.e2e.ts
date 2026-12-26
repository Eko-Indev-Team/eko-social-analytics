/**
 * Authentication journeys (API mode: real FastAPI sessions, HttpOnly cookie, CSRF). Nothing is bypassed: every test
 * signs in through the login form unless it is testing what happens without a session.
 */
import { API_ORIGIN, expect, submitLogin, test } from '../../support/fixtures';
import { PEOPLE, seededPassword } from '../../support/identities';

const owner = PEOPLE.alphaOwner;

test('a valid sign-in opens the workspace with a server session in an HttpOnly cookie', async ({ page, context, signIn }) => {
  await signIn(page, owner);
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByText(owner.workspaceName).first()).toBeVisible();
  const cookies = await context.cookies(API_ORIGIN);
  const session = cookies.find((c) => c.name === 'nadia_session');
  expect(session?.httpOnly).toBe(true);
  expect(session?.sameSite).toBe('Lax');
  // The CSRF token lives in memory only, never in web storage.
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
  expect(stored).not.toMatch(/csrf/i);
});

test('a wrong password is refused with a message and no session', async ({ page, context }) => {
  await page.goto('/login');
  await submitLogin(page, owner.email, 'e2e-synthetic-wrong-password');
  await expect(page.getByText(/incorrect|invalid|wrong/i).first()).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
  expect((await context.cookies(API_ORIGIN)).find((c) => c.name === 'nadia_session')).toBeUndefined();
});

test('a protected page without a session sends the visitor to sign in, and returns there afterwards', async ({ page }) => {
  await page.goto('/leads');
  await expect(page).toHaveURL(/\/login/);
  await submitLogin(page, owner.email, seededPassword());
  await expect(page).toHaveURL(/\/leads/);
});

test('a reload keeps the session, and signing out ends it on the server', async ({ page, context, signIn, control }) => {
  await signIn(page, owner);
  await page.reload();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole('button', { name: 'Account menu' })).toBeVisible();

  await page.getByRole('button', { name: 'Account menu' }).click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();
  await expect(page).toHaveURL(/\/login/);
  const active = await control.sql<{ n: number }>(
    "select count(*)::int as n from auth_sessions s join users u on u.id = s.user_id where u.email = :e and s.revoked_at is null", { e: owner.email });
  expect(active[0].n).toBe(0);
  await page.goto('/leads');
  await expect(page).toHaveURL(/\/login/);
  expect((await context.cookies(API_ORIGIN)).find((c) => c.name === 'nadia_session')).toBeUndefined();
});

for (const action of ['revoke', 'expire'] as const) {
  test(`a session that is ${action === 'revoke' ? 'revoked elsewhere' : 'expired'} sends the person back to sign in`, async ({ page, signIn, control }) => {
    await signIn(page, owner);
    await control.sessions(owner.email, action);
    await page.goto('/leads');
    await expect(page).toHaveURL(/\/login/);
    await expect(page.getByRole('textbox', { name: /^Work email/ })).toBeVisible();
  });
}

test('a state-changing call without the CSRF token is refused, even with a valid session', async ({ page, signIn, api }) => {
  await signIn(page, owner);
  const client = await api(page);
  const res = await page.request.post(`${API_ORIGIN}/api/v1/auth/sessions/revoke-others`, { data: {} });
  expect(res.status()).toBe(403);
  expect((await client.post('/auth/sessions/revoke-others')).status).toBe(200);
});

test('asking for a password reset gives the same answer and sends nothing out of the test', async ({ page, control }) => {
  await page.goto('/login');
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  // The sign-in page has a "Work email" box too: wait for the reset page before typing, or the text lands on the old page.
  await expect(page.getByRole('heading', { name: 'Reset your password' })).toBeVisible();
  const email = page.getByRole('textbox', { name: /^Work email/ });
  await email.fill(owner.email);
  await expect(email).toHaveValue(owner.email);
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(page.getByText('Check your email', { exact: true })).toBeVisible();
  await expect(page.getByText("If an account exists for that email, we've sent a link", { exact: false })).toBeVisible();
  const tokens = await control.sql<{ n: number }>(
    "select count(*)::int as n from password_reset_tokens t join users u on u.id = t.user_id where u.email = :e", { e: owner.email });
  expect(tokens[0].n).toBe(1);
  // E-mail delivery is off in this stack; the network guard (checked after every test) proves nothing left the machine.
});

test('a Viewer cannot invite members or change anyone\'s access', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaViewer);
  const client = await api(page);
  const invite = await client.post('/workspace/members', { email: 'new@alpha.e2e.example', access: 'Editor' });
  expect(invite.status, JSON.stringify(invite.json)).toBe(403);
  const promote = await client.patch('/workspace/members/mem-e2e-alpha-viewer', { access: 'Owner' });
  expect(promote.status, JSON.stringify(promote.json)).toBe(403);
  const rows = await control.sql<{ access: string }>("select access::text as access from team_members where id = 'mem-e2e-alpha-viewer'");
  expect(rows).toEqual([{ access: 'Viewer' }]);
});
