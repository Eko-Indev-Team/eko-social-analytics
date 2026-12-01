import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './styles/index.css';

/**
 * After a new release, a tab that was opened on the old release still asks for the old page chunks
 * (e.g. assets/SignupPage-<oldhash>.js), which the server no longer has ("Failed to fetch dynamically imported module").
 * Vite reports that as `vite:preloadError`: reload once to pick up the new release. A timestamp in sessionStorage stops
 * a reload loop if the file is missing for another reason (then the normal error screen shows).
 */
const RELOAD_KEY = 'nadia-chunk-reload-at';
window.addEventListener('vite:preloadError', (event) => {
  let last = 0;
  try {
    last = Number(sessionStorage.getItem(RELOAD_KEY) ?? 0);
  } catch {
    /* storage blocked: still try one reload below */
  }
  if (Date.now() - last < 30_000) return; // already reloaded just now; let the error surface
  try {
    sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
  } catch {
    /* ignore */
  }
  event.preventDefault();
  window.location.reload();
});

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
