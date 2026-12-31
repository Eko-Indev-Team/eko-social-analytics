import { useEffect, useId, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Field, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { useToast } from '@/components/ui/Toast';
import { localToIsoWithOffset } from '@/features/instagram/PublishComposer';
import { useMutation } from '@/hooks/useMutation';
import { msg, useT } from '@/i18n/I18nContext';
import { cn, formatNumber } from '@/lib/format';
import { postCalendarService } from '@/services/postCalendar';
import type { CalendarItem } from '@/types/postCalendar';
import { PLATFORM_COLOR, PlatformMark, STATUS_LABEL, Thumb } from './CalendarViews';

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';
const pad = (n: number) => String(n).padStart(2, '0');
const toLocalInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

const COMMENT_STATUS: Record<string, { label: string; icon: string; cls: string }> = {
  pending: { label: msg('Waiting for the post to go live'), icon: 'schedule', cls: 'text-sky-300' },
  posted: { label: msg('Website link added as the first comment'), icon: 'check_circle', cls: 'text-emerald-300' },
  skipped: { label: msg('Website link skipped'), icon: 'info', cls: 'text-amber-300' },
  failed: { label: msg('Website link could not be added'), icon: 'error', cls: 'text-rose-300' },
};

type Confirm = null | 'cancel' | 'series';

/** A post's details: picture, text, numbers, first comment, sign-ups; edit, move or cancel where Meta allows it. */
export function PostDetailsModal({ item, onClose }: { item: CalendarItem | null; onClose: () => void }) {
  const t = useT();
  const toast = useToast();
  const ids = useId();
  const [text, setText] = useState('');
  const [when, setWhen] = useState('');
  const [confirm, setConfirm] = useState<Confirm>(null);

  useEffect(() => {
    setText(item?.text ?? '');
    setWhen(item?.at ? toLocalInput(new Date(item.at)) : '');
    setConfirm(null);
  }, [item]);

  const save = useMutation(
    (ref: string, body: { message?: string; scheduledAt?: string }) => postCalendarService.updateItem(ref, body),
    {
      invalidate: ['calendar', 'facebook:posts', 'ig:publish:list'],
      onSuccess: () => {
        toast({ tone: 'success', title: t('Post updated') });
        onClose();
      },
    },
  );
  const cancel = useMutation(postCalendarService.cancelItem, {
    invalidate: ['calendar', 'facebook:posts', 'ig:publish:list'],
    onSuccess: () => {
      toast({ tone: 'success', title: t('Post cancelled') });
      onClose();
    },
  });
  const cancelSeries = useMutation(postCalendarService.cancelSeries, {
    invalidate: ['calendar', 'facebook:posts', 'ig:publish:list'],
    onSuccess: (r) => {
      toast({ tone: 'success', title: t('Repeating post cancelled'), description: t('{n} posts still to come were removed.', { n: r.cancelled }) });
      onClose();
    },
  });

  if (!item) return null;
  const color = PLATFORM_COLOR[item.platform];
  const changedText = item.editable && text.trim() !== (item.text ?? '').trim();
  const changedTime = item.reschedulable && !!when && item.at !== null && toLocalInput(new Date(item.at)) !== when;
  const busy = save.isPending || cancel.isPending || cancelSeries.isPending;
  const comment = item.firstComment ? COMMENT_STATUS[item.firstComment.status] ?? COMMENT_STATUS.pending : null;

  const onSave = () => {
    const body: { message?: string; scheduledAt?: string } = {};
    if (changedText) body.message = text.trim();
    if (changedTime) body.scheduledAt = localToIsoWithOffset(when);
    void save.mutate(item.ref, body);
  };

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={
        <span className="flex items-center gap-2">
          <PlatformMark platform={item.platform} className="h-5 w-5" />
          {item.targetName ?? (item.platform === 'facebook' ? t('Facebook post') : t('Instagram post'))}
        </span>
      }
      subtitle={item.at ? new Date(item.at).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : undefined}
      footer={
        confirm ? (
          <>
            <span className="text-body-sm text-text-secondary mr-auto">
              {confirm === 'series' ? t('Cancel every post of this repeat that is still to come?') : t('Cancel this post? It will not go out.')}
            </span>
            <Button onClick={() => setConfirm(null)}>{t('Keep it')}</Button>
            <Button
              variant="danger"
              loading={busy}
              onClick={() => void (confirm === 'series' && item.seriesId ? cancelSeries.mutate(item.seriesId) : cancel.mutate(item.ref))}
            >
              {confirm === 'series' ? t('Yes, cancel the series') : t('Yes, cancel post')}
            </Button>
          </>
        ) : (
          <>
            {item.permalink && (
              <a href={item.permalink} target="_blank" rel="noreferrer" className="mr-auto text-body-sm font-semibold inline-flex items-center gap-1 hover:underline" style={{ color }}>
                {item.platform === 'facebook' ? t('Open on Facebook') : t('Open on Instagram')}
                <Icon name="open_in_new" className="text-[0.875rem]" />
              </a>
            )}
            {item.seriesId && item.status === 'scheduled' && (
              <Button variant="ghost" icon="event_busy" onClick={() => setConfirm('series')}>
                {t('Cancel series')}
              </Button>
            )}
            {item.cancellable && (
              <Button variant="ghost" icon="cancel" onClick={() => setConfirm('cancel')}>
                {t('Cancel post')}
              </Button>
            )}
            {(item.editable || item.reschedulable) && (
              <Button variant="primary" icon="save" loading={save.isPending} disabled={!changedText && !changedTime} onClick={onSave}>
                {t('Save changes')}
              </Button>
            )}
          </>
        )
      }
    >
      <div className="grid gap-4 md:grid-cols-[12rem_minmax(0,1fr)]">
        <div className="space-y-2">
          <div className="rounded-xl overflow-hidden shadow-card border border-border-strong" style={{ borderTop: `3px solid ${color}` }}>
            <Thumb item={item} className="w-full h-44" />
          </div>
          <div className="flex flex-wrap gap-1.5">
            <span className={cn('text-[0.6875rem] font-semibold px-2 py-0.5 rounded-full', item.status === 'failed' ? 'bg-rose-900/40 text-rose-300' : item.status === 'published' ? 'bg-emerald-900/40 text-emerald-300' : 'bg-sky-900/40 text-sky-300')}>
              {t(STATUS_LABEL[item.status])}
            </span>
            {item.byAgent && <span className="text-[0.6875rem] font-semibold px-2 py-0.5 rounded-full bg-purple-900/40 text-purple-300">{t('Made by the content agent')}</span>}
            {item.seriesId && (
              <span className="text-[0.6875rem] font-semibold px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 inline-flex items-center gap-1">
                <Icon name="event_repeat" className="text-[0.75rem]" />
                {item.occurrence ? t('Repeat, post {n}', { n: item.occurrence }) : t('Repeating post')}
              </span>
            )}
          </div>
          {item.createdByName && <p className="text-[0.6875rem] text-text-tertiary">{t('By {name}', { name: item.createdByName })}</p>}
        </div>

        <div className="space-y-3 min-w-0">
          {item.errorMessage && (
            <Notice tone="warning" title={t('This post did not go out')}>
              {item.errorMessage}
            </Notice>
          )}
          {item.waitingForWindow && (
            <Notice tone="info" title={t('Waiting in NADIA')}>
              {t('Meta only takes posts a limited time ahead. NADIA sends this one to Meta by itself when it comes within reach.')}
            </Notice>
          )}
          {item.editable ? (
            <Field label={t('Text')} htmlFor={`${ids}-text`}>
              <textarea id={`${ids}-text`} rows={5} className={textareaCls} value={text} onChange={(e) => setText(e.target.value)} />
            </Field>
          ) : (
            <p className="text-body-sm text-text-primary whitespace-pre-line">{item.text || t('(no text)')}</p>
          )}
          {item.reschedulable && (
            <Field label={t('Date and time')} htmlFor={`${ids}-when`} hint={t('Your local time. You can also drag the post to another day.')}>
              <TextInput id={`${ids}-when`} type="datetime-local" className="w-auto" value={when} onChange={(e) => setWhen(e.target.value)} />
            </Field>
          )}
          {item.lockedReason && (
            <p className="text-[0.75rem] text-text-tertiary flex items-start gap-1.5">
              <Icon name="lock" className="text-[0.875rem] mt-px shrink-0" />
              {item.lockedReason}
            </p>
          )}

          {item.metrics && (
            <div className="grid grid-cols-4 gap-2">
              {[
                [msg('Likes'), item.metrics.likes, 'favorite'],
                [msg('Comments'), item.metrics.comments, 'chat_bubble'],
                [msg('Shares'), item.metrics.shares, 'share'],
                [msg('Reach'), item.metrics.reach, 'visibility'],
              ].map(([label, value, icon]) => (
                <div key={label as string} className="rounded-lg border border-border-strong bg-surface-card-subtle p-2 text-center">
                  <Icon name={icon as string} className="text-[1rem] text-text-tertiary" />
                  <p className="font-heading text-[1rem] font-bold text-text-primary">{value === null || value === undefined ? '—' : formatNumber(value as number)}</p>
                  <p className="text-[0.625rem] text-text-tertiary">{t(label as string)}</p>
                </div>
              ))}
            </div>
          )}

          {(comment || item.organicSignups !== null) && (
            <div className="rounded-xl border border-border-strong bg-surface-card-subtle p-3 space-y-2">
              {comment && item.firstComment && (
                <div className="space-y-1">
                  <p className={cn('text-label-sm font-semibold flex items-center gap-1.5', comment.cls)}>
                    <Icon name={comment.icon} className="text-[1rem]" />
                    {t(comment.label)}
                  </p>
                  <p className="text-[0.75rem] text-text-secondary break-words">{item.firstComment.message}</p>
                  {item.firstComment.errorMessage && <p className="text-[0.6875rem] text-text-tertiary">{item.firstComment.errorMessage}</p>}
                </div>
              )}
              {item.organicSignups !== null && (
                <p className="flex items-center gap-2" data-testid="organic-signups">
                  <span className="w-8 h-8 rounded-full bg-emerald-900/40 text-emerald-300 flex items-center justify-center">
                    <Icon name="how_to_reg" className="text-[1.1rem]" />
                  </span>
                  <span>
                    <span className="font-heading text-[1.25rem] font-bold text-text-primary mr-1">{formatNumber(item.organicSignups)}</span>
                    <span className="text-body-sm text-text-secondary">{t('Kiosk sign-ups from this post (organic)')}</span>
                  </span>
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
