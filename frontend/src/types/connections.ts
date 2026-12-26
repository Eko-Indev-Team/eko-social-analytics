/** GET /connections: the live Instagram accounts and Facebook Pages of the workspace (never sample accounts). */
export interface LiveConnection {
  platform: 'instagram' | 'facebook';
  id: string;
  name: string;
  status: string;
  /** Last successful sync (ISO), or null when it never synced. */
  lastSyncedAt: string | null;
  lastSyncStatus: string | null;
}

export interface LiveConnections {
  connections: LiveConnection[];
  connected: number;
  synced: number;
}

/** POST /connections/sync-all (X-9). */
export interface SyncAllItem {
  platform: 'instagram' | 'facebook';
  id: string;
  name: string;
  jobId?: string;
  deduplicated?: boolean;
  reason?: string;
  message?: string;
}

export interface SyncAllResult {
  queued: SyncAllItem[];
  skipped: SyncAllItem[];
  queuedCount: number;
  total: number;
  noConnections: boolean;
}
