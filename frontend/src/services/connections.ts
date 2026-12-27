import { apiClient } from '@/lib/api/client';
import type { LiveConnections, SyncAllResult } from '@/types/connections';

/** Live connections as one surface (api mode only; the browser demo build has no live connections). */
export const connectionsService = {
  list: () => apiClient.get<LiveConnections>('/connections'),
  /** Queues a real sync of every live Instagram account and Facebook Page. Sample accounts are never included. */
  syncAll: () => apiClient.post<SyncAllResult>('/connections/sync-all'),
};
