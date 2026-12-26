import { startRun } from './stack.mjs';

/** Builds the frontends and starts this run's isolated stack (see stack.mjs and docs/E2E.md). */
export default async function globalSetup() {
  await startRun();
}
