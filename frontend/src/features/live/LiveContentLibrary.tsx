import { useMemo, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { SearchInput, SegmentedControl, Select } from '@/components/ui/Controls';
import { Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import { instagramService } from '@/services/instagram';
import type { InstagramConnection, InstagramMedia } from '@/types/instagram';
import { LiveConnectEmpty, LiveEmpty, LiveHero, LiveMediaCard, LivePill, isReel, mediaMetric, useLiveConnections } from './LiveCommon';
import { LiveGrowthCard, LiveKpiStrip, LiveTopPosts } from './LiveInstagramOverview';

type KindFilter = 'all' | 'reels' | 'photos' | 'carousels';
type SortKey = 'newest' | 'views' | 'reach' | 'likes' | 'comments';

const SORTS: Array<{ value: SortKey; label: string }> = [
  { value: 'newest', label: msg('Newest first') },
  { value: 'views', label: msg('Most views') },
  { value: 'reach', label: msg('Most people reached') },
  { value: 'likes', label: msg('Most likes') },
  { value: 'comments', label: msg('Most comments') },
];

function kindOf(m: InstagramMedia): Exclude<KindFilter, 'all'> {
  if (isReel(m)) return 'reels';
  if (m.mediaType === 'CAROUSEL_ALBUM') return 'carousels';
  return 'photos';
}

function AllPosts({ connection }: { connection: InstagramConnection }) {
  const t = useT();
  const media = useQuery(`instagram:media:${connection.id}`, () => instagramService.media(connection.id), { isEmpty: () => false });
  const [kind, setKind] = useState<KindFilter>('all');
  const [sort, setSort] = useState<SortKey>('newest');
  const [search, setSearch] = useState('');

  const all = useMemo(() => (media.data ?? []).filter((m) => !m.removed), [media.data]);
  const counts = useMemo(() => {
    const c = { all: all.length, reels: 0, photos: 0, carousels: 0 };
    all.forEach((m) => (c[kindOf(m)] += 1));
    return c;
  }, [all]);
  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const rows = all.filter((m) => (kind === 'all' || kindOf(m) === kind) && (!needle || (m.caption ?? '').toLowerCase().includes(needle)));
    return rows.sort((a, b) =>
      sort === 'newest' ? (b.postedAt ?? '').localeCompare(a.postedAt ?? '') : (mediaMetric(b, sort) ?? -1) - (mediaMetric(a, sort) ?? -1),
    );
  }, [all, kind, sort, search]);

  return (
    <section className="bg-surface-card border border-border-strong rounded-xl shadow-card p-5" aria-label={t('All posts')}>
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 mb-4">
        <div>
          <h2 className="font-heading text-[1.0625rem] font-semibold text-text-primary">{t('All posts')}</h2>
          <p className="text-body-sm text-text-secondary">{t('Every post and Reel NADIA synced from @{username}.', { username: connection.username })}</p>
        </div>
        <div className="flex flex-col sm:flex-row gap-2 sm:items-center">
          <SearchInput containerClassName="sm:w-56" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t('Search captions…')} aria-label={t('Search captions')} />
          <Select value={sort} onChange={(e) => setSort(e.target.value as SortKey)} aria-label={t('Sort posts')}>
            {SORTS.map((s) => (
              <option key={s.value} value={s.value}>
                {t(s.label)}
              </option>
            ))}
          </Select>
        </div>
      </div>
      <SegmentedControl<KindFilter>
        ariaLabel={t('Post type')}
        value={kind}
        onChange={setKind}
        className="mb-4"
        options={[
          { value: 'all', label: t('All'), count: counts.all },
          { value: 'reels', label: t('Reels'), count: counts.reels },
          { value: 'photos', label: t('Photos'), count: counts.photos },
          { value: 'carousels', label: t('Carousels'), count: counts.carousels },
        ]}
      />
      {media.status === 'loading' ? (
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 gap-4">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="aspect-[3/4]" />
          ))}
        </div>
      ) : media.error ? (
        <p className="text-body-sm text-error">{t('Could not load posts: {error}', { error: media.error.message })}</p>
      ) : all.length === 0 ? (
        <LiveEmpty icon="photo_library" title={t('No posts synced yet')} description={t('Run a sync from Accounts. Posts appear here with their latest numbers.')} className="shadow-none" />
      ) : visible.length === 0 ? (
        <LiveEmpty
          icon="filter_alt_off"
          title={t('No posts match')}
          description={t('Try another search or type.')}
          className="shadow-none"
          action={
            <Button
              icon="restart_alt"
              onClick={() => {
                setKind('all');
                setSearch('');
              }}
            >
              {t('Clear filters')}
            </Button>
          }
        />
      ) : (
        <>
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 gap-4">
            {visible.map((m) => (
              <LiveMediaCard key={m.id} media={m} connectionId={connection.id} />
            ))}
          </div>
          <p className="mt-3 text-[0.75rem] text-text-tertiary">
            {t('Showing {shown} of {total} posts. A dash means Instagram did not return that number.', { shown: formatNumber(visible.length), total: formatNumber(all.length) })}
          </p>
        </>
      )}
    </section>
  );
}

/** Content page (live build): KPIs, growth, best posts and every synced post of the connected Instagram account. */
export function LiveContentLibrary() {
  const t = useT();
  useDocumentTitle(t('Content'));
  const live = useLiveConnections();
  const [pickedId, setPickedId] = useState<string | null>(null);
  const connection = live.connections.find((c) => c.id === pickedId) ?? live.primary;

  return (
    <div className="space-y-6">
      <LiveHero
        icon="photo_library"
        eyebrow={<LivePill />}
        title={t('Content')}
        description={t('See how each post and Reel is doing, with the numbers Instagram returned at the last sync.')}
        actions={
          live.connections.length > 1 ? (
            <Select value={connection?.id ?? ''} onChange={(e) => setPickedId(e.target.value)} aria-label={t('Instagram account')} className="!bg-white/15 !border-white/30 !text-white">
              {live.connections.map((c) => (
                <option key={c.id} value={c.id} className="text-slate-900">
                  @{c.username}
                </option>
              ))}
            </Select>
          ) : connection ? (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 border border-white/25 px-3 py-1 text-label-md font-semibold">@{connection.username}</span>
          ) : undefined
        }
      />

      {live.loading ? (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
            {Array.from({ length: 5 }, (_, i) => (
              <Skeleton key={i} className="h-28" />
            ))}
          </div>
          <Skeleton className="h-72" />
        </>
      ) : !connection ? (
        <LiveConnectEmpty enabled={live.enabled} what={t('your posts and Reels')} />
      ) : (
        <>
          <LiveKpiStrip connection={connection} />
          <LiveGrowthCard connection={connection} />
          <LiveTopPosts connection={connection} />
          <AllPosts connection={connection} />
        </>
      )}
    </div>
  );
}
