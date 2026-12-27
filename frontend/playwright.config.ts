import { defineConfig, devices } from '@playwright/test';
import { ORIGINS } from './e2e/support/stack.mjs';

/**
 * NADIA browser end-to-end suite (Unit 7, P2-8). See docs/E2E.md.
 *
 * Projects:
 *   api   Browser -> API-mode build -> real FastAPI -> disposable PostgreSQL (migrated with Alembic). Meta is the local
 *         mock provider behind the backend ("mocked provider"); nothing else is mocked.
 *   demo  Browser -> demo-mode build (bundled sample data; no backend).
 * Chromium only for now; another browser is another entry in `projects`.
 */
const ci = !!process.env.CI;

export default defineConfig({
  testDir: './e2e/specs',
  testMatch: /.*\.e2e\.ts$/,
  fullyParallel: false,
  workers: 1, // one browser + one API on an 8 GB machine; tests share one database that is reset before each test
  retries: 0, // flakiness is measured with repeated runs, never hidden by retries
  forbidOnly: ci,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  globalSetup: './e2e/support/global-setup.ts',
  globalTeardown: './e2e/support/global-teardown.ts',
  outputDir: './e2e/.out/test-results',
  reporter: [
    ['list'],
    ['html', { outputFolder: './e2e/.out/report', open: 'never' }],
    ['json', { outputFile: './e2e/.out/results.json' }],
    ['junit', { outputFile: './e2e/.out/junit.xml' }],
  ],
  use: {
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
    actionTimeout: 10_000,
    navigationTimeout: 20_000,
    locale: 'en-IN',
    timezoneId: 'Asia/Kolkata',
    serviceWorkers: 'block',
    launchOptions: {
      // Process-level confinement for the browser: every host name except loopback fails to resolve.
      args: ['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1', '--disable-background-networking',
        '--disable-component-update', '--no-pings', '--disable-domain-reliability',
        // WebRTC UDP does not go through an HTTP proxy: allow it only through the (dead) proxy, i.e. not at all.
        '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'],
      // Every context of the browser (including ones a test creates itself) sends non-loopback traffic, IP literals included,
      // to a closed loopback port. Only loopback bypasses it. Route-level confinement in fixtures.ts adds recording on top.
      proxy: { server: 'http://127.0.0.1:9', bypass: '127.0.0.1,localhost' },
    },
  },
  projects: [
    { name: 'api', testDir: './e2e/specs/api', use: { ...devices['Desktop Chrome'], baseURL: ORIGINS.web } },
    { name: 'demo', testDir: './e2e/specs/demo', use: { ...devices['Desktop Chrome'], baseURL: ORIGINS.demo } },
  ],
});
