/**
 * Playwright fixtures for NADIA.
 *
 * - `control`: the per-run control API of the isolated backend (database reset, mock-provider scripting and request log,
 *   read-only SQL checks, network-guard log). Never available outside an E2E run.
 * - Every API-project test starts from a fresh copy of the seeded template database and a clean mock (auto fixture).
 * - The browser context may reach loopback only. Google font / image CDN requests the app makes are answered locally with
 *   empty stubs (recorded as `stubbedAssets`); any other outbound request is aborted and fails the test.
 * - After each test, the backend's network guard must have refused nothing (no unexpected outbound attempt).
 */
import { test as base, expect, type APIRequestContext, type BrowserContext, type Page } from '@playwright/test';
import { ORIGINS, readState } from './stack.mjs';
import { seededPassword, type Person } from './identities';

const STUB_HOSTS = new Set(['fonts.googleapis.com', 'fonts.gstatic.com', 'lh3.googleusercontent.com']);
const PNG_1X1 = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');

export type MockRequest = { method: string; host: string; path: string; query: Record<string, string>; body: unknown; authorization: 'bearer' | null; scenario?: string };
export type ScenarioRule = { method?: string; path: string; mode: 'timeout' | 'timeout_after_apply' | 'error' | 'drop'; times?: number | null; status?: number; body?: unknown; delay?: number };

export class Control {
  constructor(private readonly token: string) {}

  private async call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
    const res = await fetch(`${ORIGINS.control}/__control${path}`, {
      method,
      headers: { 'x-e2e-control-token': this.token, ...(body === undefined ? {} : { 'content-type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    if (!res.ok) throw new Error(`control ${path} failed (${res.status}): ${text.slice(0, 300)}`);
    return JSON.parse(text) as T;
  }

  reset = () => this.call('POST', '/reset');
  scenario = (rules: ScenarioRule[], extra: { account?: Record<string, unknown>; tokenValid?: boolean } = {}) =>
    this.call('POST', '/mock/scenario', { rules, ...extra });
  mockRequests = async () => (await this.call<{ requests: MockRequest[]; statuses: Record<string, string> }>('GET', '/mock/requests'));
  network = () => this.call<{ blocked: { layer: string; host: string }[]; dispatched: { jobId: string }[] }>('GET', '/network');
  sql = async <T = Record<string, unknown>>(sql: string, params?: Record<string, unknown>) => (await this.call<{ rows: T[] }>('POST', '/sql', { sql, params })).rows;
  config = (update: Record<string, unknown>) => this.call('POST', '/config', update);
  probe = (urls: string[], sockets: [string, number][] = []) =>
    this.call<{ outcomes: Record<string, string>; logged: { layer: string; host: string }[] }>('POST', '/probe', { urls, sockets });
  sessions = (email: string, action: 'revoke' | 'expire') => this.call('POST', '/sessions', { email, action });
  credentialCheck = () => this.call<{ result: string }>('POST', '/jobs/credential-check');
  /** Moves unresolved advertising operations back in time (no sleeping for the product's reconciliation minimum age). */
  ageAdsOperations = (seconds: number) => this.call<{ moved: number }>('POST', '/clock/ads-operations', { seconds });
  /** Unit 9: adds 27 more synthetic Alpha ad leads (30 in all), 5 Instagram leads, and campaign / ad set attribution. */
  seedUnit9 = () => this.call<{ adLeads: number; instagramLeads: number; backfilled: number }>('POST', '/seed/unit9-leads');
  seedUnit10 = () => this.call<{ alphaContent: number; alphaComments: number; betaContent: number }>('POST', '/seed/unit10-synced');
  integrationMode = (mode: 'read_only' | 'live') => this.call<{ mode: string }>('POST', '/integration-mode', { mode });
  seedUnit11 = () => this.call<{ alphaAds: number; alphaAdLeads: number; betaAds: number }>('POST', '/seed/unit11-dashboard');

  /** Write requests the backend sent to the mock Marketing / Graph API (reads excluded). */
  async writes(filter?: (r: MockRequest) => boolean): Promise<MockRequest[]> {
    const { requests } = await this.mockRequests();
    return requests.filter((r) => r.method !== 'GET' && (!filter || filter(r)));
  }
}

type BrowserNet = { blocked: string[]; stubbedAssets: number };

type Fixtures = {
  control: Control;
  browserNet: BrowserNet;
  freshDatabase: void;
  signIn: (page: Page, person: Person) => Promise<void>;
  api: (page: Page) => Promise<Api>;
};

export type Api = {
  get: (path: string) => Promise<{ status: number; json: any }>;
  post: (path: string, body?: unknown, headers?: Record<string, string>) => Promise<{ status: number; json: any }>;
  put: (path: string, body?: unknown) => Promise<{ status: number; json: any }>;
  del: (path: string) => Promise<{ status: number; json: any }>;
  patch: (path: string, body?: unknown) => Promise<{ status: number; json: any }>;
  putBytes: (path: string, data: Buffer, contentType: string) => Promise<{ status: number; json: any }>;
  csrf: string;
};

export function host(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return '';
  }
}

async function confine(context: BrowserContext, net: BrowserNet) {
  await context.route('**/*', async (route) => {
    const url = route.request().url();
    const h = host(url);
    if (h === '127.0.0.1' || h === 'localhost') return route.continue();
    if (STUB_HOSTS.has(h)) {
      net.stubbedAssets += 1;
      const css = url.includes('fonts.googleapis.com');
      return route.fulfill({ status: 200, contentType: css ? 'text/css' : 'image/png', body: css ? '' : PNG_1X1 });
    }
    net.blocked.push(`${route.request().method()} ${h}`);
    return route.abort('blockedbyclient');
  });
}

export const test = base.extend<Fixtures>({
  control: async ({}, use) => {
    await use(new Control(readState().controlToken));
  },

  browserNet: async ({}, use) => {
    await use({ blocked: [], stubbedAssets: 0 });
  },

  context: async ({ context, browserNet }, use) => {
    await confine(context, browserNet);
    await use(context);
  },

  freshDatabase: [
    async ({ control, browserNet }, use, testInfo) => {
      if (testInfo.project.name === 'api') await control.reset();
      await use();
      if (testInfo.project.name === 'api') {
        const { blocked } = await control.network();
        expect(blocked, 'the API process attempted an outbound connection that is not the mock provider').toEqual([]);
      }
      expect(browserNet.blocked, 'the browser attempted to reach a non-loopback host').toEqual([]);
    },
    { auto: true },
  ],

  signIn: async ({}, use) => {
    await use(async (page, person) => {
      await page.goto('/login');
      await submitLogin(page, person.email, seededPassword());
      await expect(page).not.toHaveURL(/\/login/);
    });
  },

  api: async ({}, use) => {
    await use(async (page) => apiFor(page.request));
  },
});

/** Fills and submits the real sign-in form (labels carry a required marker: "Work email*", "Password*"). */
export async function submitLogin(page: Page, email: string, password: string) {
  await page.getByRole('textbox', { name: /^Work email/ }).fill(email);
  await page.getByRole('textbox', { name: /^Password/ }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
}

/** Direct calls to the real API with the browser's session cookie and its CSRF token (used for setup and verification). */
export async function apiFor(request: APIRequestContext): Promise<Api> {
  const base_ = `${ORIGINS.api}/api/v1`;
  const me = await request.get(`${base_}/auth/me`);
  const csrf = me.ok() ? ((await me.json()) as { csrfToken: string }).csrfToken : '';
  const wrap = async (res: Awaited<ReturnType<APIRequestContext['get']>>) => {
    const text = await res.text();
    let json: unknown;
    try {
      json = text ? JSON.parse(text) : undefined;
    } catch {
      json = text;
    }
    return { status: res.status(), json: json as any };
  };
  const headers = (extra?: Record<string, string>) => ({ 'x-csrf-token': csrf, ...(extra ?? {}) });
  return {
    csrf,
    get: async (p) => wrap(await request.get(`${base_}${p}`)),
    post: async (p, body, extra) => wrap(await request.post(`${base_}${p}`, { data: body ?? {}, headers: headers(extra) })),
    put: async (p, body) => wrap(await request.put(`${base_}${p}`, { data: body ?? {}, headers: headers() })),
    del: async (p) => wrap(await request.delete(`${base_}${p}`, { headers: headers() })),
    patch: async (p, body) => wrap(await request.patch(`${base_}${p}`, { data: body ?? {}, headers: headers() })),
    putBytes: async (p, data, contentType) => wrap(await request.put(`${base_}${p}`, { data, headers: headers({ 'content-type': contentType }) })),
  };
}

export { expect };
export const API_ORIGIN = ORIGINS.api;
