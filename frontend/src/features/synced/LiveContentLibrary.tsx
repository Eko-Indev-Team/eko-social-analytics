import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { PageHeader } from '@/components/layout/PageHeader';
import { Pagination, TableShell, Td, Th, Tr } from '@/components/tables/DataTable';
import { Card } from '@/components/ui/Card';
import { SearchInput, SegmentedControl, Select } from '@/components/ui/Controls';
import { ImageWithFallback } from '@/components/ui/Misc';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { syncedQueryString, syncedService } from '@/services/synced';
import type { ContentSort, SyncedContentQuery } from '@/types/synced';
import { FormatBadge, MetricValue, PlatformChip, SyncedEmpty, SyncedSourceNote, FacebookMetricNote, SyncStatusLine, formatSyncTime, syncedEmptyKind } from './syncedMeta';

const PAGE_SIZES = [12, 24, 48];
type Platform = 'all' | 'instagram' | 'facebook';
type Format = NonNullable<SyncedContentQuery['format']> | '';

export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

/**
 * Content library of a live workspace (Unit 10, P1-2 slice A): the synced Instagram media and Facebook posts, with
 * filters, counts, sorting and paging done by the server. Only reported numbers are shown; a missing one says so.
 */
export function LiveContentLibrary() {
  const t = useT();
  useDocumentTitle(t('Content'));
  const navigate = useNavigate();
  const [platform, setPlatform] = useState<Platform>('all');
  const [format, setFormat] = useState<Format>('');
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim());
  const [sort, setSort] = useState<{ key: ContentSort; direction: 'asc' | 'desc' }>({ key: 'postedAt', direction: 'desc' });
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(24);

  const query: SyncedContentQuery = { platform, format: format || undefined, q: q || undefined, sort: sort.key, direction: sort.direction, page, pageSize };
  const key = `synced:content${syncedQueryString(query)}`;
  const contentQ = useQuery(key, () => syncedService.content(query), { isEmpty: () => false });
  const data = contentQ.data;
  const filtered = platform !== 'all' || !!format || !!q;

  useEffect(() => setPage(1), [platform, format, q, sort.key, sort.direction, pageSize]);

  const onSort = (k: ContentSort) =>
    setSort((prev) => (prev.key === k ? { key: k, direction: prev.direction === 'desc' ? 'asc' : 'desc' } : { key: k, direction: 'desc' }));
  const reset = () => {
    setPlatform('all');
    setFormat('');
    setSearch('');
  };

  const pageCount = data ? Math.max(1, Math.ceil(data.total / data.pageSize)) : 1;
  const start = data && data.total ? (data.page - 1) * data.pageSize + 1 : 0;

  return (
    <div className="space-y-6" data-testid="live-content-library">
      <PageHeader title={t('Content')} description={t('Your synced Instagram and Facebook posts, with the numbers Meta reported.')} />
      {data && <SyncStatusLine sources={data.sources} lastSyncedAt={data.lastSyncedAt} />}

      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 p-4 border-b border-border-strong">
          <SegmentedControl<Platform>
            ariaLabel={t('Platform')}
            value={platform}
            onChange={setPlatform}
            options={[
              { value: 'all', label: t('All'), count: data?.counts.all },
              { value: 'instagram', label: t('Instagram'), count: data?.counts.instagram },
              { value: 'facebook', label: t('Facebook'), count: data?.counts.facebook },
            ]}
          />
          <Select aria-label={t('Format')} value={format} onChange={(e) => setFormat(e.target.value as Format)} className="h-8 w-auto">
            <option value="">{t('All formats')}</option>
            <option value="reel">{t('Reel')}</option>
            <option value="image">{t('Image')}</option>
            <option value="video">{t('Video')}</option>
            <option value="carousel">{t('Carousel')}</option>
            <option value="story">{t('Story')}</option>
            <option value="post">{t('Facebook post')}</option>
          </Select>
          <SearchInput
            containerClassName="flex-1 min-w-[200px]"
            placeholder={t('Search captions')}
            aria-label={t('Search captions')}
            value={search}
            maxLength={100}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        {contentQ.status === 'loading' || (!data && contentQ.status !== 'error') ? (
          <div className="p-4 space-y-3" role="status" aria-label={t('Loading content')}>
            {Array.from({ length: 5 }, (_, i) => (
              <Skeleton key={i} className="h-14" />
            ))}
          </div>
        ) : contentQ.status === 'error' ? (
          <div className="p-4">
            <ErrorState title={t('Could not load your synced content')} error={contentQ.error} onRetry={contentQ.refetch} />
          </div>
        ) : data && data.items.length === 0 ? (
          <div className="p-4">
            <SyncedEmpty kind={syncedEmptyKind(data.sources, filtered)} lastSyncedAt={data.lastSyncedAt} title={t('Content')} onReset={reset} />
          </div>
        ) : data ? (
          <>
            <TableShell>
              <thead>
                <tr>
                  <Th>{t('Post')}</Th>
                  <Th>{t('Account')}</Th>
                  <Th<ContentSort> sortKey="postedAt" sort={sort} onSort={onSort}>
                    {t('Posted')}
                  </Th>
                  <Th<ContentSort> sortKey="likes" sort={sort} onSort={onSort} align="right">
                    {t('Likes')}
                  </Th>
                  <Th<ContentSort> sortKey="comments" sort={sort} onSort={onSort} align="right">
                    {t('Comments')}
                  </Th>
                  <Th<ContentSort> sortKey="shares" sort={sort} onSort={onSort} align="right">
                    {t('Shares')}
                  </Th>
                  <Th<ContentSort> sortKey="reach" sort={sort} onSort={onSort} align="right">
                    {t('Reach')}
                  </Th>
                  <Th align="right">{t('Views (Instagram)')}</Th>
                  <Th align="right">{t('Views / impressions (Facebook)')}</Th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => (
                  <Tr key={item.id} onClick={() => navigate(`/content/${encodeURIComponent(item.id)}`)} label={item.caption ?? t('Post without text')}>
                    <Td>
                      <div className="flex items-center gap-3 max-w-[340px]">
                        <ImageWithFallback src={item.thumbnailUrl ?? undefined} alt="" className="w-10 h-10 rounded-lg object-cover shrink-0" />
                        <div className="min-w-0">
                          <p className="truncate text-text-primary font-medium" data-testid="synced-content-caption">
                            {item.caption || <span className="text-text-tertiary">{t('Post without text')}</span>}
                          </p>
                          <FormatBadge format={item.format} />
                        </div>
                      </div>
                    </Td>
                    <Td>
                      <PlatformChip platform={item.platform} name={item.accountName} />
                    </Td>
                    <Td className="whitespace-nowrap">{formatSyncTime(item.postedAt)}</Td>
                    <Td align="right">
                      <MetricValue metric={item.metrics.likes} />
                    </Td>
                    <Td align="right">
                      <MetricValue metric={item.metrics.comments} />
                    </Td>
                    <Td align="right">
                      <MetricValue metric={item.metrics.shares} />
                    </Td>
                    <Td align="right">
                      <MetricValue metric={item.metrics.reach} />
                    </Td>
                    <Td align="right">
                      <MetricValue metric={item.metrics.views} />
                    </Td>
                    <Td align="right">
                      <MetricValue metric={item.metrics.impressions} />
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </TableShell>
            <Pagination
              page={data.page}
              pageCount={pageCount}
              onPage={setPage}
              rangeStart={start}
              rangeEnd={start ? start + data.items.length - 1 : 0}
              total={data.total}
              pageSize={pageSize}
              onPageSize={setPageSize}
              pageSizes={PAGE_SIZES}
            />
          </>
        ) : null}
      </Card>
      <SyncedSourceNote />
      <FacebookMetricNote />
    </div>
  );
}
