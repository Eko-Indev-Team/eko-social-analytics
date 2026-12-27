import { existsSync } from 'node:fs';
import { STATE_FILE, stopRun } from './stack.mjs';

/** Removes exactly this run's container and processes (also after failures). */
export default async function globalTeardown() {
  if (existsSync(STATE_FILE)) await stopRun();
}
