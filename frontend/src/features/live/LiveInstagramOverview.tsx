import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { SegmentedControl } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { KpiCard } from '@/components/ui/KpiCard';
import { Skeleton } from '@/components/ui/States';
import { HistoryChart, HistoryEmpty } from '@/features/instagram/SyncWidgets';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatNumber } from '@/lib/format';
import { instagramService } from '@/services/instagram';
import type { InstagramConnection, InstagramMedia } from '@/types/instagram';
import { LiveEmpty, LiveMediaCard, mediaMetric } from './LiveCommon';

/** Growth series offered in the chart, in this order (only those NADIA has observed are shown). */
const GROWTH_SERIES: Array<{ key: string; label: string }> = [
  { key: 'followers_count:daily_snapshot', label: msg('Followers') },
  { key: 'reach:daily', label: msg('Reach per day') },
  { key: 'views:rolling_28d', label: msg('Views (28 days)') },
  { key: 'total_interactions:rolling_28d', label: msg('Interactions (28 days)') },
  { key: 'media_count:daily_snapshot', label: msg('Posts') },
];

export type RankMetric = 'views' | 'reach' | 'likes' | 'comments';
const RANKS: Array<{ value: RankMetric; label: string }> = [
  { value: 'views', label: msg('Views') },
  { value: 'reach', label: msg('Reach') },
  { value: 'likes', label: msg('Likes') },
  { value: 'comments', label: msg('Comments') },
];

export function rankMedia(media: InstagramMedia[], metric: RankMetric) {
  return [...media].filter((m) => !m.removed).sort((a, b) => (mediaMetric(b, metric) ?? -1) - (mediaMetric(a, metric) ?? -1));
}

/** Followers, posts and the account's 28-day totals as colourful number tiles. */
export function LiveKpiStrip({ connection }: { connection: InstagramConnection }) {
  const t = useT();
  const insights = useQuery(`instagram:insights:${connection.id}`, () => instagramService.insights(connection.id), {
    enabled: connection.insightsAvailable,
    isEmpty: () => false,
  });
  const total = (metric: string) => insights.data?.totals.find((m) => m.metric === metric)?.value ?? null;
  const show = (v: number | null) => (v === null ? '–' : formatCompact(v));
  const pending = connection.insightsAvailable && insights.status === 'loading';
  const insightNote = connection.insightsAvailable ? t('Last 28 days, from Instagram') : t('Insights permission not given');
  return (
    <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
      <KpiCard label={msg('Followers')} value={show(connection.followersCount)} icon="group" tone="igPink" footnote={t('Now, from the profile')} />
      <KpiCard label={msg('Posts')} value={show(connection.mediaCount)} icon="grid_view" tone="igPurple" footnote={t('On the profile')} />
      <KpiCard label={msg('People reached')} value={pending ? <Skeleton className="h-7 w-16" /> : show(total('reach'))} icon="travel_explore" tone="igOrange" footnote={insightNote} />
      <KpiCard label={msg('Views')} value={pending ? <Skeleton className="h-7 w-16" /> : show(total('views'))} icon="visibility" tone="teal" footnote={insightNote} />
      <KpiCard label={msg('Interactions')} value={pending ? <Skeleton className="h-7 w-16" /> : show(total('total_interactions'))} icon="favorite" tone="success" footnote={insightNote} />
    </div>
  );
}

/** "Growth" card: a chart of what NADIA observed at each sync (gaps stay gaps). */
export function LiveGrowthCard({ connection, className }: { connection: InstagramConnection; className?: string }) {
  const t = useT();
  const history = useQuery(`instagram:history:${connection.id}`, () => instagramService.history(connection.id, 90), { isEmpty: () => false });
  const available = useMemo(
    () => GROWTH_SERIES.filter((g) => history.data?.series.some((s) => `${s.metric}:${s.kind}` === g.key && s.observedDays > 0)),
    [history.data],
  );
  const [picked, setPicked] = useState<string | null>(null);
  const key = picked && available.some((a) => a.key === picked) ? picked : available[0]?.key;
  const series = history.data?.series.find((s) => `${s.metric}:${s.kind}` === key);
  return (
    <section className={`bg-surface-card border border-border-strong rounded-xl shadow-card p-5 ${className ?? ''}`} aria-label={t('Growth')}>
      <div className="flex items-start justify-between gap-3 flex-wrap mb-3">
        <div>
          <h2 className="font-heading text-[1.0625rem] font-semibold text-text-primary flex items-center gap-2">
            <Icon name="trending_up" className="text-[1.2rem] text-rose-400" />
            {t('Growth')}
          </h2>
          <p className="text-body-sm text-text-secondary">{t('@{username}, last 90 days, from each sync.', { username: connection.username })}</p>
        </div>
        {available.length > 1 && (
          <SegmentedControl<string>
            ariaLabel={t('Growth metric')}
            value={key ?? ''}
            onChange={setPicked}
            options={available.map((a) => ({ value: a.key, label: t(a.label) }))}
          />
        )}
      </div>
      {history.status === 'loading' ? (
        <Skeleton className="h-[220px]" />
      ) : history.error ? (
        <p className="text-body-sm text-error">{t('Could not load the history: {error}', { error: history.error.message })}</p>
      ) : series ? (
        <HistoryChart series={series} height={220} />
      ) : (
        <HistoryEmpty />
      )}
    </section>
  );
}

/** Top posts and Reels of one account, ranked by a chosen number. */
export function LiveTopPosts({ connection, limit = 4, title, className }: { connection: InstagramConnection; limit?: number; title?: string; className?: string }) {
  const t = useT();
  const media = useQuery(`instagram:media:${connection.id}`, () => instagramService.media(connection.id), { isEmpty: () => false });
  const [metric, setMetric] = useState<RankMetric>('views');
  const ranked = useMemo(() => rankMedia(media.data ?? [], metric).slice(0, limit), [media.data, metric, limit]);
  return (
    <section className={`bg-surface-card border border-border-strong rounded-xl shadow-card p-5 ${className ?? ''}`} aria-label={title ?? t('Top posts')}>
      <div className="flex items-start justify-between gap-3 flex-wrap mb-4">
        <div>
          <h2 className="font-heading text-[1.0625rem] font-semibold text-text-primary flex items-center gap-2">
            <Icon name="emoji_events" className="text-[1.2rem] text-gold" />
            {title ?? t('Top posts')}
          </h2>
          <p className="text-body-sm text-text-secondary">{t('Your best posts and Reels on @{username}.', { username: connection.username })}</p>
        </div>
        <div className="flex items-center gap-3">
          <SegmentedControl<RankMetric> ariaLabel={t('Rank by')} value={metric} onChange={setMetric} options={RANKS.map((r) => ({ value: r.value, label: t(r.label) }))} />
          <Link to="/content" className="text-label-sm text-primary font-semibold hover:underline whitespace-nowrap">
            {t('All content')}
          </Link>
        </div>
      </div>
      {media.status === 'loading' ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {Array.from({ length: limit }, (_, i) => (
            <Skeleton key={i} className="aspect-[3/4]" />
          ))}
        </div>
      ) : media.error ? (
        <p className="text-body-sm text-error">{t('Could not load posts: {error}', { error: media.error.message })}</p>
      ) : ranked.length === 0 ? (
        <LiveEmpty icon="photo_library" title={t('No posts synced yet')} description={t('Run a sync from Accounts. Posts appear here with their latest numbers.')} className="shadow-none" />
      ) : (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {ranked.map((m, i) => (
            <LiveMediaCard key={m.id} media={m} connectionId={connection.id} rank={i + 1} />
          ))}
        </div>
      )}
      {media.data && media.data.length > 0 && (
        <p className="mt-3 text-[0.75rem] text-text-tertiary">
          {t('{count} posts synced. A dash means Instagram did not return that number.', { count: formatNumber(media.data.length) })}
        </p>
      )}
    </section>
  );
}
