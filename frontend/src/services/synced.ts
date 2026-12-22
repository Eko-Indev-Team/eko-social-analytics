import { apiClient } from '@/lib/api/client';
import type { SyncedCommentsPage, SyncedCommentsQuery, SyncedContentDetail, SyncedContentPage, SyncedContentQuery } from '@/types/synced';

/** Query string of the set, non-default values only (stable order, so it can be part of a cache key). */
export function syncedQueryString(query: object): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '' || value === 'all') continue;
    qs.set(key, String(value));
  }
  const s = qs.toString();
  return s ? `?${s}` : '';
}

/**
 * Live workspaces only (Unit 10): synced Instagram media / Facebook posts and their comments. Never called in the demo
 * build or a demo workspace, which keep their sample screens unchanged.
 */
export const syncedService = {
  content: (query: SyncedContentQuery = {}) => apiClient.get<SyncedContentPage>(`/content/synced${syncedQueryString(query)}`),
  contentItem: (id: string) => apiClient.get<SyncedContentDetail>(`/content/synced/${encodeURIComponent(id)}`),
  comments: (query: SyncedCommentsQuery = {}) => apiClient.get<SyncedCommentsPage>(`/comments/synced${syncedQueryString(query)}`),
  /** P1-4: Instagram comment moderation; the server changes its row only after Meta confirms. */
  replyInstagram: (id: string, message: string) => apiClient.post<unknown>(`/integrations/instagram/comments/${encodeURIComponent(id)}/reply`, { message }),
  hideInstagram: (id: string, hidden: boolean) => apiClient.post<unknown>(`/integrations/instagram/comments/${encodeURIComponent(id)}/hide`, { hidden }),
  deleteInstagram: (id: string) => apiClient.delete<unknown>(`/integrations/instagram/comments/${encodeURIComponent(id)}`),
};
