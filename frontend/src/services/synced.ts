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
};
