import { useMemo } from 'react';
import { useParams } from 'react-router-dom';
import { PageHeader } from '@/components/layout/PageHeader';
import { TableShell, Td, Th, Tr } from '@/components/tables/DataTable';
import { LinkButton } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback } from '@/components/ui/Misc';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { NotFoundError } from '@/lib/api/source';
import { syncedService } from '@/services/synced';
import type { MetricObservation, SyncedContentDetail, SyncedMetricKey } from '@/types/synced';
import { FormatBadge, MetricValue, PlatformChip, SyncedSourceNote, FacebookMetricNote, SyncStatusLine, formatSyncTime } from './syncedMeta';

const METRIC_ORDER: SyncedMetricKey[] = ['likes', 'comments', 'shares', 'saves', 'reach', 'views', 'impressions', 'totalInteractions'];
const HISTORY_ORDER = ['views', 'reach', 'shares', 'saves', 'total_interactions'];

function useMetricLabels(): Record<string, string> {
  const t = useT();
  return {
    likes: t('Likes'),
    comments: t('Comments'),
    shares: t('Shares'),
    saves: t('Saves'),
    reach: t('Reach'),
    views: t('Views (Instagram)'),
    impressions: t('Views / impressions (Facebook)'),
    totalInteractions: t('Total interactions'),
    total_interactions: t('Total interactions'),
  };
}

function History({ history }: { history: MetricObservation[] }) {
  const t = useT();
  const labels = useMetricLabels();
  const rows = useMemo(() => {
    const byTime = new Map<string, Record<string, MetricObservation>>();
    for (const h of history) {
      const row = byTime.get(h.capturedAt) ?? {};
      row[h.metric] = h;
      byTime.set(h.capturedAt, row);
    }
    return [...byTime.entries()].sort(([a], [b]) => (a < b ? 1 : -1)); // newest first
  }, [history]);
  if (rows.length === 0)
    return <EmptyState icon="history" title={t('No insight snapshots yet')} description={t('They show up after a sync fetches this post’s insights.')} />;
  return (
    <TableShell>
      <thead>
        <tr>
          <Th>{t('Synced at')}</Th>
          {HISTORY_ORDER.map((m) => (
            <Th key={m} align="right">
              {labels[m]}
            </Th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map(([at, row]) => (
          <Tr key={at}>
            <Td className="whitespace-nowrap">{formatSyncTime(at)}</Td>
            {HISTORY_ORDER.map((m) => (
              <Td key={m} align="right">
                <MetricValue metric={row[m] ? { value: row[m].value, status: row[m].status, capturedAt: at } : undefined} />
              </Td>
            ))}
          </Tr>
        ))}
      </tbody>
    </TableShell>
  );
}

function DetailView({ data }: { data: SyncedContentDetail }) {
  const t = useT();
  const labels = useMetricLabels();
  const { item } = data;
  return (
    <div className="space-y-6" data-testid="live-content-detail">
      <PageHeader
        breadcrumbs={[{ label: t('Content'), to: '/content' }, { label: t('Post details') }]}
        title={<span className="line-clamp-2">{item.caption || t('Post without text')}</span>}
        titleAddon={<FormatBadge format={item.format} />}
        description={
          <span className="inline-flex flex-wrap items-center gap-3">
            <PlatformChip platform={item.platform} name={item.accountName} />
            <span>{t('Posted {time}', { time: formatSyncTime(item.postedAt) })}</span>
          </span>
        }
        actions={
          item.permalink ? (
            <a href={item.permalink} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-[0.8125rem] font-semibold text-text-primary hover:underline">
              {item.platform === 'facebook' ? t('Open on Facebook') : t('Open on Instagram')}
              <Icon name="open_in_new" className="text-[1rem]" />
            </a>
          ) : undefined
        }
      />
      <SyncStatusLine sources={data.sources.filter((s) => s.id === item.accountId)} lastSyncedAt={item.syncedAt} />

      <section className="grid grid-cols-12 gap-5">
        <Card className="col-span-12 lg:col-span-4 p-4">
          <ImageWithFallback src={item.thumbnailUrl ?? undefined} alt={item.caption ?? ''} className="w-full aspect-square rounded-lg object-cover" />
          <p className="mt-3 text-body-sm text-text-secondary whitespace-pre-line break-words">{item.caption}</p>
        </Card>
        <div className="col-span-12 lg:col-span-8 grid grid-cols-2 md:grid-cols-4 gap-4 content-start">
          {METRIC_ORDER.map((key) => (
            <Card key={key} className="p-4" data-testid={`synced-metric-${key}`}>
              <p className="text-[0.75rem] text-text-tertiary">{labels[key]}</p>
              <p className="mt-1 text-[1.375rem] font-semibold text-text-primary">
                <MetricValue metric={item.metrics[key]} />
              </p>
            </Card>
          ))}
          {item.platform === 'facebook' ? (
            <div className="col-span-2 md:col-span-4">
              <FacebookMetricNote />
            </div>
          ) : null}
          <Card className="p-4 col-span-2 md:col-span-4 flex items-center justify-between gap-3">
            <p className="text-body-sm text-text-secondary">{t('{count} synced comments stored for this post', { count: data.storedComments })}</p>
            <LinkButton to={`/comments?postId=${encodeURIComponent(item.id)}`} icon="forum">
              {t('View comments')}
            </LinkButton>
          </Card>
        </div>
      </section>

      <Card className="overflow-hidden">
        <CardHeader
          title={t('Insight history')}
          subtitle={data.historyAvailable ? t('Each row is one sync. Values are lifetime totals as Meta reported them then.') : t('Facebook posts keep only the latest synced values.')}
          className="p-4"
        />
        {data.historyAvailable ? <History history={data.history} /> : null}
      </Card>
      <SyncedSourceNote />
    </div>
  );
}

/** Post details in a live workspace (Unit 10): one synced Instagram media or Facebook post. */
export function LiveContentDetail() {
  const t = useT();
  const { contentId = '' } = useParams();
  const query = useQuery(`synced:content-item:${contentId}`, () => syncedService.contentItem(contentId), { isEmpty: () => false });
  useDocumentTitle(t('Post details'));
  return (
    <QueryState
      query={query}
      loading={<Skeleton className="h-96" />}
      error={(err, retry) =>
        err instanceof NotFoundError ? (
          <EmptyState
            icon="search_off"
            title={t('Post not found')}
            description={t('This post is not in your workspace.')}
            action={
              <LinkButton to="/content" variant="primary" icon="arrow_back">
                {t('Back to Content')}
              </LinkButton>
            }
          />
        ) : (
          <ErrorState title={t('Could not load this post')} error={err} onRetry={retry} />
        )
      }
    >
      {(data) => <DetailView data={data} />}
    </QueryState>
  );
}
