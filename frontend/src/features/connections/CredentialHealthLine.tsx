import { msg, useT } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import type { CredentialHealth, CredentialHealthStatus, PageSync, SyncJobStatus } from '@/types/credentials';

const HEALTH: Record<CredentialHealthStatus, { label: string; className: string }> = {
  unknown: { label: msg('Authorization not checked yet'), className: 'text-text-tertiary' },
  valid: { label: msg('Authorization valid'), className: 'text-text-secondary' },
  expiring: { label: msg('Authorization expires soon: reconnect before it does'), className: 'text-amber-300 font-medium' },
  invalid: { label: msg('Authorization no longer valid: reconnect required'), className: 'text-error font-medium' },
  insufficient_permissions: { label: msg('Permissions missing: reconnect required'), className: 'text-error font-medium' },
  unavailable: { label: msg('Authorization check temporarily unavailable; it will retry'), className: 'text-text-tertiary' },
};

/** One line on an existing connection row: what the last scheduled check of the stored credential found. */
export function CredentialHealthLine({ health }: { health: CredentialHealth | null | undefined }) {
  const t = useT();
  if (!health) return null;
  const meta = HEALTH[health.status] ?? HEALTH.unknown;
  const expiry = [health.expiresAt, health.dataAccessExpiresAt].filter((v): v is string => !!v).sort()[0] ?? null;
  const checked = health.status !== 'unknown' && health.status !== 'unavailable';
  return (
    <p className="text-[0.75rem] mt-1 flex flex-wrap gap-x-3" data-testid="credential-health">
      <span className={meta.className}>{t(meta.label)}</span>
      {health.checkedAt && <span className="text-text-tertiary">{t('Checked {date}', { date: formatDate(health.checkedAt, { year: true }) })}</span>}
      {checked && expiry && <span className="text-text-tertiary">{t('Expires {date}', { date: formatDate(expiry, { year: true }) })}</span>}
      {checked && !expiry && health.status !== 'invalid' && <span className="text-text-tertiary">{t('No expiry reported by Meta')}</span>}
      {health.status === 'insufficient_permissions' && health.missingScopes.length > 0 && (
        <span className="font-mono text-text-tertiary">{health.missingScopes.join(', ')}</span>
      )}
    </p>
  );
}

const SYNC: Record<SyncJobStatus, { label: string; className: string }> = {
  queued: { label: msg('Sync queued'), className: 'text-text-secondary' },
  running: { label: msg('Syncing now'), className: 'text-text-secondary' },
  retrying: { label: msg('Sync retry scheduled'), className: 'text-amber-300' },
  succeeded: { label: msg('Last sync completed'), className: 'text-text-tertiary' },
  failed: { label: msg('Last sync failed'), className: 'text-error' },
  cancelled: { label: msg('Last sync cancelled'), className: 'text-text-tertiary' },
  stale: { label: msg('Last sync stopped: the authorization changed'), className: 'text-text-tertiary' },
};

/** The Page's background sync job: an active one (queued, running, retrying) wins over the last finished one. */
export function PageSyncLine({ sync }: { sync: PageSync | null | undefined }) {
  const t = useT();
  const job = sync?.active ?? sync?.last ?? null;
  if (!job) return null;
  const meta = SYNC[job.status] ?? SYNC.queued;
  const when = sync?.active ? null : job.finishedAt;
  return (
    <p className={`text-[0.75rem] mt-0.5 ${meta.className}`} data-testid="page-sync-status">
      {t(meta.label)}
      {when && <span className="text-text-tertiary"> · {formatDate(when, { year: true })}</span>}
    </p>
  );
}
