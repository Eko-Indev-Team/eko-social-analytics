# End-to-end tests (Playwright)

The browser suite drives NADIA the way a person does, through the real stack:

```
Chromium -> React build (API mode) -> real FastAPI -> disposable PostgreSQL (real Alembic chain)
                                         |
                                         +-> simulated Meta (in-process mock, loopback only)
```

Only the external boundaries are simulated: Meta's Graph and Marketing APIs, and Meta's OAuth consent page. Everything else is the product's
own code: sessions, CSRF, permissions, tenancy, the credential and revocation logic, the advertising safety rules and the database.

A second project runs the browser-only demonstration build (`VITE_DATA_SOURCE=demo`), which has no backend.

## Running it

Requirements: Docker (for a throwaway `postgres:17-alpine`), Node 20, Python 3.12 with `backend/requirements.txt` installed, and about
1 GB of free memory.

```bash
cd frontend
npm ci
npm run e2e:install          # Chromium headless shell only (about 100 MB, once)
npm run e2e                  # both projects; builds the two frontends first
npm run e2e:api              # API-mode journeys only
npm run e2e:demo             # demo-build journeys only
npm run e2e:report           # open the last HTML report
npm run e2e:cleanup          # remove a run that did not finish (container + processes); --list shows labelled containers
npm run typecheck:e2e        # type-check the suite
```

Useful environment variables (all optional):

| Variable | Effect |
|---|---|
| `NADIA_E2E_PYTHON` | Python that runs the API. Default: `backend/.venv`, else `python`. |
| `NADIA_E2E_SKIP_BUILD=1` | Reuse the last two frontend builds if they were made for the same API origin and domains (local iteration only). |
| `NADIA_E2E_API_PORT`, `_CONTROL_PORT`, `_WEB_PORT`, `_DEMO_PORT` | Fixed ports (defaults 18471–18474). A port in use stops the run; nothing is killed to free it. |

One worker, no retries, no sleeps. A run takes about 5–7 minutes on a laptop, most of it in the two frontend builds.

## What one run does

1. **Builds** the API-mode and demo-mode frontends with an empty `envDir` and every inherited `VITE_*` variable removed, so a local
   `.env` can never leak into the test build. The API origin and the synthetic e-mail domains are compiled in.
2. **Starts PostgreSQL** in a new container `nadia-e2e-pg-<run id>` (labels `nadia.e2e=1`, `nadia.e2e.run=<run id>`), memory-capped,
   data on tmpfs, port published on `127.0.0.1` only, with a random per-run password and `cluster_name=nadia_e2e_<run id>`.
3. **Starts the API** with `python -m e2e.serve` (see below): migrations to head, synthetic seed, a template database, then the API and
   the control server on loopback.
4. **Serves the two builds** from a tiny loopback static server with SPA fallback.
5. **Before every API test**, the run database is dropped and re-created from the template, the mock provider is reset and
   the guard logs are cleared. Tests do not depend on each other or on order.
6. **After every test**, the suite fails the test if the API process tried any outbound connection that is not the simulated Meta, or if
   the browser tried to reach a non-loopback host.
7. **Teardown** stops exactly the recorded processes and removes exactly the container whose run label matches. It never touches other
   containers, never prunes, and never kills a process it did not start.

The run state is kept in `frontend/e2e/.out/run-state.json` while a run is alive; `npm run e2e:cleanup` uses it after a crash.

## Isolation: how the harness fails closed

`backend/e2e/` is test-only code. `app/` never imports it, and `.dockerignore` keeps it out of every image.

- **Preflight** (`e2e/isolation.py`) refuses to start, with exit code 2, if:
  - any production or provider variable is present (`DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `META_*`, `FACEBOOK_*`, `INSTAGRAM_*`,
    `GOOGLE_*`, `AI_*`, `ANTHROPIC_*`, `OPENAI_*`, `SMTP_*`, proxies, `PG*` and others);
  - `NADIA_E2E=1` or the run id is missing (an environment variable named TEST is not enough);
  - the admin database URL is not `postgresql+psycopg://…@127.0.0.1:<port>/postgres` with a synthetic password, or uses a reserved
    port (5432, 5544, 6379, 8000, 8100);
  - any per-run secret does not start with `e2e-synthetic-`.
- **Database check**: before any write, the server must report the run's own `cluster_name` and hold no database other than
  `postgres`, the templates and this run's two databases.
- **No `.env`**: settings are built in code (`Settings(_env_file=None, …)`) from synthetic values and installed in place of
  `get_settings`, so `backend/.env` is never read. Signup, e-mail, AI and the scheduler are off; Redis and Celery are not used (queued jobs
  are recorded instead).
- **Network guard**, in the API process:
  - `httpx` requests to Meta's hosts (`graph.facebook.com`, `graph.instagram.com`, `api.instagram.com`, `www.facebook.com`) are
    rewritten to the local mock;
  - every other non-loopback request is refused;
  - Python's socket layer (`getaddrinfo`, `connect`) allows loopback only.
- **Browser confinement**, in three layers:
  - Chromium resolves nothing but loopback (`--host-resolver-rules`);
  - every browser context, including one a test opens itself, sends non-loopback traffic (IP literals included) to a dead loopback
    proxy (`proxy: http://127.0.0.1:9`, bypass for loopback only). The run refuses to start if anything accepts connections on
    127.0.0.1:9, because the "dead" proxy would then be live;
  - WebRTC may not send UDP outside the proxy (`--force-webrtc-ip-handling-policy=disable_non_proxied_udp`), so it sends none;
  - service workers are blocked (`serviceWorkers: 'block'`), so nothing can fetch outside Playwright's view;
  - on top of that, the test fixture's context route continues loopback requests, answers Google Fonts and the profile-picture CDN
    with empty local stubs, and aborts and records anything else.
- **Grant revocation** is sent only through an injected `httpx.MockTransport`; Unit 6's own fence refuses a live DELETE. The harness
  injects a transport that forwards to the mock over loopback, so the real client, timeout and outcome classification run unchanged.

`specs/api/isolation.e2e.ts` proves these guarantees on every run:

- synthetic RFC 5737 and `.invalid` destinations are refused over HTTP and over raw sockets;
- a browser fetch to an outside host is blocked and recorded;
- the dead proxy port is closed;
- a browser context a test creates itself, with no route handler, still cannot reach host names or IP addresses;
- a page cannot register a service worker;
- the test-only control API refuses a missing or wrong token, and the product API has no control routes;
- the mock log contains only Meta hosts and no tokens or secrets;
- the launcher refuses six hostile configurations.

## The simulated Meta (`backend/e2e/mock_meta.py`)

It answers the calls NADIA makes, with the contracts the backend tests already use:

- OAuth code exchange and long-lived token exchange;
- `debug_token`;
- `me`, `me/permissions` and `me/accounts` (two synthetic Pages from one login);
- Page reads;
- `DELETE /{user}/permissions` with the app token;
- Marketing API creates, reads and status or budget changes, with numeric ids.

`appsecret_proof` is checked where Meta requires it. Secret parameters are redacted in its request log.

Tests script failures through the control API instead of mocking NADIA:

| Mode | Meaning |
|---|---|
| `timeout` | No answer within the client's 3 s timeout; the change is **not** applied. |
| `timeout_after_apply` | The change **is** applied, but the answer never arrives (the ambiguous case). |
| `error` | A Graph error answer with the given status and body. |
| `drop` | The connection is closed. |

`tokenValid: false` makes `debug_token` report an invalid credential, and `account` overrides the ad account read.

## Fixtures (`frontend/e2e/support/`)

| File | Purpose |
|---|---|
| `fixtures.ts` | `test`, `expect`, and the fixtures below. |
| `identities.ts` | Seeded people (`PEOPLE.alphaOwner`, `alphaAdmin`, `alphaEditor`, `alphaViewer`, `betaOwner`, `demoOwner`) and leads. Their password is random per run (`seededPassword()`); no fixed credential exists. |
| `ads.ts` | Ad Studio setup through the real API: `draft`, `ready`, `published`, `running`, `spendingLimit`. |
| `stack.mjs`, `build.mjs`, `static-server.mjs`, `cleanup.mjs`, `global-*.ts` | The run lifecycle. |

The fixtures in `fixtures.ts`:

- `signIn(page, person)` signs in through the login form.
- `api(page)` calls the API with the page's session and CSRF token, for setup and verification.
- `control` gives the run's control API:
  - `reset`, `scenario` and `mockRequests`, plus `writes(filter)` for the mock provider;
  - `network`, the guard logs;
  - `sql`, read-only `SELECT` with a 5 s timeout;
  - `config`, which only switches `meta_grant_revocation_enabled`;
  - `probe`;
  - `sessions(email, 'revoke' | 'expire')`;
  - `credentialCheck()`;
  - `ageAdsOperations(seconds)`, time travel past the product's 60 s minimum before a read-only reconciliation, instead of sleeping.
    It moves every operation of the affected draft by the same amount, so the order the product shows (newest attempt first) is
    unchanged. Moving only the unresolved operation once made an earlier Start look newer and hid "Check with Meta" (seen in 2 of
    3 full runs before the fix). The reconcile test asserts that an early check is still refused (`too_early`) before the clock
    moves, and that the order of operations is the same before and after, so the control cannot hide the product's rule.

The control server listens on loopback with a per-run token. It does not exist outside an E2E run.

Seed data (`backend/e2e/seed.py`):

- the standard demonstration workspace;
- two live workspaces, Alpha and Beta, with an Owner, Admin, Editor and Viewer in Alpha and an Owner in Beta;
- synthetic ad leads, with one synced synthetic ad per workspace;
- the Ad Studio reference datasets for districts Testpur and Kheri;
- three notifications.

Every name, e-mail address (`*.e2e.example`), phone number and id is synthetic. Workspace reporting dates follow the current day, so the
seed is deterministic within a day.

## The journeys

| Spec | Covers |
|---|---|
| `auth` | Valid and invalid sign-in; HttpOnly SameSite cookie; no CSRF token in web storage; protected route redirect and return; reload; sign-out revokes the server session; revoked and expired sessions; CSRF refusal; password reset (nothing sent); Viewer cannot manage the team. |
| `workspaces` | Alpha/Beta lead isolation in the screen and at the API, including a direct id from the other workspace; switching person in one browser; ESAF answer saved and shown after reload; Viewer masking; notifications per workspace and permission; mark-as-read persists; a live workspace shows empty, not sample, numbers; the demonstration workspace is labelled; a failing endpoint shows an error state. |
| `accounts` | Facebook Login through a simulated consent page; encrypted tokens; first sync queued; Viewer cannot connect; local disconnect never shown as removed at Meta; shared-login warning; revocation confirmed only by Meta; an unanswered revocation stays unconfirmed, is never resent and can be recorded by a person as their record; only account managers see removals; an invalid credential is flagged for reconnection. |
| `ads-safety` | Publish creates every object PAUSED, once even after a double click; no spending limit blocks start; start needs explicit confirmation and starts once after a double click; pause changes only the campaign; an unanswered pause is unconfirmed, blocks other changes and is not resent; reconciliation settles it by reading; a person's recorded outcome is shown as theirs; Editors and Viewers cannot start or pause, in the screen or at the API. |
| `isolation` | The harness guarantees above. |
| `demo` | The demonstration build: no accounts, no API calls, sample labels, Ad Studio dry run. |

## Writing a test

- Use `test` and `expect` from `support/fixtures`, and accessible locators (`getByRole`, `getByLabel`, `getByText` on visible copy,
  `getByTitle`). Avoid CSS selectors and test ids unless no accessible name exists.
- Set up state through the real API (`api(page)`, `support/ads.ts`) and verify outcomes three ways where it matters: the screen, the API,
  and `control.sql` or `control.writes`.
- Never `waitForTimeout`. Wait on visible state. For product time rules, move the clock with a control call.
- Script provider behaviour with `control.scenario`; never mock NADIA's own endpoints. The one exception is a deliberate fault
  injection on a single endpoint to test an error state, which must be labelled as such in the test.
- Each test starts from the seeded template; do not rely on another test's data.

## Reports and debugging

Output goes to `frontend/e2e/.out/` (git-ignored, Docker-ignored):

- `report/`, the HTML report;
- `results.json` and `junit.xml`;
- `test-results/`, with traces and screenshots of failed tests only;
- `logs/api.log` and `logs/static.log`, capped at 2 MB.

`npx playwright show-trace <trace.zip>` replays a failure. All of it holds synthetic data only. **Never commit it**, and never commit
browser storage state.

## CI

The `e2e` job in `.github/workflows/ci.yml`:

1. installs the backend requirements and the frontend packages;
2. type-checks the suite and installs the Chromium headless shell;
3. runs `npm run e2e` with one worker and no retries;
4. always runs `e2e:cleanup`;
5. on failure only, uploads the report, traces and logs for 7 days.

It defines no database URL or provider variable at job level (the launcher would refuse), uses no secrets and deploys nothing. The
other jobs, and the deployment workflow, are unchanged.

**Required check:** we recommend making `End-to-end (Playwright, isolated stack)` a required status check once it has passed on about
ten consecutive runs on `main` without a flaky result. Until then, keep it informational. Branch protection is changed only by a repository
administrator; this change does not alter it.

## Limitations

- The provider is simulated. The suite proves NADIA's behaviour against Meta's documented contracts, not Meta's real behaviour.
  Revocation and live publishing still need the staging checks listed in docs/ADS.md and docs/SECURITY.md (ADS-L1, REV-1–4).
- Chromium only. Firefox and WebKit are not covered.
- Instagram Login, Google sign-in, e-mail delivery, AI and webhooks are not exercised. They are off or unconfigured in the E2E stack.
- Redis, Celery and the scheduler are not part of the run. Queued jobs are recorded and asserted, not executed.
- Visual regression and accessibility audits are out of scope. Locators are accessible names, which catches some regressions only.
- The network guards are application-level, not operating-system-level. Nothing here is a firewall. Known uncovered paths:
  - API process: the guard patches `httpx` and Python's socket layer. A native extension with its own networking (libpq is the only
    one in use, and the launcher checks it points at the run's loopback database), or a child process, would bypass it. The API
    starts no child processes in the E2E configuration.
  - Browser: host-name resolution is disabled, HTTP(S) and WebSocket go to the dead proxy, WebRTC UDP is disabled and service
    workers are blocked. Chromium's background services are switched off by flag, but a Chromium feature that ignored both the
    resolver rules and the proxy would not be caught; the fixture's route sees page traffic only.
  - The Node test runner and the launcher talk only to loopback, but are not guarded.
  For real isolation, run the suite in a container or VM with no outbound route. CI runners have outbound access, so CI relies on
  these application-level guards plus having no provider credentials at all: a request that escaped would carry no token.
