import { useEffect } from 'react';
import { invalidateQueries } from '@/hooks/useQuery';
import { isDemoMode } from '@/lib/config';

export const UNREAD_POLL_MS = 60_000;

/**
 * Keeps the header's unread count fresh without WebSockets: in api mode it re-asks the server once a minute,
 * only while the tab is visible, and right away when the tab becomes visible again. Demo mode does nothing.
 */
export function useUnreadPolling(enabled = true) {
  useEffect(() => {
    if (isDemoMode || !enabled) return;
    const refresh = () => {
      if (document.visibilityState === 'visible') invalidateQueries('notifications:unread');
    };
    const timer = window.setInterval(refresh, UNREAD_POLL_MS);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [enabled]);
}
