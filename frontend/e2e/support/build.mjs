// Builds the two frontends the E2E suite serves, with an explicit, synthetic environment only.
//   node e2e/support/build.mjs <api|demo> <outDir> [apiOrigin]
// envDir points at an empty directory, so no frontend/.env* file (which could hold a real API URL) is read.
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { build } from 'vite';

const [kind, outDir, apiOrigin] = process.argv.slice(2);
if (!['api', 'demo'].includes(kind) || !outDir) {
  console.error('usage: build.mjs <api|demo> <outDir> [apiOrigin]');
  process.exit(2);
}
const emptyEnvDir = join(outDir, '..', 'empty-env');
mkdirSync(emptyEnvDir, { recursive: true });
for (const key of Object.keys(process.env)) if (key.startsWith('VITE_')) delete process.env[key];
process.env.VITE_BASE_PATH = '/';
process.env.VITE_DATA_SOURCE = kind;
process.env.VITE_ALLOWED_EMAIL_DOMAINS = process.env.NADIA_E2E_EMAIL_DOMAINS ?? '';
if (kind === 'api') {
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(apiOrigin ?? '')) {
    console.error('the API origin must be http://127.0.0.1:<port>');
    process.exit(2);
  }
  process.env.VITE_API_BASE_URL = `${apiOrigin}/api/v1`;
}
await build({
  configFile: 'vite.config.ts',
  envDir: emptyEnvDir,
  mode: kind === 'api' ? 'api' : 'production',
  logLevel: 'warn',
  build: { outDir, emptyOutDir: true, reportCompressedSize: false, sourcemap: false },
});
