/**
 * URL of a file in `public/`, honouring Vite's base path. The app is served under a sub-path on the server
 * (e.g. /eko-social-analytics/), so a bare "/eko-wordmark.svg" would 404 there; Vite only rewrites index.html, not
 * strings in components.
 */
export function asset(path: string): string {
  return `${import.meta.env.BASE_URL}${path.replace(/^\/+/, '')}`;
}
