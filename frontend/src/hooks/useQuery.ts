import { useCallback, useEffect, useRef, useState } from 'react';
import { usePreviewState } from '@/app/PreviewStateContext';
import { msg } from '@/i18n/I18nContext';

/**
 * Minimal data-fetching hook over the services layer (swap for TanStack Query when the
 * FastAPI backend lands). Results are cached per key for the session; mutations call
 * `invalidateQueries(prefix)` to refetch subscribers.
 */
export type QueryStatus = 'loading' | 'success' | 'empty' | 'error';

export interface QueryResult<T> {
  data: T | undefined;
  status: QueryStatus;
  error: Error | undefined;
  isFetching: boolean;
  refetch: () => void;
}

export class DemoPreviewError extends Error {
  constructor() {
    super(msg('Sample error: Instagram is busy right now. Try again soon.'));
    this.name = 'DemoPreviewError';
  }
}

const cache = new Map<string, unknown>();
const listeners = new Map<string, Set<() => void>>();
/**
 * Bumped by `clearQueryCache` (sign-in, sign-out, workspace change). A response to a request started before the bump
 * belongs to the previous identity or workspace: it is dropped, never cached or shown (P0-4 cache isolation).
 */
let generation = 0;
/** Mounted queries: wiped (and asked again, once) when the cache is cleared, so nothing on screen outlives the identity. */
const resetters = new Set<() => void>();

export function invalidateQueries(prefix: string) {
  for (const key of [...cache.keys()]) if (key.startsWith(prefix)) cache.delete(key);
  for (const [key, set] of listeners) if (key.startsWith(prefix)) set.forEach((fn) => fn());
}

/** Drops every cached result and orphans requests in flight. Called whenever the identity or workspace changes. */
export function clearQueryCache() {
  generation += 1;
  cache.clear();
  resetters.forEach((reset) => reset());
}

/** Test helper: the current cache generation. */
export function queryCacheGeneration() {
  return generation;
}

export function useQuery<T>(
  key: string,
  fetcher: () => Promise<T>,
  options: { enabled?: boolean; isEmpty?: (data: T) => boolean } = {},
): QueryResult<T> {
  const { enabled = true, isEmpty } = options;
  const { state: preview } = usePreviewState();
  const [data, setData] = useState<T | undefined>(() => cache.get(key) as T | undefined);
  const [error, setError] = useState<Error | undefined>();
  const [isFetching, setIsFetching] = useState(false);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const requestId = useRef(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // `again`: the previous answer was dropped because the identity or workspace changed while it was in flight; ask
  // once more, now for the new identity (never more than once, so a signed-out screen cannot loop).
  const run = useCallback((again = false) => {
    if (!enabled) return;
    const id = ++requestId.current;
    const startedIn = generation;
    const stale = () => {
      if (startedIn === generation) return false;
      if (!again && mounted.current && id === requestId.current) run(true);
      return true;
    };
    setIsFetching(true);
    setError(undefined);
    fetcherRef
      .current()
      .then((result) => {
        if (id !== requestId.current || stale()) return;
        cache.set(key, result);
        setData(result);
      })
      .catch((err: unknown) => {
        if (id !== requestId.current || stale()) return;
        setError(err instanceof Error ? err : new Error(String(err)));
      })
      .finally(() => {
        if (id === requestId.current) setIsFetching(false); // a re-run took a new id and owns the flag
      });
  }, [key, enabled]);

  useEffect(() => {
    const reset = () => {
      setData(undefined);
      setError(undefined);
      if (mounted.current) run(true);
    };
    resetters.add(reset);
    return () => {
      resetters.delete(reset);
    };
  }, [run]);

  useEffect(() => {
    const cached = cache.get(key) as T | undefined;
    setData(cached);
    if (cached === undefined) run();
    const set = listeners.get(key) ?? new Set();
    set.add(run);
    listeners.set(key, set);
    return () => {
      set.delete(run);
    };
  }, [key, run]);

  let status: QueryStatus;
  if (preview === 'loading') status = 'loading';
  else if (preview === 'error') status = 'error';
  else if (preview === 'empty') status = 'empty';
  else if (error) status = 'error';
  else if (data === undefined) status = 'loading';
  else if (isEmpty?.(data) || (Array.isArray(data) && data.length === 0)) status = 'empty';
  else status = 'success';

  return {
    data: preview === 'normal' ? data : undefined,
    status,
    error: preview === 'error' ? new DemoPreviewError() : error,
    isFetching,
    refetch: () => run(),
  };
}
