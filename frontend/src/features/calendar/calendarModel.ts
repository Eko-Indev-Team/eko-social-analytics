import type { CalendarItem } from '@/types/postCalendar';

/** Pure date helpers for the content calendar (local time, Monday-first weeks). */

export type CalendarView = 'month' | 'week' | 'list';

export const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
export const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, d.getHours(), d.getMinutes());
export const sameDay = (a: Date, b: Date) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
export const dayKey = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export const startOfWeek = (d: Date) => addDays(startOfDay(d), -((d.getDay() + 6) % 7));

/** The days a view shows: month = whole weeks around the month (35 or 42 days), week = 7, list = the month's days. */
export function visibleRange(view: CalendarView, anchor: Date): { from: Date; to: Date; days: Date[] } {
  if (view === 'week') {
    const from = startOfWeek(anchor);
    const days = Array.from({ length: 7 }, (_, i) => addDays(from, i));
    return { from, to: addDays(from, 7), days };
  }
  const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
  if (view === 'list') {
    const to = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 1);
    const n = Math.round((to.getTime() - first.getTime()) / 86_400_000);
    return { from: first, to, days: Array.from({ length: n }, (_, i) => addDays(first, i)) };
  }
  const from = startOfWeek(first);
  const last = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0);
  const weeks = Math.ceil((Math.round((last.getTime() - from.getTime()) / 86_400_000) + 1) / 7);
  const days = Array.from({ length: weeks * 7 }, (_, i) => addDays(from, i));
  return { from, to: addDays(from, weeks * 7), days };
}

export function shift(view: CalendarView, anchor: Date, step: -1 | 1): Date {
  if (view === 'week') return addDays(anchor, step * 7);
  return new Date(anchor.getFullYear(), anchor.getMonth() + step, 1);
}

/** Items grouped by local day, each day sorted by time. */
export function byDay(items: CalendarItem[]): Map<string, CalendarItem[]> {
  const out = new Map<string, CalendarItem[]>();
  for (const item of items) {
    if (!item.at) continue;
    const key = dayKey(new Date(item.at));
    const list = out.get(key) ?? [];
    list.push(item);
    out.set(key, list);
  }
  for (const list of out.values()) list.sort((a, b) => (a.at ?? '').localeCompare(b.at ?? ''));
  return out;
}

/** Same time of day, moved to another day (drag and drop). */
export function moveToDay(at: string, day: Date): Date {
  const old = new Date(at);
  return new Date(day.getFullYear(), day.getMonth(), day.getDate(), old.getHours(), old.getMinutes());
}

export interface CalendarStats {
  scheduled: number;
  published: number;
  failed: number;
  waiting: number;
  series: number;
  byAgent: number;
  signups: number;
}

export function stats(items: CalendarItem[]): CalendarStats {
  return {
    scheduled: items.filter((i) => i.status === 'scheduled').length,
    published: items.filter((i) => i.status === 'published').length,
    failed: items.filter((i) => i.status === 'failed').length,
    waiting: items.filter((i) => i.waitingForWindow).length,
    series: new Set(items.map((i) => i.seriesId).filter(Boolean)).size,
    byAgent: items.filter((i) => i.byAgent).length,
    signups: items.reduce((s, i) => s + (i.organicSignups ?? 0), 0),
  };
}
