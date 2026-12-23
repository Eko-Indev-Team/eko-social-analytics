import { useEffect, useState } from 'react';
import { Badge, type Tone } from '@/components/ui/Badge';
import { Button, LinkButton } from '@/components/ui/Button';
import { SearchInput, SegmentedControl, Select } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { KpiCard } from '@/components/ui/KpiCard';
import { Avatar, ImageWithFallback, Notice } from '@/components/ui/Misc';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { formatDateTime } from '@/features/instagram/liveMeta';
import { LiveConnectEmpty, LiveEmpty, LiveHero, LivePill, useLiveConnections } from '@/features/live/LiveCommon';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { cn, formatNumber } from '@/lib/format';
import { instagramService } from '@/services/instagram';
import type { LiveComment, LiveCommentStats } from '@/types/instagram';
import { CommentAiRow } from './CommentAiRow';

type SentimentFilter = 'all' | 'positive' | 'neutral' | 'negative';
const PAGE = 50;

const sentimentMeta: Record<string, { label: string; tone: Tone; icon: string }> = {
  positive: { label: msg('Positive'), tone: 'active', icon: 'sentiment_satisfied' },
  neutral: { label: msg('Neutral'), tone: 'neutral', icon: 'sentiment_neutral' },
  negative: { label: msg('Negative'), tone: 'error', icon: 'sentiment_dissatisfied' },
};

function useDebounced<T>(value: T, ms = 300) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

/** Share of AI-labelled comments per sentiment as one stacked bar. */
function SentimentBar({ stats }: { stats: LiveCommentStats }) {
  const t = useT();
  const total = stats.positive + stats.neutral + stats.negative;
  const part = (n: number) => (total ? `${(n / total) * 100}%` : '0%');
  return (
    <div className="bg-surface-card border border-border-strong rounded-2xl shadow-card p-4 flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <span className="text-body-sm font-medium text-text-secondary">{t('How people feel')}</span>
        <Icon name="mood" className="text-[1.2rem] text-ai-accent" />
      </div>
      {total === 0 ? (
        <p className="text-body-sm text-text-tertiary">{t('Label comments with AI to see this.')}</p>
      ) : (
        <>
          <div className="flex h-3 rounded-full overflow-hidden bg-surface-canvas" role="img" aria-label={t('Sentiment of labelled comments')}>
            <span className="bg-status-active" style={{ width: part(stats.positive) }} />
            <span className="bg-slate-500" style={{ width: part(stats.neutral) }} />
            <span className="bg-error" style={{ width: part(stats.negative) }} />
          </div>
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-[0.75rem]">
            {(['positive', 'neutral', 'negative'] as const).map((k) => (
              <span key={k} className="inline-flex items-center gap-1 text-text-secondary">
                <span className={cn('w-2 h-2 rounded-full', k === 'positive' ? 'bg-status-active' : k === 'neutral' ? 'bg-slate-500' : 'bg-error')} />
                {t(sentimentMeta[k].label)} <span className="tnum font-semibold text-text-primary">{formatNumber(stats[k])}</span>
              </span>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function CommentRow({ c }: { c: LiveComment }) {
  const t = useT();
  const sentiment = c.ai ? sentimentMeta[c.ai.sentiment] : undefined;
  const isReply = !!c.parentIgCommentId;
  return (
    <li className="group px-4 py-3.5 grid grid-cols-1 md:grid-cols-[minmax(0,1fr)_17rem] gap-x-6 gap-y-2 hover:bg-surface-card-subtle/50 transition-colors">
      <div className={cn('flex gap-3 min-w-0', isReply && 'pl-4 md:pl-8')}>
        {isReply && <Icon name="subdirectory_arrow_right" className="mt-1.5 -mr-1 text-[1.1rem] text-text-tertiary shrink-0" />}
        <Avatar name={c.username ?? '?'} size="sm" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="font-semibold text-body-md text-text-primary">@{c.username ?? t('unknown')}</span>
            {isReply && (
              <span className="text-[0.6875rem] font-medium uppercase tracking-wide text-text-tertiary bg-surface-canvas rounded px-1.5 py-0.5">{t('Reply')}</span>
            )}
            {c.hidden && (
              <Badge tone="paused" icon="visibility_off">
                {t('Hidden on Instagram')}
              </Badge>
            )}
            <span className="text-[0.75rem] text-text-tertiary">{c.commentedAt ? formatDateTime(c.commentedAt) : ''}</span>
          </div>
          <p className="mt-0.5 text-body-md text-text-primary whitespace-pre-wrap break-words">{c.text || <span className="text-text-tertiary italic">{t('No text')}</span>}</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            {sentiment && (
              <Badge tone={sentiment.tone} icon={sentiment.icon}>
                {t(sentiment.label)}
              </Badge>
            )}
            {c.ai?.leadSignal && (
              <Badge tone="amber" icon="local_fire_department">
                {t('Possible lead')}
              </Badge>
            )}
            {c.ai && c.ai.intent && <Badge tone="ai">{c.ai.intent.replace(/_/g, ' ')}</Badge>}
            {!c.ai && (
              <span className="text-[0.75rem] text-text-tertiary inline-flex items-center gap-1">
                <Icon name="auto_awesome" className="text-[0.85rem]" />
                {t('Not labelled yet')}
              </span>
            )}
            {c.likeCount ? (
              <span className="text-[0.75rem] text-text-secondary inline-flex items-center gap-0.5">
                <Icon name="favorite" className="text-[0.85rem] text-rose-400" />
                {formatNumber(c.likeCount)}
              </span>
            ) : null}
          </div>
        </div>
      </div>
      <div className="hidden md:flex items-center gap-2.5 self-start rounded-lg border border-border-subtle bg-surface-canvas/60 p-2">
        <span className="w-10 h-10 rounded-md overflow-hidden bg-surface-canvas shrink-0">
          <ImageWithFallback src={c.mediaThumbnailUrl ?? undefined} alt={c.mediaCaption ?? t('Instagram post')} className="w-full h-full object-cover" fallbackIcon="image" />
        </span>
        <span className="min-w-0 flex-1 text-[0.75rem] leading-snug">
          <span className="text-text-secondary line-clamp-2 break-words" title={c.mediaCaption ?? undefined}>
            {c.mediaCaption || t('No caption')}
          </span>
          {c.mediaPermalink && (
            <a href={c.mediaPermalink} target="_blank" rel="noreferrer" className="mt-0.5 inline-flex items-center gap-0.5 text-primary font-semibold hover:underline">
              {t('Open on Instagram')}
              <Icon name="open_in_new" className="text-[0.8rem]" />
            </a>
          )}
        </span>
      </div>
    </li>
  );
}

/**
 * Comments page, Instagram tab (live build): the real comments NADIA synced from the connected accounts, with AI labels.
 * NADIA only reads Instagram comments, so replying, triage and "convert to lead" are not offered here.
 */
export function LiveInstagramComments() {
  const t = useT();
  useDocumentTitle(t('Comments'));
  const live = useLiveConnections();
  const [search, setSearch] = useState('');
  const [mediaId, setMediaId] = useState('');
  const [sentiment, setSentiment] = useState<SentimentFilter>('all');
  const [limit, setLimit] = useState(PAGE);
  const q = useDebounced(search.trim());
  useEffect(() => setLimit(PAGE), [q, mediaId, sentiment]);

  const key = `comments:live:${q}:${mediaId}:${sentiment}:${limit}`;
  const list = useQuery(key, () => instagramService.liveComments({ q: q || undefined, mediaId: mediaId || undefined, sentiment: sentiment === 'all' ? undefined : sentiment, limit }), {
    enabled: !live.loading && live.connections.length > 0,
    isEmpty: () => false,
  });
  const data = list.data;
  const filtered = !!(q || mediaId || sentiment !== 'all');

  const header = (
    <LiveHero
      icon="forum"
      eyebrow={<LivePill />}
      title={t('Instagram comments')}
      description={t('Real comments on your posts and Reels, synced from Instagram. AI can label them so the important ones stand out.')}
      actions={
        <>
          <Button icon="refresh" onClick={list.refetch} loading={list.isFetching} className="!bg-white/15 !border-white/30 !text-white hover:!bg-white/25">
            {t('Refresh')}
          </Button>
          <LinkButton to="/leads" variant="primary" iconRight="arrow_forward">
            {t('View leads')}
          </LinkButton>
        </>
      }
    >
      {data?.lastSyncedAt && <p className="mt-2 text-[0.75rem] text-white/75">{t('Last synced {time}', { time: formatDateTime(data.lastSyncedAt) })}</p>}
    </LiveHero>
  );

  if (live.loading) {
    return (
      <div className="space-y-6">
        {header}
        <Skeleton className="h-28" />
        <Skeleton className="h-80" />
      </div>
    );
  }
  if (live.connections.length === 0) {
    return (
      <div className="space-y-6">
        {header}
        <LiveConnectEmpty enabled={live.enabled} what={t('comments')} />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {header}

      {data && !data.commentsPermission && (
        <Notice tone="warning" icon="key" title={t('Comments permission not given')}>
          {t('Reconnect Instagram in Accounts and allow comments, so NADIA can read them.')}
        </Notice>
      )}

      {list.status === 'loading' && !data ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-28" />
          ))}
        </div>
      ) : data ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <KpiCard label={msg('Comments')} value={formatNumber(data.stats.total)} icon="forum" tone="igPink" footnote={t('On {count} posts', { count: formatNumber(data.stats.posts) })} />
          <KpiCard label={msg('Last 7 days')} value={formatNumber(data.stats.last7Days)} icon="schedule" tone="igOrange" footnote={t('{count} replies in threads', { count: formatNumber(data.stats.replies) })} />
          <KpiCard label={msg('Possible leads')} value={formatNumber(data.stats.leadSignals)} icon="local_fire_department" tone="gold" footnote={t('Marked by AI or by you')} />
          <SentimentBar stats={data.stats} />
        </div>
      ) : null}

      <div className="bg-surface-card border border-border-strong rounded-xl shadow-card">
        <div className="p-4 border-b border-border-strong flex flex-col gap-3">
          <CommentAiRow source="instagram" invalidate={['comments:live']} />
          <div className="flex flex-col lg:flex-row lg:items-center gap-3">
            <SearchInput
              containerClassName="flex-1 min-w-[12rem]"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t('Search comments, names or captions…')}
              aria-label={t('Search comments')}
            />
            <Select value={mediaId} onChange={(e) => setMediaId(e.target.value)} aria-label={t('Post')} className="lg:w-64">
              <option value="">{t('All posts')}</option>
              {(data?.posts ?? []).map((p) => (
                <option key={p.mediaId} value={p.mediaId}>
                  {`${(p.caption || t('No caption')).slice(0, 48)} (${p.comments})`}
                </option>
              ))}
            </Select>
            <SegmentedControl<SentimentFilter>
              ariaLabel={t('Sentiment')}
              value={sentiment}
              onChange={setSentiment}
              options={[
                { value: 'all', label: t('All') },
                { value: 'positive', label: t('Positive') },
                { value: 'neutral', label: t('Neutral') },
                { value: 'negative', label: t('Negative') },
              ]}
            />
          </div>
        </div>

        {list.error ? (
          <ErrorState title={t('Could not load comments')} error={list.error} onRetry={list.refetch} className="m-4" />
        ) : !data ? (
          <div className="p-4 space-y-3">
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-16" />
            ))}
          </div>
        ) : data.items.length === 0 ? (
          <LiveEmpty
            icon={filtered ? 'filter_alt_off' : 'chat_bubble'}
            title={filtered ? t('No comments match') : t('No comments yet')}
            description={filtered ? t('Try another search, post or sentiment.') : t('Comments on your posts appear here after the next sync.')}
            className="m-4 shadow-none"
            action={
              filtered ? (
                <Button
                  icon="restart_alt"
                  onClick={() => {
                    setSearch('');
                    setMediaId('');
                    setSentiment('all');
                  }}
                >
                  {t('Clear filters')}
                </Button>
              ) : undefined
            }
          />
        ) : (
          <>
            <ul className="divide-y divide-border-subtle" aria-label={t('Instagram comments')}>
              {data.items.map((c) => (
                <CommentRow key={c.id} c={c} />
              ))}
            </ul>
            <div className="p-4 border-t border-border-strong flex items-center justify-between gap-3 text-body-sm text-text-secondary">
              <span>{t('Showing {shown} of {total}', { shown: formatNumber(data.items.length), total: formatNumber(data.total) })}</span>
              {data.items.length < data.total && (
                <Button icon="expand_more" onClick={() => setLimit((l) => Math.min(l + PAGE, 200))} loading={list.isFetching} disabled={limit >= 200}>
                  {t('Show more')}
                </Button>
              )}
            </div>
          </>
        )}
      </div>

      <Notice tone="info" icon="info" title={t('Reading only')}>
        {t('NADIA reads your Instagram comments but cannot reply, hide or delete them yet. Reply on Instagram with "Open on Instagram". To follow up a possible lead, add it on the Leads page.')}
      </Notice>
    </div>
  );
}
