import { msg } from '@/i18n/I18nContext';
import { REPEAT_MAX, REPEAT_MIN } from '@/services/postCalendar';
import type { RepeatFrequency, RepeatRule } from '@/types/postCalendar';

/** What the composer's "Repeat" control holds (off = a single post). */
export interface RepeatDraft {
  frequency: 'off' | RepeatFrequency;
  /** 0 = Monday … 6 = Sunday. */
  weekdays: number[];
  ends: 'count' | 'until';
  count: number;
  /** YYYY-MM-DD */
  until: string;
}

export const emptyRepeat = (): RepeatDraft => ({ frequency: 'off', weekdays: [], ends: 'count', count: 7, until: '' });

/** Monday-first weekday of a local date (JS: 0 = Sunday). */
export const mondayFirst = (d: Date) => (d.getDay() + 6) % 7;

/**
 * The dates a rule makes, in local time, starting with the first post (always included, like the server).
 * Mirrors app/services/post_calendar/series.py `expand` closely enough for the preview; the server's answer is final.
 */
export function expandDates(draft: RepeatDraft, first: Date, cap = REPEAT_MAX + 1): Date[] {
  if (draft.frequency === 'off' || Number.isNaN(first.getTime())) return [first];
  const out = [first];
  const last = draft.ends === 'until' && draft.until ? new Date(`${draft.until}T23:59:59`) : null;
  const want = draft.ends === 'count' ? draft.count : Infinity;
  const cursor = new Date(first);
  for (let guard = 0; guard < 800 && out.length < Math.min(want, cap); guard++) {
    cursor.setDate(cursor.getDate() + 1);
    if (last && cursor > last) break;
    const wd = mondayFirst(cursor);
    if (draft.frequency === 'weekdays' && wd > 4) continue;
    if (draft.frequency === 'weekly' && !draft.weekdays.includes(wd)) continue;
    out.push(new Date(cursor));
  }
  return out;
}

/** Problems with the draft, as English keys for t() (empty = fine). */
export function repeatProblems(draft: RepeatDraft, first: Date): string[] {
  if (draft.frequency === 'off') return [];
  const out: string[] = [];
  if (draft.frequency === 'weekly' && draft.weekdays.length === 0) out.push(msg('Pick at least one day of the week.'));
  if (draft.ends === 'count' && (!Number.isInteger(draft.count) || draft.count < REPEAT_MIN || draft.count > REPEAT_MAX))
    out.push(msg('A repeat makes 2 to 90 posts.'));
  if (draft.ends === 'until') {
    if (!draft.until) out.push(msg('Choose when the repeat ends.'));
    else if (new Date(`${draft.until}T23:59:59`) < first) out.push(msg('The end date is before the first post.'));
  }
  if (!out.length) {
    const n = expandDates(draft, first).length;
    if (n < REPEAT_MIN) out.push(msg('A repeat makes 2 to 90 posts.'));
    if (n > REPEAT_MAX) out.push(msg('That makes more than 90 posts. Choose an earlier end date.'));
  }
  return out;
}

/** The rule the server takes, or null for a single post. */
export function toRule(draft: RepeatDraft): RepeatRule | null {
  if (draft.frequency === 'off') return null;
  return {
    frequency: draft.frequency,
    ...(draft.frequency === 'weekly' ? { weekdays: [...draft.weekdays].sort() } : {}),
    ...(draft.ends === 'count' ? { count: draft.count } : { until: draft.until }),
  };
}
