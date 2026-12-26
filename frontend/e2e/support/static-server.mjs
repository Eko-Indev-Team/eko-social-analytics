// Minimal static server for the E2E builds (loopback only, single-page-app fallback, no directory listing).
//   node e2e/support/static-server.mjs <port>=<dir> [<port>=<dir> ...]
import { createReadStream, existsSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, normalize, resolve } from 'node:path';

const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg', '.ico': 'image/x-icon',
  '.webp': 'image/webp', '.woff2': 'font/woff2', '.txt': 'text/plain; charset=utf-8', '.webmanifest': 'application/manifest+json',
};

const sites = process.argv.slice(2).map((arg) => {
  const [port, dir] = arg.split('=');
  return { port: Number(port), root: resolve(dir) };
});
if (!sites.length || sites.some((s) => !Number.isInteger(s.port) || !existsSync(join(s.root, 'index.html')))) {
  console.error('usage: static-server.mjs <port>=<built dir with index.html> ...');
  process.exit(2);
}

for (const { port, root } of sites) {
  createServer((req, res) => {
    const path = decodeURIComponent(new URL(req.url ?? '/', 'http://127.0.0.1').pathname);
    let file = normalize(join(root, path));
    if (!file.startsWith(root)) {
      res.writeHead(400).end();
      return;
    }
    if (!existsSync(file) || statSync(file).isDirectory()) file = join(root, 'index.html');
    res.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream', 'cache-control': 'no-store' });
    createReadStream(file).pipe(res);
  }).listen(port, '127.0.0.1', () => console.log(JSON.stringify({ event: 'listening', port })));
}
