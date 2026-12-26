import type { ReactNode } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Button, LinkButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { EmptyState } from '@/components/ui/States';
import { FacebookMark } from '@/features/facebook/facebookMeta';
import { useT } from '@/i18n/I18nContext';
import { cn, formatNumber } from '@/lib/format';
import type { ContentFormat, SyncSource, SyncedMetric, SyncedPlatform } from '@/types/synced';

/** Locale date and time of a server timestamp, or an em dash when there is none. */
export function formatSyncTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

/**
 * One synced metric. A value Meta reported is shown as is (a reported 0 stays 0); a missing one says "Unavailable"
 * (Meta did not return it) or "Not applicable" (the platform has no such metric), never 0 (docs/METRICS.md).
 */
export function MetricValue({ metric, className }: { metric: SyncedMetric | undefined; className?: string }) {
  const t = useT();
  if (metric && metric.status === 'reported' && metric.value !== null)
    return (
      <span className={cn('tnum', className)} data-metric-status="reported">
        {formatNumber(metric.value)}
      </span>
    );
  const na = metric?.status === 'not_applicable';
  return (
    <span
      className={cn('text-[0.75rem] text-text-tertiary', className)}
      data-metric-status={na ? 'not_applicable' : 'unavailable'}
      title={na ? t('This platform does not have this metric.') : t('Meta did not return this number. It is not a zero.')}
    >
      {na ? t('Not applicable') : t('Unavailable')}
    </span>
  );
}

export function PlatformChip({ platform, name }: { platform: SyncedPlatform; name?: string }) {
  const t = useT();
  return (
    <span className="inline-flex items-center gap-1.5 text-[0.75rem] text-text-secondary">
      {platform === 'facebook' ? <FacebookMark size={14} /> : <span aria-hidden className="ig-gradient inline-block w-3.5 h-3.5 rounded-[4px]" />}
      <span>{name ?? (platform === 'facebook' ? t('Facebook') : t('Instagram'))}</span>
    </span>
  );
}

export function FormatBadge({ format }: { format: ContentFormat }) {
  const t = useT();
  const label: Record<ContentFormat, string> = {
    reel: t('Reel'),
    image: t('Image'),
    video: t('Video'),
    carousel: t('Carousel'),
    story: t('Story'),
    post: t('Post'),
    other: t('Other'),
  };
  return <Badge tone="neutral">{label[format]}</Badge>;
}

const USABLE = new Set(['connected', 'action_required']);

/** "Last successful sync …" plus a warning when an account whose rows are shown is disconnected or needs attention. */
export function SyncStatusLine({ sources, lastSyncedAt }: { sources: SyncSource[]; lastSyncedAt: string | null }) {
  const t = useT();
  const stale = sources.filter((s) => !USABLE.has(s.status));
  return (
    <div className="space-y-3">
      <p className="text-[0.8125rem] text-text-secondary inline-flex items-center gap-1.5" data-testid="synced-last-sync">
        <Icon name="sync" className="text-[1rem] text-text-tertiary" />
        {lastSyncedAt ? t('Last successful sync: {time}', { time: formatSyncTime(lastSyncedAt) }) : t('No successful sync yet')}
      </p>
      {stale.length > 0 && (
        <Notice tone="warning" icon="link_off" title={t('Some accounts are not connected')}>
          <span data-testid="synced-stale-sources">
            {stale.map((s) => `${s.name} (${s.lastSyncedAt ? t('last sync {time}', { time: formatSyncTime(s.lastSyncedAt) }) : t('never synced')})`).join(' · ')}
            {' — '}
            {t('their stored data is shown, but it is not refreshed until you reconnect.')}
          </span>
        </Notice>
      )}
    </div>
  );
}

export type SyncedEmptyKind = 'no_connection' | 'not_synced' | 'filtered';

/** Which honest empty state applies to an empty page of synced rows. */
export function syncedEmptyKind(sources: SyncSource[], filtered: boolean): SyncedEmptyKind {
  if (filtered) return 'filtered';
  if (sources.length === 0) return 'no_connection';
  return 'not_synced';
}

/** Empty states: never numbers. `title` is the screen's translated name. */
export function SyncedEmpty({
  kind,
  lastSyncedAt,
  title,
  onReset,
}: {
  kind: SyncedEmptyKind;
  lastSyncedAt: string | null;
  title: string;
  onReset?: () => void;
}): ReactNode {
  const t = useT();
  if (kind === 'filtered')
    return (
      <EmptyState
        icon="filter_alt_off"
        title={t('Nothing matches these filters')}
        description={t('Try changing the filters.')}
        action={
          onReset ? (
            <Button size="xs" icon="restart_alt" onClick={onReset}>
              {t('Clear filters')}
            </Button>
          ) : undefined
        }
      />
    );
  if (kind === 'no_connection')
    return (
      <div data-testid="synced-empty" data-kind="no_connection">
        <EmptyState
          icon="link_off"
          title={t('No connected accounts')}
          description={t('{view} needs a connected Instagram account or Facebook Page. Connect one to see live data.', { view: title })}
          action={<LinkButton to="/accounts">{t('Connect an account')}</LinkButton>}
        />
      </div>
    );
  return (
    <div data-testid="synced-empty" data-kind="not_synced">
      <EmptyState
        icon="hourglass_top"
        title={t('No data synced yet')}
        description={lastSyncedAt ? t('Last sync: {time}', { time: formatSyncTime(lastSyncedAt) }) : t('Last sync: never')}
        action={<LinkButton to="/accounts">{t('Accounts')}</LinkButton>}
      />
    </div>
  );
}

/** Small explanation shown once per live screen: where the numbers come from. */
export function SyncedSourceNote() {
  const t = useT();
  return (
    <p className="text-[0.75rem] text-text-tertiary">
      {t('Numbers are as Meta reported them at the last sync. "Unavailable" means Meta did not return that number; it is not a zero.')}
    </p>
  );
}

/** What the Facebook post numbers are: Meta renamed post impressions to media views in 2025 (docs/METRICS.md M-7). */
export function FacebookMetricNote() {
  const t = useT();
  return (
    <p className="text-[0.75rem] text-text-tertiary" data-testid="synced-facebook-metric-note">
      {t("Facebook views / impressions are Meta's post media views (Meta's impressions for posts it reports the older way); Facebook reach counts the unique accounts that viewed the post. Neither is the same metric as Instagram views.")}
    </p>
  );
}
