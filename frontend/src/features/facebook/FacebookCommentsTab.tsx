import { useEffect, useId, useRef, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { Pagination } from '@/components/tables/DataTable';
import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Button, LinkButton } from '@/components/ui/Button';
import { SegmentedControl } from '@/components/ui/Controls';
import { Avatar } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { invalidateQueries, useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import { facebookService } from '@/services/facebook';
import type { FacebookComment, FacebookCommentFilter, FacebookPage, FacebookStatus } from '@/types/facebook';
import { FacebookPageGate } from './FacebookStates';
import { FacebookMark, fbMix, formatFbDateTime, refreshOnPageStateError, useFacebookPage } from './facebookMeta';

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

const FILTERS: Array<{ value: FacebookCommentFilter; label: string }> = [
  { value: 'unreplied', label: msg('Needs a reply') },
  { value: 'all', label: msg('All') },
];

type Override = Partial<FacebookComment> | 'deleted';

function CommentRow({
  c,
  canAct,
  busy,
  onReply,
  onHide,
  onDelete,
}: {
  c: FacebookComment;
  canAct: boolean;
  busy: boolean;
  onReply: (text: string) => Promise<boolean>;
  onHide: () => void;
  onDelete: () => void;
}) {
  const t = useT();
  const ids = useId();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const send = async () => {
    if (!text.trim()) return setError(t('Write a reply first.'));
    setError(null);
    const ok = await onReply(text.trim());
    if (ok) {
      setText('');
      setOpen(false);
    }
  };
  const name = c.authorName ?? t('Facebook user');
  return (
    <li className={cn('p-4 flex gap-3', c.isHidden && 'opacity-70')} aria-label={t('Comment by {name}', { name })}>
      <Avatar name={name} size="md" />
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-semibold text-text-primary text-body-sm">{name}</span>
          <span className="text-[0.6875rem] text-text-tertiary">{formatFbDateTime(c.createdTime)}</span>
          {c.fromPage ? (
            <Badge tone="scheduled" icon="flag">
              {t('The Page')}
            </Badge>
          ) : c.repliedByPage ? (
            <Badge tone="active" icon="reply">
              {t('Replied')}
            </Badge>
          ) : (
            <Badge tone="amber" icon="schedule">
              {t('Needs a reply')}
            </Badge>
          )}
          {c.isHidden && (
            <Badge tone="neutral" icon="visibility_off">
              {t('Hidden')}
            </Badge>
          )}
        </div>
        <p className="text-body-sm text-text-primary whitespace-pre-line break-words">{c.message ?? t('(no text)')}</p>
        {c.postMessage &&
          (c.postPermalink ? (
            <a href={c.postPermalink} target="_blank" rel="noopener noreferrer" className="block text-[0.6875rem] text-text-tertiary truncate hover:underline">
              {t('On the post: {text}', { text: c.postMessage })}
            </a>
          ) : (
            <p className="text-[0.6875rem] text-text-tertiary truncate">{t('On the post: {text}', { text: c.postMessage })}</p>
          ))}
        {c.ourReply && (
          <div className="mt-1 pl-3 border-l-2 text-body-sm text-text-secondary" style={{ borderColor: fbMix(55, 'var(--app-border-strong)') }}>
            <span className="text-[0.6875rem] font-semibold text-text-tertiary block">{t('Page reply')}</span>
            {c.ourReply}
          </div>
        )}
        {open && (
          <div className="space-y-2 pt-1">
            <label htmlFor={`${ids}-reply`} className="sr-only">
              {t('Reply to {name}', { name })}
            </label>
            <textarea
              id={`${ids}-reply`}
              rows={3}
              className={textareaCls}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={t('Write a reply as the Page…')}
              autoFocus
            />
            {error && (
              <p role="alert" className="text-[0.75rem] text-error">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button size="xs" onClick={() => (setOpen(false), setError(null))}>
                {t('Cancel')}
              </Button>
              <Button size="xs" variant="primary" icon="send" loading={busy} onClick={() => void send()}>
                {t('Send reply')}
              </Button>
            </div>
          </div>
        )}
        {canAct && !open && (
          <div className="flex items-center gap-1 flex-wrap pt-0.5">
            {!c.fromPage && (
              <Button size="xs" variant="ghost" icon="reply" onClick={() => setOpen(true)}>
                {c.repliedByPage ? t('Reply again') : t('Reply')}
              </Button>
            )}
            <Button size="xs" variant="ghost" icon={c.isHidden ? 'visibility' : 'visibility_off'} onClick={onHide}>
              {c.isHidden ? t('Unhide') : t('Hide')}
            </Button>
            <Button size="xs" variant="ghost" icon="delete" onClick={onDelete}>
              {t('Delete')}
            </Button>
          </div>
        )}
      </div>
    </li>
  );
}

function CommentsList({ page, status }: { page: FacebookPage; status?: FacebookStatus }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const canAct = can('facebook:publish') && status?.canPublish !== false;
  const [filter, setFilter] = useState<FacebookCommentFilter>('unreplied');
  const [pageNo, setPageNo] = useState(1);
  const [overrides, setOverrides] = useState<Record<string, Override>>({});
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [toDelete, setToDelete] = useState<FacebookComment | null>(null);
  const pending = useRef(new Set<string>());
  const q = useQuery(`facebook:comments:${page.id}:${filter}:${pageNo}`, () => facebookService.comments(page.id, filter, pageNo), { isEmpty: () => false });

  // Fresh data from the server replaces optimistic changes, except for actions still in flight.
  useEffect(() => {
    setOverrides((o) => Object.fromEntries(Object.entries(o).filter(([id]) => pending.current.has(id))));
  }, [q.data]);

  const markBusy = (id: string, on: boolean) => {
    if (on) pending.current.add(id);
    else pending.current.delete(id);
    setBusy(new Set(pending.current));
  };

  /** Shows the change at once, runs the request, and puts things back (with an error toast) if it fails. */
  const act = async (c: FacebookComment, change: Override, run: () => Promise<unknown>, failTitle: string): Promise<boolean> => {
    if (pending.current.has(c.id)) return false;
    const before = overrides[c.id];
    markBusy(c.id, true);
    setOverrides((o) => {
      const prev = o[c.id];
      return {
        ...o,
        [c.id]: change === 'deleted' ? 'deleted' : { ...(prev && prev !== 'deleted' ? prev : {}), ...change },
      };
    });
    try {
      await run();
      markBusy(c.id, false);
      invalidateQueries('facebook:comments');
      invalidateQueries('activity');
      return true;
    } catch (e) {
      markBusy(c.id, false);
      refreshOnPageStateError(e);
      setOverrides((o) => {
        const next = { ...o };
        if (before === undefined) delete next[c.id];
        else next[c.id] = before;
        return next;
      });
      toast({
        tone: 'error',
        title: failTitle,
        description: e instanceof Error ? e.message : String(e),
      });
      return false;
    }
  };

  const reply = async (c: FacebookComment, message: string) => {
    const ok = await act(c, { repliedByPage: true, ourReply: message }, () => facebookService.reply(c.id, message), t('Could not send the reply'));
    if (ok)
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: t('Reply sent'),
        description: isDemoMode ? t('Saved in the sample data only. Nothing was posted to Facebook.') : t('Your reply is on Facebook as the Page.'),
      });
    return ok;
  };

  const toggleHidden = async (c: FacebookComment) => {
    const hidden = !c.isHidden;
    const ok = await act(
      c,
      { isHidden: hidden },
      () => facebookService.hide(c.id, hidden),
      hidden ? t('Could not hide the comment') : t('Could not unhide the comment'),
    );
    if (ok)
      toast({
        tone: 'success',
        title: hidden ? t('Comment hidden') : t('Comment visible again'),
        description: hidden ? t('Only the writer and their friends can see it now.') : undefined,
      });
  };

  const remove = async (c: FacebookComment) => {
    const ok = await act(c, 'deleted', () => facebookService.deleteComment(c.id), t('Could not delete the comment'));
    if (ok)
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: t('Comment deleted'),
        description: isDemoMode ? t('Removed from the sample data only.') : undefined,
      });
  };

  return (
    <>
      <section className="bg-surface-card border border-border-strong rounded-xl shadow-card" aria-labelledby="fb-comments-title">
        <div className="p-5 pb-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border-strong">
          <div>
            <h2 id="fb-comments-title" className="font-heading text-[1.0625rem] font-semibold text-text-primary">
              {t('Comments on {name}', { name: page.name })}
            </h2>
            <p className="text-body-sm text-text-secondary">
              {canAct ? t('Reply, hide or delete as the Page.') : t('You can read comments. Editors, Admins and Owners can reply.')}
            </p>
          </div>
          <SegmentedControl
            ariaLabel={t('Show comments')}
            value={filter}
            onChange={(v) => (setFilter(v), setPageNo(1))}
            options={FILTERS.map((f) => ({
              value: f.value,
              label: t(f.label),
            }))}
          />
        </div>
        <QueryState
          query={q}
          loading={<Skeleton className="h-64 m-5" />}
          error={(err, retry) => (
            <div className="p-5">
              <ErrorState title={t('Could not load comments')} error={err} onRetry={retry} />
            </div>
          )}
        >
          {(d) => {
            const rows = d.items
              .filter((c) => overrides[c.id] !== 'deleted')
              .map((c) => (overrides[c.id] ? { ...c, ...(overrides[c.id] as Partial<FacebookComment>) } : c));
            if (rows.length === 0)
              return (
                <div className="p-5">
                  <EmptyState
                    icon="mark_chat_read"
                    title={filter === 'unreplied' ? t('All caught up') : t('No comments yet')}
                    description={filter === 'unreplied' ? t('Every comment has a reply from the Page.') : t('Comments on the Page posts appear here.')}
                    className="py-8"
                  />
                </div>
              );
            const pageCount = Math.max(1, Math.ceil(d.total / d.pageSize));
            return (
              <>
                <ul className="divide-y divide-border-subtle">
                  {rows.map((c) => (
                    <CommentRow
                      key={c.id}
                      c={c}
                      canAct={canAct}
                      busy={busy.has(c.id)}
                      onReply={(text) => reply(c, text)}
                      onHide={() => void toggleHidden(c)}
                      onDelete={() => setToDelete(c)}
                    />
                  ))}
                </ul>
                {d.total > d.pageSize && (
                  <Pagination
                    page={d.page}
                    pageCount={pageCount}
                    onPage={setPageNo}
                    rangeStart={(d.page - 1) * d.pageSize + 1}
                    rangeEnd={Math.min(d.page * d.pageSize, d.total)}
                    total={d.total}
                  />
                )}
              </>
            );
          }}
        </QueryState>
      </section>

      <Modal
        open={!!toDelete}
        onClose={() => setToDelete(null)}
        icon="delete"
        size="sm"
        title={t('Delete this comment?')}
        footer={
          <>
            <Button onClick={() => setToDelete(null)}>{t('Cancel')}</Button>
            <Button
              variant="danger"
              icon="delete"
              onClick={() => {
                const c = toDelete;
                setToDelete(null);
                if (c) void remove(c);
              }}
            >
              {t('Yes, delete')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">
          {t('The comment is removed from Facebook. This cannot be undone. To keep it but stop others seeing it, hide it instead.')}
        </p>
      </Modal>
    </>
  );
}

/** Comments page → Facebook tab: Page comments (needs a reply / all) with reply, hide/unhide and delete. */
export function FacebookCommentsTab() {
  const t = useT();
  const { status, page, state } = useFacebookPage();
  return (
    <div className="pb-12 space-y-6">
      <PageHeader
        title={t('Comments')}
        titleAddon={
          <>
            <FacebookMark size={22} />
            {isDemoMode && <DemoBadge />}
          </>
        }
        description={t('Read and answer what people say on the Eko Facebook Page.')}
        actions={
          state === 'connected' ? (
            <LinkButton to="/facebook" iconRight="arrow_forward">
              {t('Facebook Page')}
            </LinkButton>
          ) : undefined
        }
      />
      <QueryState
        query={status}
        loading={<Skeleton className="h-64" />}
        error={(err, retry) => <ErrorState title={t('Could not load the Facebook status')} error={err} onRetry={retry} />}
      >
        {(s) =>
          state === 'connected' && page ? (
            <CommentsList page={page} status={s} />
          ) : state && state !== 'connected' ? (
            <FacebookPageGate state={state} page={page} status={s} />
          ) : null
        }
      </QueryState>
      {isDemoMode && state === 'connected' && <p className="text-label-sm text-text-tertiary">{t('Sample data, not from Facebook.')}</p>}
    </div>
  );
}
