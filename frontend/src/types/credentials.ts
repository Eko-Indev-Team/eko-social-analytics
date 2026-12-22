/** Scheduled credential check (P1-20). `expiresAt` null = Meta reported no expiry, or not checked yet: never "expired". */
export type CredentialHealthStatus = 'unknown' | 'valid' | 'expiring' | 'invalid' | 'insufficient_permissions' | 'unavailable';

export interface CredentialHealth {
  status: CredentialHealthStatus;
  checkedAt: string | null;
  attemptedAt: string | null;
  expiresAt: string | null;
  dataAccessExpiresAt: string | null;
  missingScopes: string[];
  errorCode: string | null;
  method: string | null;
  nextCheckAt: string | null;
}

/** Durable Facebook Page sync job (SYNC-1). Queued / running / retrying are never "completed". */
export type SyncJobStatus = 'queued' | 'running' | 'retrying' | 'succeeded' | 'failed' | 'cancelled' | 'stale';

export interface SyncJob {
  id: string;
  status: SyncJobStatus;
  trigger: string;
  queuedAt: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  retryCount: number;
  maxRetries: number;
  nextRetryAt: string | null;
  errorCategory: string | null;
  errorMessage: string | null;
}

export interface PageSync {
  active: SyncJob | null;
  last: SyncJob | null;
}
