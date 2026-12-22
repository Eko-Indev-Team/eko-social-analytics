import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Pagination } from '@/components/tables/DataTable';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { SearchInput, SegmentedControl, Select } from '@/components/ui/Controls';
import { Avatar } from '@/components/ui/Misc';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import { syncedQueryString, syncedService } from '@/services/synced';
import type { SyncedComment, SyncedCommentsQuery } from '@/types/synced';
import { useDebounced } from './LiveContentLibrary';
import { PlatformChip, SyncedEmpty, SyncStatusLine, formatSyncTime, syncedEmptyKind } from './syncedMeta';

type Platform = 'all' | 'instagram' | 'facebook';
type Visibility = 'any' | 'hidden' | 'visible';
type Thread = NonNullable<SyncedCommentsQuery['thread']>;

function CommentItem({ c }: { c: SyncedComment }) {
  const t = useT();
  const author = c.author ?? (c.platform === 'facebook' ? t('Facebook user') : t('Instagram user'));
  return (
    <li className="p-4 flex gap-3" data-testid="synced-comment" data-platform={c.platform}>
      <Avatar name={author} size="md" />
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-semibold text-text-primary text-body-sm">{author}</span>
          <PlatformChip platform={c.platform} name={c.accountName} />
          <span className="text-[0.6875rem] text-text-tertiary">{formatSyncTime(c.commentedAt)}</span>
          {c.fromAccount && (
            <Badge tone="scheduled" icon="flag">
              {t('Your account')}
            </Badge>
          )}
          {c.isReply && <Badge tone="neutral">{t('Reply')}</Badge>}
          {c.hidden === true && (
            <Badge tone="amber" icon="visibility_off">
              {t('Hidden')}
            </Badge>
          )}
        </div>
        <p className="text-body-sm text-text-primary whitespace-pre-line break-words">{c.text ?? <span className="text-text-tertiary">{t('No text')}</span>}</p>
        <div className="flex items-center gap-3 flex-wrap text-[0.75rem] text-text-tertiary">
          <span>
            {c.likeCount === null ? t('Likes: unavailable') : t('Likes: {count}', { count: formatNumber(c.likeCount) })}
          </span>
          {c.post && (
            <Link to={`/content/${encodeURIComponent(c.post.id)}`} className="truncate max-w-[360px] hover:underline" data-testid="synced-comment-post">
              {t('On: {caption}', { caption: c.post.caption ?? t('Post without text') })}
            </Link>
          )}
        </div>
      </div>
    </li>
  );
}

/**
 * Comments of a live workspace (Unit 10, P1-2 slice B): the synced Instagram and Facebook comments in one read-only
 * list, filtered and paged by the server. No AI summary and no reply / hide / delete here.
 */
export function LiveComments({ platform, onPlatform, postId, onClearPost }: { platform: Platform; onPlatform: (p: Platform) => void; postId?: string; onClearPost?: () => void }) {
  const t = useT();
  useDocumentTitle(t('Comments'));
  const [visibility, setVisibility] = useState<Visibility>('any');
  const [thread, setThread] = useState<Thread>('all');
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim());
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  useEffect(() => setPage(1), [platform, visibility, thread, q, postId, pageSize]);

  const query: SyncedCommentsQuery = {
    platform,
    postId,
    hidden: visibility === 'any' ? undefined : visibility === 'hidden',
    thread,
    q: q || undefined,
    page,
    pageSize,
  };
  const listQ = useQuery(`synced:comments${syncedQueryString(query)}`, () => syncedService.comments(query), { isEmpty: () => false });
  const data = listQ.data;
  const filtered = platform !== 'all' || visibility !== 'any' || thread !== 'all' || !!q || !!postId;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / data.pageSize)) : 1;
  const start = data && data.total ? (data.page - 1) * data.pageSize + 1 : 0;
  const reset = () => {
    onPlatform('all');
    setVisibility('any');
    setThread('all');
    setSearch('');
    onClearPost?.();
  };

  return (
    <div className="space-y-5" data-testid="live-comments">
      {data && <SyncStatusLine sources={data.sources} lastSyncedAt={data.lastSyncedAt} />}
      {postId && (
        <div className="flex items-center gap-2 text-[0.8125rem] text-text-secondary" data-testid="synced-comments-post-filter">
          <span>{t('Showing the comments of one post.')}</span>
          {onClearPost && (
            <Button size="xs" icon="close" onClick={onClearPost}>
              {t('Show all comments')}
            </Button>
          )}
        </div>
      )}
      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 p-4 border-b border-border-strong">
          <SegmentedControl<Platform>
            ariaLabel={t('Platform')}
            value={platform}
            onChange={onPlatform}
            options={[
              { value: 'all', label: t('All'), count: data?.counts.all },
              { value: 'instagram', label: t('Instagram'), count: data?.counts.instagram },
              { value: 'facebook', label: t('Facebook'), count: data?.counts.facebook },
            ]}
          />
          <Select aria-label={t('Thread')} value={thread} onChange={(e) => setThread(e.target.value as Thread)} className="h-8 w-auto">
            <option value="all">{t('Comments and replies')}</option>
            <option value="top">{t('Top-level comments')}</option>
            <option value="replies">{t('Replies only')}</option>
          </Select>
          <Select aria-label={t('Visibility')} value={visibility} onChange={(e) => setVisibility(e.target.value as Visibility)} className="h-8 w-auto">
            <option value="any">{t('Hidden and visible')}</option>
            <option value="visible">{t('Visible only')}</option>
            <option value="hidden">{t('Hidden only')}</option>
          </Select>
          <SearchInput
            containerClassName="flex-1 min-w-[200px]"
            placeholder={t('Search comments or authors')}
            aria-label={t('Search comments or authors')}
            value={search}
            maxLength={100}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        {listQ.status === 'loading' || (!data && listQ.status !== 'error') ? (
          <div className="p-4 space-y-3" role="status" aria-label={t('Loading comments')}>
            {Array.from({ length: 4 }, (_, i) => (
              <Skeleton key={i} className="h-16" />
            ))}
          </div>
        ) : listQ.status === 'error' ? (
          <div className="p-4">
            <ErrorState title={t('Could not load your synced comments')} error={listQ.error} onRetry={listQ.refetch} />
          </div>
        ) : data && data.items.length === 0 ? (
          <div className="p-4">
            <SyncedEmpty kind={syncedEmptyKind(data.sources, filtered)} lastSyncedAt={data.lastSyncedAt} title={t('Comments')} onReset={reset} />
          </div>
        ) : data ? (
          <>
            <ul className="divide-y divide-border-subtle" aria-label={t('Synced comments')}>
              {data.items.map((c) => (
                <CommentItem key={`${c.platform}:${c.id}`} c={c} />
              ))}
            </ul>
            <Pagination
              page={data.page}
              pageCount={pageCount}
              onPage={setPage}
              rangeStart={start}
              rangeEnd={start ? start + data.items.length - 1 : 0}
              total={data.total}
              pageSize={pageSize}
              onPageSize={setPageSize}
              pageSizes={[10, 25, 50]}
            />
          </>
        ) : null}
      </Card>
      <p className="text-[0.75rem] text-text-tertiary">
        {t('Comments as the last sync stored them. To reply to, hide or delete Facebook comments, use the Facebook tab.')}
      </p>
    </div>
  );
}
