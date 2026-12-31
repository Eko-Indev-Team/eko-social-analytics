import { useId } from 'react';
import { SegmentedControl, TextInput, Toggle } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { msg, useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { DEFAULT_FIRST_COMMENT, FIRST_COMMENT_MAX, REPEAT_MAX, REPEAT_MIN } from '@/services/postCalendar';
import type { FirstCommentInput } from '@/types/postCalendar';
import { expandDates, type RepeatDraft } from './repeat';

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

/** Monday-first short day names. */
export const WEEKDAYS = [msg('Mon'), msg('Tue'), msg('Wed'), msg('Thu'), msg('Fri'), msg('Sat'), msg('Sun')];

/**
 * "Repeat": daily, weekdays or weekly on chosen days, ending on a date or after N posts. Dates beyond Meta's scheduling
 * window wait in NADIA and are handed to Meta later by the background job; the preview says so.
 */
export function RepeatControl({
  value,
  onChange,
  first,
  windowDays,
  accent,
}: {
  value: RepeatDraft;
  onChange: (next: RepeatDraft) => void;
  /** The first post's time (local), or null when not chosen yet. */
  first: Date | null;
  /** Meta's scheduling window for this platform (Facebook 30, Instagram 75 days). */
  windowDays: number;
  accent: string;
}) {
  const t = useT();
  const ids = useId();
  const set = (patch: Partial<RepeatDraft>) => onChange({ ...value, ...patch });
  const dates = first && value.frequency !== 'off' ? expandDates(value, first) : [];
  const waiting = dates.filter((d) => d.getTime() > Date.now() + windowDays * 86_400_000).length;
  const last = dates[dates.length - 1];

  return (
    <div className="space-y-2" data-testid="repeat-control">
      <span className="text-label-sm text-text-primary font-semibold flex items-center gap-1.5">
        <span style={{ color: accent }} className="inline-flex"><Icon name="event_repeat" className="text-[1rem]" /></span>
        {t('Repeat')}
      </span>
      <SegmentedControl
        ariaLabel={t('Repeat')}
        value={value.frequency}
        onChange={(frequency) => set({ frequency })}
        options={[
          { value: 'off', label: t('Does not repeat') },
          { value: 'daily', label: t('Daily') },
          { value: 'weekdays', label: t('Weekdays') },
          { value: 'weekly', label: t('Weekly') },
        ]}
      />
      {value.frequency !== 'off' && (
        <div className="rounded-xl border border-border-strong bg-surface-card-subtle p-3 space-y-3 animate-fade-in">
          {value.frequency === 'weekly' && (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label={t('Days of the week')}>
              {WEEKDAYS.map((d, i) => {
                const on = value.weekdays.includes(i);
                return (
                  <button
                    key={d}
                    type="button"
                    aria-pressed={on}
                    onClick={() => set({ weekdays: on ? value.weekdays.filter((w) => w !== i) : [...value.weekdays, i] })}
                    className={cn(
                      'h-8 min-w-[2.75rem] px-2 rounded-full text-label-md font-semibold border transition-all duration-150',
                      on ? 'text-white shadow-sm scale-105 border-transparent' : 'text-text-secondary border-border-strong hover:text-text-primary hover:border-border-focused',
                    )}
                    style={on ? { background: accent } : undefined}
                  >
                    {t(d)}
                  </button>
                );
              })}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3 text-body-sm text-text-primary">
            <span className="font-semibold">{t('Ends')}</span>
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="radio" name={`${ids}-ends`} checked={value.ends === 'count'} onChange={() => set({ ends: 'count' })} style={{ accentColor: accent }} />
              {t('After')}
              <TextInput
                type="number"
                aria-label={t('Number of posts')}
                className="w-20"
                min={REPEAT_MIN}
                max={REPEAT_MAX}
                value={Number.isNaN(value.count) ? '' : value.count}
                onFocus={() => set({ ends: 'count' })}
                onChange={(e) => set({ count: e.target.valueAsNumber, ends: 'count' })}
              />
              {t('posts')}
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="radio" name={`${ids}-ends`} checked={value.ends === 'until'} onChange={() => set({ ends: 'until' })} style={{ accentColor: accent }} />
              {t('On')}
              <TextInput
                type="date"
                aria-label={t('Last date')}
                className="w-auto"
                value={value.until}
                onFocus={() => set({ ends: 'until' })}
                onChange={(e) => set({ until: e.target.value, ends: 'until' })}
              />
            </label>
          </div>
          {first && dates.length > 1 && (
            <p className="text-[0.75rem] text-text-secondary flex items-start gap-1.5">
              <span style={{ color: accent }} className="inline-flex"><Icon name="calendar_month" className="text-[0.875rem] mt-0.5 shrink-0" /></span>
              <span>
                {t('{n} posts, the last on {date}.', { n: dates.length, date: last.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) })}{' '}
                {waiting > 0 &&
                  t('{n} of them are more than {days} days away: NADIA keeps them and sends them to Meta when they come within reach.', {
                    n: waiting,
                    days: windowDays,
                  })}
              </span>
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/** "Add website link as first comment": on by default, editable text, `{link}` = the tracked Kiosk link. */
export function FirstCommentControl({
  value,
  onChange,
  platform,
  accent,
}: {
  value: FirstCommentInput;
  onChange: (next: FirstCommentInput) => void;
  platform: 'facebook' | 'instagram';
  accent: string;
}) {
  const t = useT();
  const ids = useId();
  const text = value.text ?? DEFAULT_FIRST_COMMENT;
  return (
    <div className="rounded-xl border border-border-strong bg-surface-card-subtle p-3 space-y-2" data-testid="first-comment-control">
      <Toggle
        checked={value.enabled}
        onChange={(enabled) => onChange({ ...value, enabled })}
        label={
          <span className="flex items-center gap-1.5">
            <span style={{ color: accent }} className="inline-flex"><Icon name="add_link" className="text-[1rem]" /></span>
            {t('Add website link as first comment')}
          </span>
        }
        description={t('NADIA comments the Kiosk link right after the post goes live, so you can see which sign-ups came from it.')}
      />
      {value.enabled && (
        <div className="space-y-1.5 animate-fade-in">
          <label htmlFor={`${ids}-c`} className="sr-only">
            {t('Comment text')}
          </label>
          <textarea
            id={`${ids}-c`}
            rows={2}
            maxLength={FIRST_COMMENT_MAX}
            className={textareaCls}
            value={text}
            onChange={(e) => onChange({ ...value, text: e.target.value })}
          />
          <p className="text-[0.6875rem] text-text-tertiary">
            {t('{link} is replaced by the tracked kiosk.eko.in link (added at the end if you leave it out).', { link: '{link}' })}
          </p>
          {platform === 'instagram' && (
            <p className="text-[0.6875rem] text-warning flex items-start gap-1" role="note">
              <Icon name="info" className="text-[0.875rem] mt-px shrink-0" />
              {t('Links in Instagram comments cannot be tapped. Also put the link in your bio and say "link in bio" in the caption.')}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/** What the composers send: the default text is sent as empty so the server uses (and compliance-checks) its own copy. */
export function firstCommentBody(value: FirstCommentInput): FirstCommentInput {
  const text = (value.text ?? '').trim();
  return { enabled: value.enabled, ...(value.enabled && text && text !== DEFAULT_FIRST_COMMENT ? { text } : {}) };
}
