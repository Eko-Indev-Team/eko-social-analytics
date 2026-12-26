// `npm run e2e:cleanup` — removes the resources of an E2E run that did not finish (as recorded in e2e/.out/run-state.json).
// `npm run e2e:cleanup -- --list` only lists containers labelled nadia.e2e=1 (from any run) without touching them.
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { STATE_FILE, stopRun } from './stack.mjs';

if (process.argv.includes('--list')) {
  const r = spawnSync('docker', ['ps', '-a', '--filter', 'label=nadia.e2e=1', '--format', '{{.Names}}\t{{.Status}}\t{{.Label "nadia.e2e.run"}}'], { encoding: 'utf-8' });
  console.log(r.stdout.trim() || 'No E2E containers.');
} else if (existsSync(STATE_FILE)) {
  await stopRun();
} else {
  console.log('No unfinished E2E run is recorded. Use --list to see labelled containers.');
}
