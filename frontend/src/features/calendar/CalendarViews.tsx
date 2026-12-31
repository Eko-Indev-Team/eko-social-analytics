import { useState, type DragEvent } from 'react';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback } from '@/components/ui/Misc';
import { FacebookIcon, InstagramIcon } from '@/components/ui/Platform';
import { msg, useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import type { CalendarItem } from '@/types/postCalendar';
import { byDay, dayKey, sameDay } from './calendarModel';
import { WEEKDAYS } from './RepeatFields';

/** Platform colours (brand): Facebook blue, Instagram magenta. */
export const PLATFORM_COLOR = { facebook: '#1877F2', instagram: '#d62976' } as const;
const IG_GRADIENT = 'linear-gradient(135deg, #feda75, #fa7e1e 30%, #d62976 55%, #962fbf 80%, #4f5bd5)';

export const STATUS_LABEL = { scheduled: msg('Scheduled'), published: msg('Published'), failed: msg('Failed') } as const;
const STATUS_DOT = { scheduled: 'bg-sky-400', published: 'bg-emerald-400', failed: 'bg-rose-400' } as const;

export const MEDIA_ICON: Record<string, string> = {
  photo: 'image',
  image: 'image',
  photos: 'photo_library',
  carousel: 'view_carousel',
  video: 'movie',
  reel: 'slow_motion_video',
  story: 'amp_stories',
  link: 'link',
  text: 'notes',
  status: 'notes',
};

const time = (iso: string | null) => (iso ? new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : '');

export function PlatformMark({ platform, className }: { platform: CalendarItem['platform']; className?: string }) {
  return platform === 'facebook' ? <FacebookIcon className={className} /> : <InstagramIcon className={className} />;
}

/** Thumbnail, or a brand-coloured tile with the media icon when there is none. */
export function Thumb({ item, className }: { item: CalendarItem; className?: string }) {
  const t = useT();
  if (item.thumbnailUrl) return <ImageWithFallback src={item.thumbnailUrl} alt={t('Post picture')} className={cn('object-cover', className)} />;
  return (
    <span
      aria-hidden
      className={cn('flex items-center justify-center text-white', className)}
      style={{ background: item.platform === 'instagram' ? IG_GRADIENT : `linear-gradient(135deg, ${PLATFORM_COLOR.facebook}, #0b3d91)` }}
    >
      <Icon name={MEDIA_ICON[item.mediaKind ?? 'text'] ?? 'notes'} className="text-[0.9rem]" />
    </span>
  );
}

/** One post on the calendar: colour-coded edge, thumbnail, time, text, status dot, Agent / repeat marks, hover preview. */
export function PostChip({
  item,
  onOpen,
  compact = false,
  onDragStart,
}: {
  item: CalendarItem;
  onOpen: (item: CalendarItem) => void;
  compact?: boolean;
  onDragStart?: (item: CalendarItem) => void;
}) {
  const t = useT();
  const color = PLATFORM_COLOR[item.platform];
  const draggable = item.reschedulable;
  return (
    <div className="relative group/chip">
      <button
        type="button"
        draggable={draggable}
        onDragStart={(e) => {
          e.dataTransfer.setData('text/plain', item.ref);
          e.dataTransfer.effectAllowed = 'move';
          onDragStart?.(item);
        }}
        onClick={() => onOpen(item)}
        data-testid={`calendar-item-${item.ref}`}
        aria-label={`${item.platform === 'facebook' ? t('Facebook') : t('Instagram')} · ${t(STATUS_LABEL[item.status])} · ${time(item.at)} · ${item.text ?? t('(no text)')}`}
        className={cn(
          'w-full text-left flex items-center gap-1.5 rounded-md border bg-surface-card pl-1 pr-1.5 py-1 shadow-xs transition-all duration-150',
          'hover:-translate-y-px hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-0',
          draggable ? 'cursor-grab active:cursor-grabbing' : 'cursor-pointer',
          item.waitingForWindow && 'border-dashed opacity-90',
          item.status === 'failed' ? 'border-rose-500/50' : 'border-border-strong',
        )}
        style={{ borderLeft: `3px solid ${color}` }}
      >
        <Thumb item={item} className="w-5 h-5 rounded-sm shrink-0" />
        <span className={cn('h-1.5 w-1.5 rounded-full shrink-0', STATUS_DOT[item.status])} aria-hidden />
        <span className="text-[0.6875rem] font-semibold text-text-secondary shrink-0 tabular-nums">{time(item.at)}</span>
        {!compact && <span className="text-[0.6875rem] text-text-primary truncate min-w-0 flex-1">{item.text || t('(no text)')}</span>}
        {item.seriesId && <Icon name="event_repeat" className="text-[0.75rem] text-text-tertiary shrink-0" label={t('Repeating post')} />}
        {item.byAgent && (
          <span className="text-[0.5625rem] font-bold uppercase tracking-wide px-1 rounded bg-purple-900/40 text-purple-300 shrink-0">{t('Agent')}</span>
        )}
      </button>
      {/* Hover preview (desktop): bigger picture, full text and the details at a glance. */}
      <div
        role="tooltip"
        className="pointer-events-none absolute z-30 left-0 top-full mt-1 w-64 rounded-xl border border-border-strong bg-surface-card shadow-modal p-3 space-y-2 opacity-0 translate-y-1 transition-all duration-150 group-hover/chip:opacity-100 group-hover/chip:translate-y-0 hidden md:block invisible group-hover/chip:visible"
      >
        <div className="flex items-center gap-2">
          <PlatformMark platform={item.platform} />
          <span className="text-label-sm font-semibold text-text-primary truncate flex-1">{item.targetName ?? (item.platform === 'facebook' ? t('Facebook') : t('Instagram'))}</span>
          <span className="text-[0.6875rem] text-text-tertiary">{t(STATUS_LABEL[item.status])}</span>
        </div>
        <Thumb item={item} className="w-full h-28 rounded-lg" />
        <p className="text-[0.75rem] text-text-secondary line-clamp-4 whitespace-pre-line">{item.text || t('(no text)')}</p>
        {item.waitingForWindow && <p className="text-[0.6875rem] text-sky-300">{t('Waiting in NADIA: goes to Meta when it is within reach.')}</p>}
        {!item.reschedulable && item.lockedReason && <p className="text-[0.6875rem] text-text-tertiary">{item.lockedReason}</p>}
      </div>
    </div>
  );
}

interface ViewProps {
  days: Date[];
  items: CalendarItem[];
  anchor: Date;
  onOpen: (item: CalendarItem) => void;
  onDrop: (ref: string, day: Date) => void;
}

function useDrop(onDrop: ViewProps['onDrop']) {
  const [over, setOver] = useState<string | null>(null);
  const [dragging, setDragging] = useState<CalendarItem | null>(null);
  const handlers = (day: Date) => ({
    onDragOver: (e: DragEvent) => {
      if (!dragging) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
      setOver(dayKey(day));
    },
    onDragLeave: () => setOver((cur) => (cur === dayKey(day) ? null : cur)),
    onDrop: (e: DragEvent) => {
      e.preventDefault();
      const ref = e.dataTransfer.getData('text/plain');
      setOver(null);
      setDragging(null);
      if (ref) onDrop(ref, day);
    },
  });
  const past = (day: Date) => day.getTime() + 86_400_000 < Date.now();
  return { over, dragging, setDragging, handlers, past };
}

const MONTH_MAX = 3;

export function MonthView({ days, items, anchor, onOpen, onDrop }: ViewProps) {
  const t = useT();
  const grouped = byDay(items);
  const today = new Date();
  const { over, dragging, setDragging, handlers, past } = useDrop(onDrop);
  const [expanded, setExpanded] = useState<string | null>(null);
  return (
    <div className="rounded-xl border border-border-strong overflow-hidden bg-surface-card shadow-card" data-testid="calendar-month">
      <div className="grid grid-cols-7 bg-surface-card-subtle border-b border-border-strong">
        {WEEKDAYS.map((d, i) => (
          <div key={d} className={cn('px-2 py-2 text-[0.6875rem] font-bold uppercase tracking-wider text-text-tertiary', i > 4 && 'text-text-subtle')}>
            {t(d)}
          </div>
        ))}
      </div>
      <div className="grid grid-cols-7">
        {days.map((day) => {
          const key = dayKey(day);
          const list = grouped.get(key) ?? [];
          const inMonth = day.getMonth() === anchor.getMonth();
          const isToday = sameDay(day, today);
          const open = expanded === key;
          const shown = open ? list : list.slice(0, MONTH_MAX);
          return (
            <div
              key={key}
              {...handlers(day)}
              data-testid={`calendar-day-${key}`}
              className={cn(
                'min-h-[7.5rem] border-b border-r border-border-strong p-1.5 flex flex-col gap-1 transition-colors duration-150',
                !inMonth && 'bg-surface-canvas/60',
                over === key && !past(day) && 'bg-sky-500/10 ring-2 ring-inset ring-sky-400/60',
                over === key && past(day) && 'bg-rose-500/10',
                dragging && !past(day) && over !== key && 'bg-surface-card-subtle/40',
              )}
            >
              <div className="flex items-center justify-between">
                <span
                  className={cn(
                    'text-[0.75rem] font-semibold w-6 h-6 flex items-center justify-center rounded-full',
                    isToday ? 'bg-primary-container text-on-primary-container shadow-sm' : inMonth ? 'text-text-primary' : 'text-text-subtle',
                  )}
                >
                  {day.getDate()}
                </span>
                {list.length > 0 && <span className="text-[0.625rem] text-text-tertiary">{list.length}</span>}
              </div>
              {shown.map((item) => (
                <PostChip key={item.ref} item={item} onOpen={onOpen} onDragStart={setDragging} />
              ))}
              {list.length > MONTH_MAX && (
                <button type="button" onClick={() => setExpanded(open ? null : key)} className="text-[0.6875rem] font-semibold text-text-secondary hover:text-text-primary text-left px-1">
                  {open ? t('Show less') : t('+{n} more', { n: list.length - MONTH_MAX })}
                </button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function WeekView({ days, items, onOpen, onDrop }: ViewProps) {
  const t = useT();
  const grouped = byDay(items);
  const today = new Date();
  const { over, setDragging, handlers, past } = useDrop(onDrop);
  return (
    <div className="grid gap-2 md:grid-cols-7" data-testid="calendar-week">
      {days.map((day, i) => {
        const key = dayKey(day);
        const list = grouped.get(key) ?? [];
        const isToday = sameDay(day, today);
        return (
          <div
            key={key}
            {...handlers(day)}
            data-testid={`calendar-day-${key}`}
            className={cn(
              'rounded-xl border bg-surface-card shadow-card min-h-[16rem] flex flex-col transition-all duration-150',
              isToday ? 'border-primary-container' : 'border-border-strong',
              over === key && !past(day) && 'ring-2 ring-sky-400/60 bg-sky-500/5 -translate-y-0.5',
            )}
          >
            <div className={cn('px-3 py-2 border-b border-border-strong flex items-baseline justify-between rounded-t-xl', isToday && 'bg-primary-container/10')}>
              <span className="text-[0.6875rem] font-bold uppercase tracking-wider text-text-tertiary">{t(WEEKDAYS[i])}</span>
              <span className={cn('font-heading text-[1.125rem] font-bold', isToday ? 'text-text-primary' : 'text-text-primary')}>{day.getDate()}</span>
            </div>
            <div className="p-2 flex flex-col gap-1.5 flex-1">
              {list.length === 0 && <span className="text-[0.6875rem] text-text-subtle m-auto">{t('Free')}</span>}
              {list.map((item) => (
                <PostChip key={item.ref} item={item} onOpen={onOpen} onDragStart={setDragging} />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function ListView({ days, items, onOpen }: Omit<ViewProps, 'onDrop'>) {
  const t = useT();
  const grouped = byDay(items);
  const withPosts = days.filter((d) => grouped.has(dayKey(d)));
  return (
    <div className="space-y-4" data-testid="calendar-list">
      {withPosts.map((day) => (
        <section key={dayKey(day)} className="space-y-2">
          <h3 className="text-label-md font-semibold text-text-secondary flex items-center gap-2">
            <span className={cn('w-1.5 h-1.5 rounded-full', sameDay(day, new Date()) ? 'bg-primary-container' : 'bg-text-subtle')} />
            {day.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}
          </h3>
          <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
            {(grouped.get(dayKey(day)) ?? []).map((item) => (
              <button
                key={item.ref}
                type="button"
                onClick={() => onOpen(item)}
                data-testid={`calendar-item-${item.ref}`}
                className="text-left flex gap-3 rounded-xl border border-border-strong bg-surface-card shadow-card p-3 transition-all duration-150 hover:-translate-y-0.5 hover:shadow-md"
                style={{ borderTop: `3px solid ${PLATFORM_COLOR[item.platform]}` }}
              >
                <Thumb item={item} className="w-16 h-16 rounded-lg shrink-0" />
                <span className="min-w-0 flex-1 space-y-1">
                  <span className="flex items-center gap-1.5 flex-wrap">
                    <PlatformMark platform={item.platform} className="h-3.5 w-3.5" />
                    <span className="text-[0.75rem] font-semibold text-text-primary tabular-nums">{time(item.at)}</span>
                    <span className={cn('h-1.5 w-1.5 rounded-full', STATUS_DOT[item.status])} />
                    <span className="text-[0.6875rem] text-text-tertiary">{t(STATUS_LABEL[item.status])}</span>
                    {item.byAgent && <span className="text-[0.5625rem] font-bold uppercase px-1 rounded bg-purple-900/40 text-purple-300">{t('Agent')}</span>}
                    {item.seriesId && <Icon name="event_repeat" className="text-[0.8125rem] text-text-tertiary" label={t('Repeating post')} />}
                  </span>
                  <span className="block text-body-sm text-text-secondary line-clamp-2">{item.text || t('(no text)')}</span>
                  {item.organicSignups ? (
                    <span className="inline-flex items-center gap-1 text-[0.6875rem] font-semibold text-emerald-300">
                      <Icon name="how_to_reg" className="text-[0.8125rem]" />
                      {t('{n} sign-ups from the link', { n: item.organicSignups })}
                    </span>
                  ) : null}
                </span>
              </button>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
