import { useEffect, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Link } from 'react-router-dom';
import { Pagination } from '@/components/tables/DataTable';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { SearchInput, SegmentedControl, Select } from '@/components/ui/Controls';
import { Avatar } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { CommentAiRow } from '@/features/comments/CommentAiRow';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import { syncedQueryString, syncedService } from '@/services/synced';
import type { SyncedComment, SyncedCommentsQuery } from '@/types/synced';
import { useDebounced } from './LiveContentLibrary';
import { PlatformChip, SyncedEmpty, SyncStatusLine, formatSyncTime, syncedEmptyKind } from './syncedMeta';

type Platform = 'all' | 'instagram' | 'facebook';

const sentimentMeta: Record<string, { label: string; tone: 'active' | 'neutral' | 'error'; icon: string }> = {
  positive: { label: msg('Positive'), tone: 'active', icon: 'sentiment_satisfied' },
  neutral: { label: msg('Neutral'), tone: 'neutral', icon: 'sentiment_neutral' },
  negative: { label: msg('Negative'), tone: 'error', icon: 'sentiment_dissatisfied' },
};

/** AI labels of a comment: sentiment, possible lead and topic, or "Not labelled yet". The Page's own Facebook replies get none. */
function AiLabels({ c }: { c: SyncedComment }) {
  const t = useT();
  if (c.platform === 'facebook' && c.fromAccount) return null;
  if (!c.ai) {
    return (
      <Badge tone="neutral" icon="auto_awesome">
        {t('Not labelled yet')}
      </Badge>
    );
  }
  const sentiment = sentimentMeta[c.ai.sentiment];
  return (
    <>
      {sentiment && (
        <Badge tone={sentiment.tone} icon={sentiment.icon}>
          {t(sentiment.label)}
        </Badge>
      )}
      {c.ai.leadSignal && (
        <Badge tone="amber" icon="local_fire_department">
          {t('Possible lead')}
        </Badge>
      )}
      {c.ai.intent && <Badge tone="ai">{c.ai.intent.replace(/_/g, ' ')}</Badge>}
    </>
  );
}
type Visibility = 'any' | 'hidden' | 'visible';
type Thread = NonNullable<SyncedCommentsQuery['thread']>;

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

/** P1-4: reply / hide / delete for an Instagram comment (Editor and above). Nothing changes here until Meta confirms. */
function InstagramCommentActions({ c }: { c: SyncedComment }) {
  const t = useT();
  const toast = useToast();
  const [replying, setReplying] = useState(false);
  const [text, setText] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const opts = (title: string) => ({
    invalidate: ['synced:comments'],
    onSuccess: () => toast({ tone: 'success' as const, title }),
    onError: (e: Error) => toast({ tone: 'error' as const, title: t('Instagram did not accept the change'), description: e.message }),
  });
  const reply = useMutation((message: string) => syncedService.replyInstagram(c.id, message), {
    ...opts(t('Reply sent')),
    onSuccess: () => (setReplying(false), setText(''), toast({ tone: 'success', title: t('Reply sent') })),
  });
  const hide = useMutation((hidden: boolean) => syncedService.hideInstagram(c.id, hidden), opts(c.hidden ? t('Comment shown again') : t('Comment hidden')));
  const del = useMutation(() => syncedService.deleteInstagram(c.id), {
    invalidate: ['synced:comments'],
    onSuccess: () => (setConfirmDelete(false), toast({ tone: 'success', title: t('Comment deleted') })),
    onError: (e: Error) => (setConfirmDelete(false), toast({ tone: 'error', title: t('Instagram did not accept the change'), description: e.message })),
  });
  return (
    <div className="space-y-2" data-testid="ig-comment-actions">
      <div className="flex items-center gap-2 flex-wrap">
        {!c.isReply && (
          <Button size="xs" icon="reply" onClick={() => setReplying((v) => !v)}>
            {t('Reply')}
          </Button>
        )}
        <Button size="xs" icon={c.hidden ? 'visibility' : 'visibility_off'} loading={hide.isPending} onClick={() => void hide.mutate(!c.hidden)}>
          {c.hidden ? t('Unhide') : t('Hide')}
        </Button>
        <Button size="xs" variant="ghost" icon="delete" onClick={() => setConfirmDelete(true)}>
          {t('Delete')}
        </Button>
      </div>
      {replying && (
        <div className="space-y-2">
          <textarea aria-label={t('Reply text')} rows={2} maxLength={2200} className={textareaCls} value={text} onChange={(e) => setText(e.target.value)} />
          <Button size="xs" variant="primary" loading={reply.isPending} disabled={!text.trim()} onClick={() => void reply.mutate(text)}>
            {t('Send reply')}
          </Button>
        </div>
      )}
      <Modal
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        icon="delete"
        size="sm"
        title={t('Delete this comment?')}
        footer={
          <>
            <Button onClick={() => setConfirmDelete(false)}>{t('Cancel')}</Button>
            <Button variant="danger" icon="delete" loading={del.isPending} onClick={() => void del.mutate()}>
              {t('Yes, delete')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">{t('The comment and its replies are removed from Instagram. This cannot be undone.')}</p>
      </Modal>
    </div>
  );
}

function CommentItem({ c }: { c: SyncedComment }) {
  const t = useT();
  const { can } = useAuth();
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
          <AiLabels c={c} />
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
        {c.platform === 'instagram' && !c.fromAccount && can('write') && <InstagramCommentActions c={c} />}
      </div>
    </li>
  );
}

/**
 * Comments of a live workspace (Unit 10, P1-2 slice B): the synced Instagram and Facebook comments in one read-only
 * list, filtered and paged by the server. Instagram comments can be replied to, hidden or deleted (P1-4, Editor and above);
 * Facebook comments keep their actions on the Facebook page. No AI summary here.
 */
export function LiveComments({ platform, onPlatform, postId, onClearPost }: { platform: Platform; onPlatform: (p: Platform) => void; postId?: string; onClearPost?: () => void }) {
  const t = useT();
  const { can } = useAuth();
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
      {can('write') && <CommentAiRow source={platform === 'facebook' ? 'facebook' : 'instagram'} invalidate={['synced:comments']} />}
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
