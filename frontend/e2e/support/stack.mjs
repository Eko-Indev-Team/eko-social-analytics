// The E2E stack: fixed loopback ports, paths, and the lifecycle of one run's resources.
//
// One run owns exactly: one PostgreSQL container (label nadia.e2e.run=<runId>, tmpfs, 127.0.0.1 only), one API process
// (python -m e2e.serve) and one static server process. Their identities are written to e2e/.out/run-state.json before
// anything else happens, and stopRun() removes exactly those. Nothing else is stopped, pruned or reused.
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, rmSync, statSync, truncateSync, writeFileSync } from 'node:fs';
import { createConnection, createServer } from 'node:net';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const FRONTEND_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
export const BACKEND_DIR = resolve(FRONTEND_DIR, '..', 'backend');
export const OUT_DIR = join(FRONTEND_DIR, 'e2e', '.out');
export const STATE_FILE = join(OUT_DIR, 'run-state.json');
export const LOG_DIR = join(OUT_DIR, 'logs');
export const LABEL = 'nadia.e2e.run';
export const EMAIL_DOMAINS = 'alpha.e2e.example,beta.e2e.example,demo.e2e.example';
const PG_IMAGE = process.env.NADIA_E2E_PG_IMAGE ?? 'postgres:17-alpine';
const LOG_CAP_BYTES = 2 * 1024 * 1024;

function port(name, fallback) {
  const value = Number(process.env[name] ?? fallback);
  if (!Number.isInteger(value) || value <= 1024 || value >= 65536) throw new Error(`${name} must be a port number`);
  return value;
}

export const PORTS = {
  api: port('NADIA_E2E_API_PORT', 18471),
  control: port('NADIA_E2E_CONTROL_PORT', 18472),
  web: port('NADIA_E2E_WEB_PORT', 18473),
  demo: port('NADIA_E2E_DEMO_PORT', 18474),
};
export const ORIGINS = Object.fromEntries(Object.entries(PORTS).map(([k, p]) => [k, `http://127.0.0.1:${p}`]));

const log = (msg) => console.log(`[e2e] ${msg}`);
const synthetic = (bytes = 24) => `e2e-synthetic-${randomBytes(bytes).toString('hex')}`;

export function readState() {
  if (!existsSync(STATE_FILE)) throw new Error('No E2E run is active (e2e/.out/run-state.json is missing). Start it with `npm run e2e`.');
  return JSON.parse(readFileSync(STATE_FILE, 'utf-8'));
}

function writeState(state) {
  mkdirSync(OUT_DIR, { recursive: true });
  writeFileSync(STATE_FILE, JSON.stringify(state, null, 2));
}

function docker(args, { check = true } = {}) {
  const r = spawnSync('docker', args, { encoding: 'utf-8' });
  if (check && r.status !== 0) throw new Error(`docker ${args[0]} failed: ${(r.stderr || r.stdout || '').trim().slice(0, 400)}`);
  return (r.stdout || '').trim();
}

async function portFree(p) {
  return new Promise((ok) => {
    const s = createServer();
    s.once('error', () => ok(false));
    s.listen(p, '127.0.0.1', () => s.close(() => ok(true)));
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class Fatal extends Error {}

async function waitFor(what, fn, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    try {
      if (await fn()) return;
    } catch (e) {
      if (e instanceof Fatal) throw e;
      last = e;
    }
    await sleep(500);
  }
  throw new Error(`timed out waiting for ${what}${last ? ` (${last.message})` : ''}`);
}

/** A log file the child writes to directly (no pipe back to the runner). */
function logFile(name) {
  mkdirSync(LOG_DIR, { recursive: true });
  const path = join(LOG_DIR, name);
  return { path, fd: openSync(path, 'w') };
}

/** Logs are bounded: anything past 2 MB is cut when the run stops (the API logs at WARNING, access logs off). */
function capLog(path) {
  if (existsSync(path) && statSync(path).size > LOG_CAP_BYTES) truncateSync(path, LOG_CAP_BYTES);
}

export function pythonExecutable() {
  if (process.env.NADIA_E2E_PYTHON) return process.env.NADIA_E2E_PYTHON;
  for (const candidate of [join(BACKEND_DIR, '.venv', 'Scripts', 'python.exe'), join(BACKEND_DIR, '.venv', 'bin', 'python')]) {
    if (existsSync(candidate)) return candidate;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

/** Only what Python needs to run; no inherited credential, proxy or NADIA setting can reach the API process. */
export function allowListedEnv(extra) {
  const keep = ['PATH', 'Path', 'PATHEXT', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'HOME', 'USERPROFILE', 'LOCALAPPDATA',
    'APPDATA', 'LANG', 'LC_ALL'];
  const env = {};
  for (const k of keep) if (process.env[k] !== undefined) env[k] = process.env[k];
  return { ...env, PYTHONUTF8: '1', PYTHONDONTWRITEBYTECODE: '1', PYTHONUNBUFFERED: '1', ...extra };
}

function buildFrontends() {
  const stamp = join(OUT_DIR, 'build-stamp.json');
  const want = JSON.stringify({ api: ORIGINS.api, domains: EMAIL_DOMAINS });
  const reuse = process.env.NADIA_E2E_SKIP_BUILD === '1' && existsSync(stamp) && readFileSync(stamp, 'utf-8') === want &&
    existsSync(join(OUT_DIR, 'dist-api', 'index.html')) && existsSync(join(OUT_DIR, 'dist-demo', 'index.html'));
  if (reuse) {
    log('reusing the existing E2E builds (NADIA_E2E_SKIP_BUILD=1)');
    return;
  }
  for (const [kind, dir] of [['api', 'dist-api'], ['demo', 'dist-demo']]) {
    log(`building the ${kind}-mode frontend`);
    const r = spawnSync(process.execPath, ['e2e/support/build.mjs', kind, join(OUT_DIR, dir), ORIGINS.api], {
      cwd: FRONTEND_DIR, stdio: 'inherit', env: { ...process.env, NADIA_E2E_EMAIL_DOMAINS: EMAIL_DOMAINS },
    });
    if (r.status !== 0) throw new Error(`the ${kind}-mode frontend build failed`);
  }
  writeFileSync(stamp, want);
}

// The browser's proxy (playwright.config.ts) and the API's disabled Kiosk KAI URL point at 127.0.0.1:9 because nothing listens
// there. If something does, that "dead" endpoint would be live: refuse to start (fail closed).
export const DEAD_PORT = 9;
export function deadPortRefuses(port = DEAD_PORT) {
  return new Promise((done) => {
    const sock = createConnection({ host: '127.0.0.1', port });
    const finish = (refused) => { sock.destroy(); done(refused); };
    sock.setTimeout(2000, () => finish(false));
    sock.once('connect', () => finish(false));
    sock.once('error', (e) => finish(e.code === 'ECONNREFUSED'));
  });
}

export async function startRun() {
  if (existsSync(STATE_FILE)) {
    throw new Error('A previous E2E run did not finish cleanly (e2e/.out/run-state.json exists). Run `npm run e2e:cleanup` first.');
  }
  for (const [name, p] of Object.entries(PORTS)) {
    if (!(await portFree(p))) throw new Error(`port ${p} (${name}) is in use; set NADIA_E2E_${name.toUpperCase()}_PORT to a free port`);
  }
  if (!(await deadPortRefuses())) {
    throw new Error(`127.0.0.1:${DEAD_PORT} accepts connections; the browser's dead proxy would be live. Stop that listener first.`);
  }
  buildFrontends();

  const runId = randomBytes(5).toString('hex');
  const state = { runId, startedAt: new Date().toISOString(), container: null, pgPort: null, controlToken: synthetic(), seedPassword: synthetic(), pids: { api: null, static: null } };
  writeState(state);
  try {
    const password = synthetic(12);
    const name = `nadia-e2e-pg-${runId}`;
    state.container = name;
    writeState(state);
    log(`starting disposable PostgreSQL ${name}`);
    docker(['run', '-d', '--name', name, '--label', `${LABEL}=${runId}`, '--label', 'nadia.e2e=1', '--memory', '384m',
      '-e', 'POSTGRES_USER=nadia_e2e', '-e', `POSTGRES_PASSWORD=${password}`, '-e', 'POSTGRES_DB=postgres',
      '--tmpfs', '/var/lib/postgresql/data:rw,size=512m', '-p', '127.0.0.1::5432', PG_IMAGE,
      '-c', `cluster_name=nadia_e2e_${runId}`, '-c', 'fsync=off', '-c', 'synchronous_commit=off', '-c', 'full_page_writes=off',
      '-c', 'shared_buffers=32MB', '-c', 'max_connections=40']);
    const mapped = docker(['port', name, '5432/tcp']).split('\n')[0];
    state.pgPort = Number(mapped.split(':').pop());
    if (!mapped.startsWith('127.0.0.1:') || !state.pgPort) throw new Error(`unexpected port mapping ${mapped}`);
    writeState(state);
    await waitFor('PostgreSQL', () => spawnSync('docker', ['exec', name, 'pg_isready', '-h', '127.0.0.1', '-U', 'nadia_e2e', '-d', 'postgres']).status === 0, 60_000);

    log('starting the isolated API (migrations + synthetic seed)');
    const apiLog = logFile('api.log');
    const api = spawn(pythonExecutable(), ['-m', 'e2e.serve'], {
      cwd: BACKEND_DIR, windowsHide: true, detached: process.platform !== 'win32', stdio: ['ignore', apiLog.fd, apiLog.fd],
      env: allowListedEnv({
        NADIA_E2E: '1', NADIA_E2E_RUN_ID: runId,
        NADIA_E2E_ADMIN_DATABASE_URL: `postgresql+psycopg://nadia_e2e:${password}@127.0.0.1:${state.pgPort}/postgres`,
        NADIA_E2E_API_PORT: String(PORTS.api), NADIA_E2E_CONTROL_PORT: String(PORTS.control),
        NADIA_E2E_WEB_ORIGIN: ORIGINS.web, NADIA_E2E_DEMO_ORIGIN: ORIGINS.demo,
        NADIA_E2E_CONTROL_TOKEN: state.controlToken, NADIA_E2E_SEED_PASSWORD: state.seedPassword, NADIA_E2E_SECRET_KEY: synthetic(),
        NADIA_E2E_FERNET_KEY: randomBytes(32).toString('base64url') + '=',
      }),
    });
    closeSync(apiLog.fd);
    state.pids.api = api.pid ?? null;
    writeState(state);
    let exited = null;
    api.on('exit', (code) => (exited = code));
    let ready = null;
    await waitFor('the API to migrate and seed', () => {
      if (exited !== null) throw new Fatal(`the API process exited with code ${exited}; see e2e/.out/logs/api.log`);
      const line = readFileSync(apiLog.path, 'utf-8').split('\n').find((l) => l.startsWith('{"event": "ready"'));
      if (line) ready = JSON.parse(line);
      return ready !== null;
    }, 240_000);
    state.migrationHead = ready.migrationHead;
    writeState(state);
    await waitFor('API readiness', async () => (await fetch(`${ORIGINS.api}/ready`)).ok, 30_000);
    await waitFor('control API', async () =>
      (await fetch(`${ORIGINS.control}/__control/health`, { headers: { 'x-e2e-control-token': state.controlToken } })).ok, 30_000);
    api.unref();

    log('starting the static servers');
    const webLog = logFile('static.log');
    const web = spawn(process.execPath, ['e2e/support/static-server.mjs', `${PORTS.web}=${join(OUT_DIR, 'dist-api')}`,
      `${PORTS.demo}=${join(OUT_DIR, 'dist-demo')}`], { cwd: FRONTEND_DIR, windowsHide: true, detached: process.platform !== 'win32', stdio: ['ignore', webLog.fd, webLog.fd] });
    closeSync(webLog.fd);
    state.pids.static = web.pid ?? null;
    writeState(state);
    await waitFor('the web servers', async () => (await fetch(ORIGINS.web)).ok && (await fetch(ORIGINS.demo)).ok, 20_000);
    web.unref();
    log(`ready: run ${runId}, migration head ${state.migrationHead}, seed ${ready.seconds}s`);
    return state;
  } catch (error) {
    await stopRun(state).catch(() => undefined);
    throw error;
  }
}

function alive(pid) {
  if (!pid) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

function kill(pid) {
  if (!alive(pid)) return;
  if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore' });
  else process.kill(-pid, 'SIGTERM'); // detached outside Windows: the child leads its own process group
}

/** Removes exactly the resources recorded for this run. */
export async function stopRun(state = readState()) {
  const report = [];
  if (state.pids?.api && alive(state.pids.api)) {
    await fetch(`${ORIGINS.control}/__control/shutdown`, { method: 'POST', headers: { 'x-e2e-control-token': state.controlToken } }).catch(() => undefined);
    const deadline = Date.now() + 8000;
    while (alive(state.pids.api) && Date.now() < deadline) await sleep(250);
    kill(state.pids.api);
    report.push(`api process ${state.pids.api} stopped`);
  }
  if (state.pids?.static && alive(state.pids.static)) {
    kill(state.pids.static);
    report.push(`static server ${state.pids.static} stopped`);
  }
  if (state.container) {
    const owner = docker(['inspect', '-f', `{{ index .Config.Labels "${LABEL}" }}`, state.container], { check: false });
    if (owner === state.runId) {
      docker(['rm', '-f', '-v', state.container]);
      report.push(`container ${state.container} removed`);
    } else if (owner) {
      report.push(`container ${state.container} NOT removed: it is not labelled for run ${state.runId}`);
    }
  }
  for (const name of ['api.log', 'static.log']) capLog(join(LOG_DIR, name));
  rmSync(STATE_FILE, { force: true });
  for (const line of report) log(line);
  return report;
}
