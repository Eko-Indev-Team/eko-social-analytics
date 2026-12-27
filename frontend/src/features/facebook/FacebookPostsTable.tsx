import { useState } from 'react';
import { Pagination, TableShell, Td, Th, Tr } from '@/components/tables/DataTable';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { CardHeader } from '@/components/ui/Card';
import { Field, SegmentedControl, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { Modal } from '@/components/ui/Overlay';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { formatCompact } from '@/lib/format';
import { facebookService } from '@/services/facebook';
import type { FacebookPage, FacebookPost, FacebookPostFilter } from '@/types/facebook';
import { formatFbDateTime, postStatusMeta, refreshOnPageStateError } from './facebookMeta';

const FILTERS: Array<{ value: FacebookPostFilter; label: string }> = [
  { value: 'all', label: msg('All') },
  { value: 'published', label: msg('Published') },
  { value: 'scheduled', label: msg('Scheduled') },
];

const TYPE_ICON: Record<string, string> = {
  photo: 'image',
  link: 'link',
  video: 'movie',
  status: 'notes',
};

/** Posts on the Page with their numbers, a status filter and delete (with a confirmation). */
const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

export function FacebookPostsTable({ page, canDelete }: { page: FacebookPage; canDelete: boolean }) {
  const t = useT();
  const toast = useToast();
  const [filter, setFilter] = useState<FacebookPostFilter>('all');
  const [pageNo, setPageNo] = useState(1);
  const [toDelete, setToDelete] = useState<FacebookPost | null>(null);
  const [typed, setTyped] = useState('');
  const [toEdit, setToEdit] = useState<FacebookPost | null>(null);
  const [draft, setDraft] = useState('');
  const [refreshing, setRefreshing] = useState<string | null>(null);
  const editExternal = !!toEdit && !isDemoMode && toEdit.createdInNadia === false;
  const external = !!toDelete && !isDemoMode && toDelete.createdInNadia === false;
  const q = useQuery(`facebook:posts:${page.id}:${filter}:${pageNo}`, () => facebookService.posts(page.id, filter, pageNo), {
    isEmpty: (d) => d.items.length === 0,
  });

  const save = useMutation((id: string, message: string) => facebookService.editPost(id, message), {
    invalidate: ['facebook:posts'],
    onSuccess: () => {
      setToEdit(null);
      toast({ tone: isDemoMode ? 'demo' : 'success', title: t('Post updated'), description: isDemoMode ? t('Changed in the sample data only.') : t('Facebook confirmed the new text.') });
    },
    onError: (e) => {
      refreshOnPageStateError(e);
      toast({ tone: 'error', title: t('Could not edit the post'), description: e.message });
    },
  });

  // P2-7: refresh one post's fields, insights and comments from Facebook now (needs facebook:publish, like editing).
  const refresh = useMutation((id: string) => facebookService.syncPost(id), {
    invalidate: ['facebook:posts', 'facebook:summary'],
    onSuccess: () => toast({ tone: 'success', title: t('Post refreshed'), description: t('Its numbers and comments were read from Facebook just now.') }),
    onError: (e) => {
      refreshOnPageStateError(e);
      toast({ tone: 'error', title: t('Could not refresh the post'), description: e.message });
    },
  });

  const del = useMutation((id: string, confirm?: string) => facebookService.deletePost(id, confirm), {
    invalidate: ['facebook:posts', 'facebook:summary'],
    onSuccess: () => {
      setToDelete(null);
      setTyped('');
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: t('Post deleted'),
        description: isDemoMode ? t('Removed from the sample data only.') : t('It was removed from the Facebook Page.'),
      });
    },
    onError: (e) => {
      refreshOnPageStateError(e);
      setToDelete(null);
      toast({
        tone: 'error',
        title: t('Could not delete the post'),
        description: e.message,
      });
    },
  });

  return (
    <section className="bg-surface-card border border-border-strong rounded-xl shadow-card" aria-labelledby="fb-posts-title">
      <div className="p-5 pb-4">
        <CardHeader
          title={<span id="fb-posts-title">{t('Posts')}</span>}
          subtitle={t('Numbers are updated by the background sync.')}
          actions={
            <SegmentedControl
              ariaLabel={t('Show posts')}
              value={filter}
              onChange={(v) => (setFilter(v), setPageNo(1))}
              options={FILTERS.map((f) => ({
                value: f.value,
                label: t(f.label),
              }))}
            />
          }
        />
      </div>
      <QueryState
        query={q}
        loading={<Skeleton className="h-64 mx-5 mb-5" />}
        empty={
          <div className="px-5 pb-5">
            <EmptyState
              icon="article"
              title={filter === 'scheduled' ? t('No scheduled posts') : t('No posts yet')}
              description={t('Write one with the form on this page.')}
              className="py-8"
            />
          </div>
        }
        error={(err, retry) => (
          <div className="px-5 pb-5">
            <ErrorState title={t('Could not load posts')} error={err} onRetry={retry} />
          </div>
        )}
      >
        {(d) => {
          const pageCount = Math.max(1, Math.ceil(d.total / d.pageSize));
          return (
            <>
              <TableShell>
                <thead>
                  <tr>
                    <Th className="px-5">{t('Post')}</Th>
                    <Th>{t('Status')}</Th>
                    <Th>{t('Date')}</Th>
                    <Th align="right">{t('Reach')}</Th>
                    <Th align="right">{t('Engaged')}</Th>
                    <Th align="right">{t('Reactions')}</Th>
                    <Th align="right">{t('Comments')}</Th>
                    <Th align="right">{t('Shares')}</Th>
                    <Th className="px-5" align="right">
                      <span className="sr-only">{t('Actions')}</span>
                    </Th>
                  </tr>
                </thead>
                <tbody>
                  {d.items.map((p) => {
                    const meta = postStatusMeta[p.status];
                    return (
                      <Tr key={p.id}>
                        <Td className="px-5 max-w-[26rem] whitespace-normal">
                          <div className="flex items-start gap-2">
                            <Icon name={TYPE_ICON[p.type ?? ''] ?? 'notes'} className="text-[1rem] text-text-tertiary mt-0.5 shrink-0" />
                            <span className="line-clamp-2">{p.message ?? t('(no text)')}</span>
                          </div>
                        </Td>
                        <Td>
                          <Badge tone={meta.tone} icon={meta.icon}>
                            {t(meta.label)}
                          </Badge>
                        </Td>
                        <Td className="whitespace-nowrap text-text-secondary">
                          {formatFbDateTime(p.status === 'scheduled' ? p.scheduledPublishTime : p.createdTime)}
                        </Td>
                        <Td align="right">{formatCompact(p.reach)}</Td>
                        <Td align="right">{formatCompact(p.engagedUsers)}</Td>
                        <Td align="right">{formatCompact(p.likes)}</Td>
                        <Td align="right">{formatCompact(p.comments)}</Td>
                        <Td align="right">{formatCompact(p.shares)}</Td>
                        <Td className="px-5" align="right">
                          <div className="flex items-center justify-end gap-1">
                            {p.permalink && (
                              <a
                                href={p.permalink}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="h-8 w-8 inline-flex items-center justify-center rounded text-text-secondary hover:text-text-primary"
                                aria-label={t('View on Facebook')}
                              >
                                <Icon name="arrow_outward" className="text-[1rem]" />
                              </a>
                            )}
                            {canDelete && p.status === 'published' && (
                              <Button
                                size="icon"
                                variant="ghost"
                                icon="refresh"
                                aria-label={t('Refresh post from Facebook')}
                                title={isDemoMode ? t('Sample posts have nothing to refresh.') : t('Refresh post from Facebook')}
                                disabled={isDemoMode}
                                loading={refreshing === p.id}
                                onClick={() => {
                                  setRefreshing(p.id);
                                  void refresh.mutate(p.id).finally(() => setRefreshing(null));
                                }}
                              />
                            )}
                            {canDelete && p.status === 'published' && (
                              <Button
                                size="icon"
                                variant="ghost"
                                icon="edit"
                                aria-label={t('Edit post')}
                                title={t('Edit post')}
                                onClick={() => (setToEdit(p), setDraft(p.message ?? ''))}
                              />
                            )}
                            {canDelete && (
                              <Button
                                size="icon"
                                variant="ghost"
                                icon="delete"
                                aria-label={t('Delete post')}
                                title={t('Delete post')}
                                onClick={() => setToDelete(p)}
                              />
                            )}
                          </div>
                        </Td>
                      </Tr>
                    );
                  })}
                </tbody>
              </TableShell>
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

      <Modal
        open={!!toEdit}
        onClose={() => setToEdit(null)}
        icon="edit"
        size="sm"
        title={t('Edit post')}
        footer={
          <>
            <Button onClick={() => setToEdit(null)}>{t('Cancel')}</Button>
            <Button
              variant="primary"
              loading={save.isPending}
              disabled={!draft.trim() || draft.trim() === (toEdit?.message ?? '').trim()}
              onClick={() => toEdit && void save.mutate(toEdit.id, draft)}
            >
              {t('Save on Facebook')}
            </Button>
          </>
        }
      >
        <Field label={t('Post text')} htmlFor="fb-edit-message">
          <textarea
            id="fb-edit-message"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            rows={5}
            maxLength={63206}
            className={textareaCls}
          />
        </Field>
        <p className="mt-2 text-body-sm text-text-secondary">
          {editExternal
            ? t('This post was not created in NADIA. It can be edited only if the Owner allows NADIA to fully manage content created outside NADIA.')
            : t('The text changes in NADIA only after Facebook confirms the edit.')}
        </p>
      </Modal>

      <Modal
        open={!!toDelete}
        onClose={() => (setToDelete(null), setTyped(''))}
        icon="delete"
        size="sm"
        title={t('Delete this post?')}
        footer={
          <>
            <Button onClick={() => (setToDelete(null), setTyped(''))}>{t('Cancel')}</Button>
            <Button
              variant="danger"
              icon="delete"
              loading={del.isPending}
              disabled={external && typed.trim() !== 'DELETE'}
              onClick={() => toDelete && void del.mutate(toDelete.id, external ? typed.trim() : undefined)}
            >
              {t('Yes, delete')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">
          {toDelete?.status === 'scheduled'
            ? t('The scheduled post will not be published.')
            : t('The post is removed from the Facebook Page. This cannot be undone.')}
        </p>
        {toDelete?.message && <p className="mt-3 text-body-sm text-text-primary border-l-2 border-border-strong pl-3 line-clamp-3">{toDelete.message}</p>}
        {external && (
          <div className="mt-3 space-y-2">
            <p className="text-body-sm text-text-secondary">
              {t('This post was not created in NADIA. It can be deleted only if the Owner allows NADIA to fully manage content created outside NADIA.')}
            </p>
            <Field label={t('Type DELETE to confirm')} htmlFor="fb-delete-confirm">
              <TextInput id="fb-delete-confirm" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
            </Field>
          </div>
        )}
      </Modal>
    </section>
  );
}
