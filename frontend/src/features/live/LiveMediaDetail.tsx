import { useMemo, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { chartTooltipStyle } from '@/components/charts/chartTheme';
import { LinkButton } from '@/components/ui/Button';
import { SegmentedControl } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { KpiCard } from '@/components/ui/KpiCard';
import { Avatar, ImageWithFallback } from '@/components/ui/Misc';
import { Skeleton } from '@/components/ui/States';
import { formatDateTime, metricLabels } from '@/features/instagram/liveMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatNumber } from '@/lib/format';
import { instagramService } from '@/services/instagram';
import type { InstagramMedia, MediaHistory } from '@/types/instagram';
import { LiveEmpty, LiveHero, LivePill, isReel, mediaKindLabel, mediaMetric, useLiveConnections } from './LiveCommon';

const TILES: Array<{ metric: string; label: string; icon: string; tone: 'igPink' | 'igOrange' | 'igPurple' | 'teal' | 'success' | 'gold' }> = [
  { metric: 'views', label: msg('Views'), icon: 'visibility', tone: 'teal' },
  { metric: 'reach', label: msg('People reached'), icon: 'travel_explore', tone: 'igOrange' },
  { metric: 'likes', label: msg('Likes'), icon: 'favorite', tone: 'igPink' },
  { metric: 'comments', label: msg('Comments'), icon: 'chat_bubble', tone: 'igPurple' },
  { metric: 'shares', label: msg('Shares'), icon: 'send', tone: 'success' },
  { metric: 'saved', label: msg('Saves'), icon: 'bookmark', tone: 'gold' },
];

/** How a post's numbers grew between syncs (one point per sync; no invented values in between). */
function MediaGrowthChart({ history }: { history: MediaHistory }) {
  const t = useT();
  const usable = history.series.filter((s) => s.points.some((p) => p.value !== null));
  const [picked, setPicked] = useState<string | null>(null);
  const metric = picked && usable.some((s) => s.metric === picked) ? picked : (usable.find((s) => s.metric === 'views') ?? usable[0])?.metric;
  const series = usable.find((s) => s.metric === metric);
  const data = useMemo(
    () => (series?.points ?? []).map((p) => ({ at: new Date(p.observedAt).toLocaleDateString(undefined, { month: 'short', day: '2-digit' }), value: p.value })),
    [series],
  );
  if (!series) {
    return <LiveEmpty icon="timeline" title={t('No history yet')} description={t('Numbers are recorded at each sync. The chart appears after the first one.')} className="shadow-none" />;
  }
  const label = metricLabels[series.metric] ? t(metricLabels[series.metric]) : series.metric;
  return (
    <div>
      {usable.length > 1 && (
        <SegmentedControl<string>
          ariaLabel={t('Metric')}
          value={series.metric}
          onChange={setPicked}
          className="mb-3"
          options={usable.map((s) => ({ value: s.metric, label: metricLabels[s.metric] ? t(metricLabels[s.metric]) : s.metric }))}
        />
      )}
      <div style={{ height: 220 }} role="img" aria-label={t('{title} chart', { title: label })}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--chart-track)" strokeDasharray="4 4" />
            <XAxis dataKey="at" tickLine={false} axisLine={false} tick={{ fill: 'var(--app-muted)', fontSize: 11 }} minTickGap={24} />
            <YAxis tickLine={false} axisLine={false} tick={{ fill: 'var(--app-muted)', fontSize: 11 }} tickFormatter={(v: number) => formatCompact(v)} width={44} domain={['auto', 'auto']} />
            <Tooltip contentStyle={chartTooltipStyle} formatter={(value) => [typeof value === 'number' ? formatNumber(value) : t('no data'), label]} />
            <Line type="monotone" dataKey="value" stroke="var(--eko-gold)" strokeWidth={2} connectNulls={false} dot={{ r: 3, fill: 'var(--app-surface)' }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <p className="mt-2 text-[0.75rem] text-text-tertiary">{t('One point per sync. Instagram gives lifetime totals, so the line shows how they grew.')}</p>
    </div>
  );
}

function PostComments({ media }: { media: InstagramMedia }) {
  const t = useT();
  const comments = useQuery(`comments:live:post:${media.id}`, () => instagramService.liveComments({ mediaId: media.id, limit: 20 }), { isEmpty: () => false });
  const items = comments.data?.items ?? [];
  return (
    <section className="bg-surface-card border border-border-strong rounded-xl shadow-card p-5" aria-label={t('Comments on this post')}>
      <div className="flex items-center justify-between gap-2 mb-3">
        <h2 className="font-heading text-[1.0625rem] font-semibold text-text-primary flex items-center gap-2">
          <Icon name="forum" className="text-[1.2rem] text-rose-400" />
          {t('Comments on this post')}
        </h2>
        {comments.data && comments.data.total > 0 && (
          <LinkButton to="/comments" size="sm" iconRight="arrow_forward">
            {t('All comments')}
          </LinkButton>
        )}
      </div>
      {comments.status === 'loading' ? (
        <Skeleton className="h-40" />
      ) : comments.error ? (
        <p className="text-body-sm text-error">{t('Could not load comments: {error}', { error: comments.error.message })}</p>
      ) : items.length === 0 ? (
        <p className="text-body-sm text-text-tertiary">{t('No comments synced for this post yet.')}</p>
      ) : (
        <ul className="divide-y divide-border-subtle">
          {items.map((c) => (
            <li key={c.id} className="py-3 flex gap-3">
              <Avatar name={c.username ?? '?'} size="sm" />
              <div className="min-w-0">
                <p className="text-label-md">
                  <span className="font-semibold text-text-primary">@{c.username ?? t('unknown')}</span>{' '}
                  <span className="text-[0.75rem] text-text-tertiary">{c.commentedAt ? formatDateTime(c.commentedAt) : ''}</span>
                </p>
                <p className="text-body-sm text-text-primary break-words">{c.text}</p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** /content/:id?account=<connection> in the live build: one synced post or Reel with its numbers, growth and comments. */
export function LiveMediaDetail() {
  const t = useT();
  const { contentId = '' } = useParams();
  const [params] = useSearchParams();
  const live = useLiveConnections();
  const connectionId = params.get('account') ?? live.primary?.id ?? '';
  const media = useQuery(`instagram:media:${connectionId}`, () => instagramService.media(connectionId), { enabled: !!connectionId, isEmpty: () => false });
  const item = media.data?.find((m) => m.id === contentId);
  const history = useQuery(`instagram:media-history:${connectionId}:${contentId}`, () => instagramService.mediaHistory(connectionId, contentId), {
    enabled: !!item,
    isEmpty: () => false,
  });
  useDocumentTitle(item ? t('{title} – details', { title: (item.caption ?? t('Post')).slice(0, 40) }) : t('Post details'));

  const back = (
    <LinkButton to="/content" icon="arrow_back">
      {t('Back to Content')}
    </LinkButton>
  );

  if (live.loading || (connectionId && media.status === 'loading')) {
    return (
      <div className="space-y-5">
        <Skeleton className="h-32" />
        <Skeleton className="h-96" />
      </div>
    );
  }
  if (!item) {
    return <LiveEmpty icon="search_off" title={t('Post not found')} description={t('This post is not among the posts synced from your connected Instagram account.')} action={back} />;
  }

  return (
    <div className="space-y-6">
      <LiveHero
        icon={isReel(item) ? 'movie' : 'photo'}
        eyebrow={<LivePill />}
        title={t(mediaKindLabel(item))}
        description={item.caption || t('No caption')}
        actions={
          <>
            {back}
            {item.permalink && (
              <a
                href={item.permalink}
                target="_blank"
                rel="noreferrer"
                className="px-3.5 py-2 rounded-xl bg-white/15 border border-white/30 text-white text-label-md font-semibold inline-flex items-center gap-1.5 hover:bg-white/25 transition-colors"
              >
                <Icon name="open_in_new" className="text-[1rem]" />
                {t('Open on Instagram')}
              </a>
            )}
          </>
        }
      >
        <p className="mt-2 text-[0.75rem] text-white/75">
          {item.postedAt ? t('Posted {time}', { time: formatDateTime(item.postedAt) }) : ''}
          {item.insightsCapturedAt ? ` · ${t('Numbers from {time}', { time: formatDateTime(item.insightsCapturedAt) })}` : ''}
        </p>
      </LiveHero>

      <section className="grid grid-cols-12 gap-5">
        <div className="col-span-12 lg:col-span-4 bg-surface-card border border-border-strong rounded-xl shadow-card overflow-hidden">
          <div className="aspect-square bg-surface-canvas">
            <ImageWithFallback src={item.thumbnailUrl ?? item.mediaUrl ?? undefined} alt={item.caption ?? t('Instagram post')} className="w-full h-full object-cover" fallbackIcon={isReel(item) ? 'movie' : 'image'} />
          </div>
        </div>
        <div className="col-span-12 lg:col-span-8 flex flex-col gap-5">
          <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
            {TILES.map((tile) => {
              const v = mediaMetric(item, tile.metric);
              return <KpiCard key={tile.metric} label={tile.label} value={v === null ? '–' : formatCompact(v)} icon={tile.icon} tone={tile.tone} footnote={v === null ? t('Not returned by Instagram') : t('Lifetime total')} />;
            })}
          </div>
          <section className="bg-surface-card border border-border-strong rounded-xl shadow-card p-5" aria-label={t('Growth since posting')}>
            <h2 className="font-heading text-[1.0625rem] font-semibold text-text-primary flex items-center gap-2 mb-3">
              <Icon name="trending_up" className="text-[1.2rem] text-gold" />
              {t('Growth since posting')}
            </h2>
            {history.status === 'loading' ? <Skeleton className="h-[220px]" /> : history.data ? <MediaGrowthChart history={history.data} /> : <p className="text-body-sm text-text-tertiary">{t('No history yet')}</p>}
          </section>
        </div>
      </section>

      <PostComments media={item} />
    </div>
  );
}
