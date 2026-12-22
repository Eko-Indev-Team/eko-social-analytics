/**
 * FE-FLAKE-1: the routes are `React.lazy`. The first render of a lazy page transforms its whole module graph; with
 * every worker busy (full suite) that took longer than any findBy* timeout (8-15 s were tried), so correct screens
 * failed only under load. Loading the page modules in `beforeAll` (no time limit on assertions involved) moves that
 * one-off cost out of the tests; what the tests assert is unchanged.
 */
export function preloadPages(...loaders: Array<() => Promise<unknown>>) {
  beforeAll(async () => {
    await Promise.all(loaders.map((load) => load()));
  }, 120_000);
}
