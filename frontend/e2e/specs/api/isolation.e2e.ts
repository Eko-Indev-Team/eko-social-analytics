/**
 * The harness's own guarantees, proved rather than assumed: the API process cannot reach anything but the simulated
 * provider, the browser cannot leave loopback, provider requests carry no secrets in the mock's log, and the launcher
 * refuses to start against anything that looks like a real environment.
 */
import { spawnSync } from 'node:child_process';
import { API_ORIGIN, expect, test } from '../../support/fixtures';
import { allowListedEnv, BACKEND_DIR, deadPortRefuses, ORIGINS, pythonExecutable } from '../../support/stack.mjs';
import { PEOPLE } from '../../support/identities';

test('the API process cannot reach any outside destination, over HTTP or raw sockets', async ({ control }) => {
  const { outcomes, logged } = await control.probe(
    ['http://203.0.113.10/', 'https://example.invalid/', 'https://api.anthropic.com/', 'https://graph.facebook.com.example.invalid/'],
    [['203.0.113.10', 443], ['198.51.100.7', 5432]],
  );
  expect(Object.values(outcomes).every((o) => o === 'blocked'), JSON.stringify(outcomes)).toBe(true);
  expect(logged.length).toBe(6);
});

test('the browser cannot leave loopback: an outside request is refused and recorded', async ({ page, signIn, browserNet }) => {
  await signIn(page, PEOPLE.alphaOwner);
  const result = await page.evaluate(async () => {
    try {
      await fetch('https://example.invalid/e2e-probe', { mode: 'no-cors' });
      return 'reached';
    } catch {
      return 'blocked';
    }
  });
  expect(result).toBe('blocked');
  expect(browserNet.blocked).toEqual(['GET example.invalid']);
  browserNet.blocked.length = 0; // deliberate: the after-test leak check must still pass for everything else
});

test('the dead proxy port is closed, so the browser-wide proxy cannot reach anything', async () => {
  expect(await deadPortRefuses()).toBe(true);
});

test('a browser context a test creates itself is confined too, for host names and IP addresses', async ({ browser }) => {
  // No route handler here: this proves the browser-wide launch guards (resolver rules + dead loopback proxy), not the fixture.
  const extra = await browser.newContext();
  try {
    const page = await extra.newPage();
    for (const url of ['https://example.invalid/', 'http://203.0.113.10/', 'https://198.51.100.7/']) {
      const outcome = await page.goto(url, { timeout: 10_000 }).then(() => 'reached', (e: Error) => `refused: ${e.message.split('\n')[0]}`);
      expect(outcome, url).toMatch(/^refused: .*net::ERR_/);
    }
  } finally {
    await extra.close();
  }
});

test('service workers cannot be registered in test pages', async ({ page, signIn }) => {
  await signIn(page, PEOPLE.alphaOwner);
  // With serviceWorkers: 'block', registration yields no registration object and nothing is ever registered.
  const result = await page.evaluate(async () => {
    const reg = await navigator.serviceWorker.register('/e2e-sw.js').catch(() => undefined);
    return { registration: reg === undefined ? 'none' : 'created', registrations: (await navigator.serviceWorker.getRegistrations()).length };
  });
  expect(result).toEqual({ registration: 'none', registrations: 0 });
});

test('the test-only control API refuses callers without this run\'s token and is not part of the product API', async ({ control }) => {
  const attempts: Record<string, string>[] = [{}, { 'x-e2e-control-token': 'e2e-synthetic-wrong-token-000000000000000000000000' }];
  for (const headers of attempts) {
    for (const [method, path] of [['GET', '/__control/health'], ['POST', '/__control/reset'], ['POST', '/__control/sql']]) {
      const res = await fetch(`${ORIGINS.control}${path}`, { method, headers, body: method === 'POST' ? '{}' : undefined });
      expect(res.status, `${method} ${path}`).toBe(403);
    }
  }
  expect((await fetch(`${API_ORIGIN}/__control/health`)).status).toBe(404);
  expect((await control.network()).blocked).toEqual([]); // the authorised fixture still works
});

test('provider requests reach only the simulated Meta, and its log holds no tokens or secrets', async ({ page, signIn, control }) => {
  await page.route('https://www.facebook.com/**', async (route) => {
    const url = new URL(route.request().url());
    await route.fulfill({ status: 302, headers: {
      location: `${url.searchParams.get('redirect_uri')}?code=e2e-synthetic-code&state=${encodeURIComponent(url.searchParams.get('state') ?? '')}` } });
  });
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/accounts');
  await page.getByRole('button', { name: 'Connect Facebook Page' }).click();
  await expect(page.getByText('Facebook Page connected', { exact: true }).first()).toBeVisible(); // E2E-1: not the URL, which the page clears

  const { requests } = await control.mockRequests();
  expect(requests.length).toBeGreaterThan(0);
  expect(new Set(requests.map((r) => r.host))).toEqual(new Set(['graph.facebook.com']));
  const logText = JSON.stringify(requests);
  for (const secret of ['e2e-synthetic-facebook-app-secret', 'e2e-synthetic-user-long', 'e2e-synthetic-page-token', 'e2e-synthetic-code']) {
    expect(logText, `the mock log must redact ${secret}`).not.toContain(secret);
  }
  // The API never sends a provider token back to the browser.
  const status = await page.request.get(`${API_ORIGIN}/api/v1/facebook/status`);
  expect(await status.text()).not.toContain('e2e-synthetic-page-token');
});

const base = (extra: Record<string, string>) => allowListedEnv({
  NADIA_E2E: '1', NADIA_E2E_RUN_ID: 'abcdef1234',
  NADIA_E2E_ADMIN_DATABASE_URL: 'postgresql+psycopg://nadia_e2e:e2e-synthetic-pw@127.0.0.1:1/postgres',
  NADIA_E2E_API_PORT: '18491', NADIA_E2E_CONTROL_PORT: '18492',
  NADIA_E2E_WEB_ORIGIN: 'http://127.0.0.1:18493', NADIA_E2E_DEMO_ORIGIN: 'http://127.0.0.1:18494',
  NADIA_E2E_CONTROL_TOKEN: 'e2e-synthetic-' + 'x'.repeat(40), NADIA_E2E_SECRET_KEY: 'e2e-synthetic-' + 'y'.repeat(40), NADIA_E2E_SEED_PASSWORD: 'e2e-synthetic-' + 'z'.repeat(40),
  NADIA_E2E_FERNET_KEY: 'A'.repeat(43) + '=',
  ...extra,
});

const refusals: [string, Record<string, string>, RegExp][] = [
  ['a real DATABASE_URL in the environment', { DATABASE_URL: 'postgresql+psycopg://u:p@db.example.invalid/nadia' }, /DATABASE_URL/],
  ['a Meta credential in the environment', { META_ADS_ACCESS_TOKEN: 'EAAB-not-synthetic' }, /META_ADS_ACCESS_TOKEN/],
  ['a non-loopback database', { NADIA_E2E_ADMIN_DATABASE_URL: 'postgresql+psycopg://nadia_e2e:e2e-synthetic-pw@10.0.0.5:5432/postgres' }, /@127\.0\.0\.1:/],
  ['a password that is not synthetic', { NADIA_E2E_ADMIN_DATABASE_URL: 'postgresql+psycopg://postgres:postgres@127.0.0.1:5544/postgres' }, /synthetic|5544/i],
  ['a missing E2E marker', { NADIA_E2E: '' }, /NADIA_E2E/],
  ['TEST alone, without the E2E settings', { NADIA_E2E: '', TEST: '1', APP_ENV: 'test' }, /NADIA_E2E/],
];

for (const [what, extra, reason] of refusals) {
  test(`the launcher refuses to start with ${what}`, () => {
    const env = base(extra);
    for (const [k, v] of Object.entries(env)) if (v === '') delete env[k];
    const r = spawnSync(pythonExecutable(), ['-m', 'e2e.serve'], { cwd: BACKEND_DIR, env, encoding: 'utf-8', timeout: 60_000, windowsHide: true });
    expect(r.status, r.stderr).toBe(2);
    expect(r.stderr).toMatch(/E2E isolation check failed/);
    expect(r.stderr).toMatch(reason);
  });
}
