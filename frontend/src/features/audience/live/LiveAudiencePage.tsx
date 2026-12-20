import { useState } from 'react';
import { Link } from 'react-router-dom';
import { PageHeader } from '@/components/layout/PageHeader';
import { Card } from '@/components/ui/Card';
import { SegmentedControl } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { HistoryChart, HistoryEmpty } from '@/features/instagram/SyncWidgets';
import { SyncedEmpty, formatSyncTime } from '@/features/synced/syncedMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import { audienceLiveService } from '@/services/audienceLive';
import type { LiveAudienceAccount } from '@/types/audienceLive';

type Days = '7' | '28' | '30' | '90';

/**
 * Audience of a live workspace (Batch 14, P1-2): each connected Instagram account's follower count and the daily
 * follower counts NADIA stored at each sync. Accounts are never added together; days without a sync stay empty.
 * Demographics are not synced, so no breakdown is shown (the sample screen's charts belong to the demo only).
 */
export function LiveAudiencePage() {
  const t = useT();
  useDocumentTitle(t('Audience'));
  const [days, setDays] = useState<Days>('28');
  const q = useQuery(`audience:live:${days}`, () => audienceLiveService.get(Number(days)), { isEmpty: () => false });
  const data = q.data;

  return (
    <div className="space-y-6" data-testid="live-audience">
      <PageHeader title={t('Audience')} description={t('Followers of your connected Instagram accounts, from what NADIA stored at each sync.')} />
      <div className="flex flex-wrap items-center gap-3">
        <SegmentedControl<Days>
          ariaLabel={t('Period')}
          value={days}
          onChange={setDays}
          options={[
            { value: '7', label: t('7 days') },
            { value: '28', label: t('28 days') },
            { value: '30', label: t('30 days') },
            { value: '90', label: t('90 days') },
          ]}
        />
        {data && (
          <span className="text-xs text-text-secondary">
            {t('Last sync')}: {formatSyncTime(data.syncedAt)}
          </span>
        )}
      </div>
      {q.status === 'loading' && <Skeleton className="h-64" />}
      {q.status === 'error' && <ErrorState error={q.error ?? undefined} onRetry={q.refetch} />}
      {data && data.accounts.length === 0 && <SyncedEmpty kind="no_connection" lastSyncedAt={null} title={t('Audience')} />}
      {data && data.accounts.length > 0 && !data.syncedAt && <SyncedEmpty kind="not_synced" lastSyncedAt={null} title={t('Audience')} />}
      {data && data.syncedAt && data.accounts.map((a) => <AccountAudience key={a.id} account={a} />)}
      {data && data.accounts.length > 0 && <p className="text-xs text-text-secondary">{t('Accounts are shown separately and never added together, because one person can follow several accounts. Empty days are days without a sync, not zeros.')}</p>}
    </div>
  );
}

function AccountAudience({ account: a }: { account: LiveAudienceAccount }) {
  const t = useT();
  const change = a.followerChange;
  return (
    <Card className="p-4 space-y-4" data-testid={`live-audience-${a.id}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <Link to={`/accounts/live/${a.id}`} className="font-heading font-semibold text-text-primary hover:underline">
          @{a.username}
        </Link>
        <span className="text-xs text-text-secondary">
          {t('Profile read')}: {formatSyncTime(a.profileFetchedAt)}
        </span>
      </div>
      <dl className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <Figure label={t('Followers')} value={a.followersCount == null ? t('Not reported') : formatNumber(a.followersCount)} />
        <Figure label={t('Following')} value={a.followsCount == null ? t('Not reported') : formatNumber(a.followsCount)} />
        <Figure
          label={t('Follower change in this period')}
          value={change.status === 'ok' && change.value != null ? `${change.value > 0 ? '+' : ''}${formatNumber(change.value)}` : t('Not enough syncs yet')}
          hint={change.status === 'ok' ? `${formatSyncTime(change.fromDate)} → ${formatSyncTime(change.toDate)}` : t('Needs follower counts from at least two different days in this period.')}
        />
      </dl>
      {a.observedDays === 0 ? (
        <HistoryEmpty />
      ) : (
        <HistoryChart series={{ metric: 'followers_count', kind: 'daily_snapshot', unit: 'count', points: a.followerSeries, observedDays: a.observedDays }} />
      )}
      <Notice tone="info">{t('Demographics (age, gender, location) are not synced yet, so no breakdown is shown.')}</Notice>
    </Card>
  );
}

function Figure({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="border border-border-strong rounded-xl p-3">
      <dt className="text-xs text-text-secondary">{label}</dt>
      <dd className="font-heading text-xl font-semibold text-text-primary">{value}</dd>
      {hint && <dd className="text-xs text-text-secondary mt-1">{hint}</dd>}
    </div>
  );
}
