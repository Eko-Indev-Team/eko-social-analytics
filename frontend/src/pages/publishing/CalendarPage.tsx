import { useMemo, useState } from 'react';
import { PageHeader } from '@/components/layout/PageHeader';
import { Button, LinkButton } from '@/components/ui/Button';
import { SegmentedControl } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { FacebookIcon, InstagramIcon } from '@/components/ui/Platform';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { ListView, MonthView, WeekView } from '@/features/calendar/CalendarViews';
import { PostDetailsModal } from '@/features/calendar/PostDetailsModal';
import { moveToDay, shift, startOfDay, stats, visibleRange, type CalendarView } from '@/features/calendar/calendarModel';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { formatNumber } from '@/lib/format';
import { postCalendarService } from '@/services/postCalendar';
import type { CalendarItem } from '@/types/postCalendar';

type PlatformFilter = 'all' | 'facebook' | 'instagram';

function Stat({ icon, label, value, tone }: { icon: string; label: string; value: number; tone: string }) {
  return (
    <div className="flex items-center gap-2.5 rounded-xl bg-white/10 dark:bg-white/5 backdrop-blur-sm px-3 py-2 border border-white/15 min-w-[8.5rem]">
      <span className={`w-8 h-8 rounded-full flex items-center justify-center ${tone}`}>
        <Icon name={icon} className="text-[1.05rem]" />
      </span>
      <span>
        <span className="block font-heading text-[1.25rem] leading-6 font-bold text-white tabular-nums">{formatNumber(value)}</span>
        <span className="block text-[0.6875rem] text-white/75">{label}</span>
      </span>
    </div>
  );
}

function CalendarSkeleton() {
  return (
    <div className="rounded-xl border border-border-strong bg-surface-card p-2 grid grid-cols-7 gap-1.5" aria-busy="true" aria-label="loading">
      {Array.from({ length: 35 }, (_, i) => (
        <div key={i} className="min-h-[6.5rem] rounded-md p-1.5 space-y-1.5 bg-surface-card-subtle/50">
          <Skeleton className="h-4 w-5 rounded-full" />
          {i % 3 === 0 && <Skeleton className="h-5 w-full" />}
          {i % 5 === 1 && <Skeleton className="h-5 w-4/5" />}
        </div>
      ))}
    </div>
  );
}

/** Publishing → Calendar: Facebook and Instagram posts, scheduled and published, in one month / week / list. */
export default function CalendarPage() {
  const t = useT();
  const toast = useToast();
  useDocumentTitle(t('Content calendar'));
  const [view, setView] = useState<CalendarView>('month');
  const [anchor, setAnchor] = useState(() => startOfDay(new Date()));
  const [platform, setPlatform] = useState<PlatformFilter>('all');
  const [open, setOpen] = useState<CalendarItem | null>(null);
  const range = useMemo(() => visibleRange(view, anchor), [view, anchor]);
  const key = `calendar:${range.from.toISOString()}:${range.to.toISOString()}:${platform}`;
  const query = useQuery(key, () => postCalendarService.calendar(range.from, range.to, platform === 'all' ? null : platform), { isEmpty: () => false });

  const move = useMutation((ref: string, scheduledAt: string) => postCalendarService.updateItem(ref, { scheduledAt }), {
    invalidate: ['calendar', 'facebook:posts', 'ig:publish:list'],
    onSuccess: () => toast({ tone: 'success', title: t('Post moved') }),
  });

  const items = query.data?.items ?? [];
  const s = stats(items);
  const onDrop = (ref: string, day: Date) => {
    const item = items.find((i) => i.ref === ref);
    if (!item?.at) return;
    if (!item.reschedulable) {
      toast({ tone: 'warning', title: t('This post cannot be moved'), description: item.lockedReason ?? undefined });
      return;
    }
    const target = moveToDay(item.at, day);
    if (target.getTime() === new Date(item.at).getTime()) return;
    if (target.getTime() < Date.now()) {
      toast({ tone: 'warning', title: t('Choose a day in the future') });
      return;
    }
    const pad = (n: number) => String(n).padStart(2, '0');
    const off = -target.getTimezoneOffset();
    const iso = `${target.getFullYear()}-${pad(target.getMonth() + 1)}-${pad(target.getDate())}T${pad(target.getHours())}:${pad(target.getMinutes())}:00${off >= 0 ? '+' : '-'}${pad(Math.floor(Math.abs(off) / 60))}:${pad(Math.abs(off) % 60)}`;
    void move.mutate(ref, iso);
  };

  const label =
    view === 'week'
      ? `${range.days[0].toLocaleDateString(undefined, { day: 'numeric', month: 'short' })} – ${range.days[6].toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}`
      : anchor.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });

  return (
    <div className="space-y-5">
      <PageHeader
        title={t('Content calendar')}
        description={t('Every Facebook and Instagram post in one place: scheduled, repeating and published. Drag a post to move it.')}
        actions={
          <>
            <LinkButton to="/facebook/posts" icon="add">
              <FacebookIcon className="h-3.5 w-3.5" />
              {t('Facebook post')}
            </LinkButton>
            <LinkButton to="/instagram/publish" variant="primary" icon="add">
              {t('Instagram post')}
            </LinkButton>
          </>
        }
      />

      {/* Banner: this period at a glance. */}
      <div
        className="relative overflow-hidden rounded-2xl p-5 shadow-card"
        style={{ background: 'linear-gradient(120deg, #0b3d91 0%, #1877F2 38%, #962fbf 72%, #d62976 100%)' }}
        data-testid="calendar-banner"
      >
        <span aria-hidden className="pointer-events-none absolute -right-10 -top-16 w-64 h-64 rounded-full bg-white/10 blur-2xl" />
        <span aria-hidden className="pointer-events-none absolute right-24 -bottom-20 w-56 h-56 rounded-full bg-amber-300/20 blur-2xl" />
        <div className="relative flex flex-col lg:flex-row lg:items-center gap-4 justify-between">
          <div className="text-white">
            <p className="text-[0.6875rem] uppercase tracking-[0.18em] font-bold text-white/70 flex items-center gap-1.5">
              <Icon name="calendar_month" className="text-[0.9rem]" />
              {label}
            </p>
            <p className="font-heading text-[1.375rem] font-bold mt-1">
              {s.scheduled ? t('{n} posts lined up', { n: s.scheduled }) : t('Nothing lined up yet')}
            </p>
            <p className="text-body-sm text-white/80 mt-0.5 flex items-center gap-1.5">
              <FacebookIcon className="h-3.5 w-3.5" /> <InstagramIcon className="h-3.5 w-3.5" />
              {t('Website link comments track sign-ups by platform.')}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Stat icon="schedule_send" label={t('Scheduled')} value={s.scheduled} tone="bg-sky-400/25 text-white" />
            <Stat icon="task_alt" label={t('Published')} value={s.published} tone="bg-emerald-400/25 text-white" />
            <Stat icon="event_repeat" label={t('Repeating posts')} value={s.series} tone="bg-violet-400/25 text-white" />
            <Stat icon="how_to_reg" label={t('Sign-ups from links')} value={s.signups} tone="bg-amber-300/30 text-white" />
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 justify-between">
        <div className="flex items-center gap-2">
          <Button size="icon" variant="ghost" icon="chevron_left" aria-label={t('Previous')} onClick={() => setAnchor((a) => shift(view, a, -1))} />
          <Button size="sm" onClick={() => setAnchor(startOfDay(new Date()))}>
            {t('Today')}
          </Button>
          <Button size="icon" variant="ghost" icon="chevron_right" aria-label={t('Next')} onClick={() => setAnchor((a) => shift(view, a, 1))} />
          <h2 className="font-heading text-[1.125rem] font-bold text-text-primary ml-1" data-testid="calendar-period">
            {label}
          </h2>
          {query.isFetching && query.data && <Icon name="progress_activity" className="text-[1rem] animate-spin text-text-tertiary" label={t('Loading')} />}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl
            ariaLabel={t('Platform')}
            value={platform}
            onChange={setPlatform}
            options={[
              { value: 'all', label: t('All') },
              {
                value: 'facebook',
                label: (
                  <>
                    <FacebookIcon className="h-3.5 w-3.5" />
                    {t('Facebook')}
                  </>
                ),
              },
              {
                value: 'instagram',
                label: (
                  <>
                    <InstagramIcon className="h-3.5 w-3.5" />
                    {t('Instagram')}
                  </>
                ),
              },
            ]}
          />
          <SegmentedControl
            ariaLabel={t('View')}
            value={view}
            onChange={setView}
            options={[
              { value: 'month', label: t('Month') },
              { value: 'week', label: t('Week') },
              { value: 'list', label: t('List') },
            ]}
          />
        </div>
      </div>

      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[0.6875rem] text-text-tertiary" aria-hidden>
        <span className="flex items-center gap-1.5"><span className="w-3 h-1 rounded-full bg-[#1877F2]" />{t('Facebook')}</span>
        <span className="flex items-center gap-1.5"><span className="w-3 h-1 rounded-full bg-[#d62976]" />{t('Instagram')}</span>
        <span className="flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-sky-400" />{t('Scheduled')}</span>
        <span className="flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />{t('Published')}</span>
        <span className="flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-rose-400" />{t('Failed')}</span>
        <span className="flex items-center gap-1.5"><span className="w-3 h-2.5 rounded-sm border border-dashed border-text-tertiary" />{t('Waiting for Meta’s window')}</span>
      </div>

      {isDemoMode && <p className="text-[0.75rem] text-text-tertiary">{t('Sample calendar: moving or cancelling posts changes the sample only. Nothing reaches Meta.')}</p>}

      {query.status === 'loading' && !query.data ? (
        <CalendarSkeleton />
      ) : query.status === 'error' ? (
        <ErrorState title={t('Could not load the calendar')} error={query.error} onRetry={query.refetch} />
      ) : (
        <>
          {items.length === 0 && view === 'list' ? (
            <EmptyState
              icon="calendar_month"
              title={t('Nothing on the calendar this month')}
              description={t('Schedule a post, or set one to repeat daily or weekly, and it shows up here.')}
              action={
                <LinkButton to="/facebook/posts" variant="primary" icon="add">
                  {t('Schedule a post')}
                </LinkButton>
              }
            />
          ) : view === 'month' ? (
            <MonthView days={range.days} items={items} anchor={anchor} onOpen={setOpen} onDrop={onDrop} />
          ) : view === 'week' ? (
            <WeekView days={range.days} items={items} anchor={anchor} onOpen={setOpen} onDrop={onDrop} />
          ) : (
            <ListView days={range.days} items={items} anchor={anchor} onOpen={setOpen} />
          )}
          {items.length === 0 && view !== 'list' && (
            <p className="text-center text-body-sm text-text-tertiary">{t('Nothing here yet. Schedule a post, or set one to repeat daily or weekly.')}</p>
          )}
          {query.data?.truncated && <p className="text-[0.75rem] text-text-tertiary">{t('Showing the first 1,500 posts of this period.')}</p>}
        </>
      )}

      <PostDetailsModal item={open} onClose={() => setOpen(null)} />
    </div>
  );
}
