import { Badge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { msg, useT } from '@/i18n/I18nContext';
import type { ActionSummaryProps } from './AdsActionSummary';

/** Inbox summaries for the agents added on 2026-12-24: lead_catcher (private reply), content_calendar (weekly plan) and alert meta tiles. */

const str = (v: unknown): string => (v === null || v === undefined ? '' : String(v));
const LANGUAGE: Record<string, string> = { en: msg('English'), hi: msg('Hindi'), hinglish: msg('Hinglish') };

/** Hours left in Instagram's 7-day private-reply window, from the comment time. */
function windowLeft(createdAt: unknown): number | null {
  const at = new Date(str(createdAt)).getTime();
  if (Number.isNaN(at)) return null;
  return Math.max(0, Math.round((at + 7 * 24 * 3600_000 - Date.now()) / 3600_000));
}

/** lead_catcher: the comment, then where the private reply lands, with the 7-day window and the PIN code found. */
export function PrivateReplySummary({ payload }: ActionSummaryProps) {
  const t = useT();
  const original = (payload.originalComment ?? {}) as Record<string, unknown>;
  const left = windowLeft(original.createdAt);
  return (
    <div className="rounded-xl border border-border-strong bg-slate-950/50 p-3 space-y-2" data-testid="private-reply-summary">
      <div className="flex flex-wrap items-center gap-2 text-[0.75rem] text-text-tertiary">
        <Icon name="photo_camera" className="text-[1rem]" />
        <span className="font-semibold text-text-secondary">{t('Instagram comment')}</span>
        {original.account ? <span>· {str(original.account)}</span> : null}
        {original.author ? <span>· @{str(original.author)}</span> : null}
        {typeof payload.language === 'string' && <Badge tone="neutral">{t(LANGUAGE[payload.language] ?? payload.language)}</Badge>}
        {typeof payload.pinCode === 'string' && payload.pinCode && (
          <Badge tone="active" icon="location_on">
            {t('PIN {pin}', { pin: payload.pinCode })}
          </Badge>
        )}
      </div>
      <blockquote className="border-l-2 border-sky-400 pl-3 text-body-sm text-text-primary whitespace-pre-line" data-testid="original-comment">
        {str(original.text)}
      </blockquote>
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[0.75rem] text-text-secondary">
        <span className="inline-flex items-start gap-1.5">
          <Icon name="lock" className="text-[0.9rem] text-gold mt-px" />
          {t('Goes privately to their Instagram inbox, once. Instagram allows this only within 7 days of the comment.')}
        </span>
        {left !== null && (
          <Badge tone={left < 24 ? 'amber' : 'neutral'} icon="schedule">
            {left > 0 ? t('{hours} h left', { hours: left }) : t('Window closed')}
          </Badge>
        )}
      </p>
    </div>
  );
}

interface PlanDay {
  date?: string;
  dayLabel?: string;
  time?: string;
  platform?: string;
  format?: string;
  theme?: string;
  idea?: string;
  reusePermalink?: string | null;
}

/** content_calendar: the week as a calendar strip, one tile per post. */
export function ContentPlanSummary({ payload }: ActionSummaryProps) {
  const t = useT();
  const days = (Array.isArray(payload.days) ? payload.days : []) as PlanDay[];
  const formats = (Array.isArray(payload.topFormats) ? payload.topFormats : []) as { format: string; avgRate: number; posts: number }[];
  if (!days.length) return null;
  return (
    <div className="space-y-3" data-testid="content-plan-summary">
      {formats.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-[0.75rem] text-text-tertiary">
          <span className="font-semibold uppercase tracking-wide text-[0.6875rem]">{t('What works')}</span>
          {formats.map((f, i) => (
            <Badge key={f.format} tone={i === 0 ? 'amber' : 'neutral'} icon={i === 0 ? 'star' : undefined}>
              {f.format.replace(/_/g, ' ').toLowerCase()} · {f.avgRate}%
            </Badge>
          ))}
        </div>
      )}
      <ol className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-2">
        {days.map((d, i) => {
          const ig = d.platform === 'instagram';
          return (
            <li key={`${d.date}-${d.platform}-${i}`} className="rounded-xl border border-border-strong bg-slate-950/50 p-3 flex gap-3">
              <div className="flex flex-col items-center justify-center rounded-lg bg-slate-800 min-w-[3.25rem] py-1.5">
                <span className="text-[0.6875rem] font-semibold uppercase text-text-tertiary">{d.dayLabel}</span>
                <span className="font-heading text-[1.25rem] leading-6 font-bold text-text-primary tnum">{str(d.date).slice(8, 10)}</span>
                <span className="text-[0.6875rem] text-text-tertiary tnum">{d.time}</span>
              </div>
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={ig ? 'ai' : 'completed'} icon={ig ? 'photo_camera' : 'thumb_up'}>
                    {ig ? t('Instagram') : t('Facebook')}
                  </Badge>
                  {d.format && <span className="text-[0.6875rem] text-text-tertiary uppercase">{d.format.replace(/_/g, ' ').toLowerCase()}</span>}
                </div>
                <p className="text-label-md font-semibold text-text-primary">{d.theme}</p>
                <p className="text-[0.75rem] text-text-secondary leading-snug">{d.idea}</p>
                {d.reusePermalink && (
                  <a href={d.reusePermalink} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-[0.75rem] text-sky-400 hover:underline">
                    <Icon name="replay" className="text-[0.9rem]" />
                    {t('Re-use a top post')}
                  </a>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

/** Alerts (ops_watchdog, follow_through): the numbers as tiles above the editable title and message. */
export function AlertMetaSummary({ payload }: ActionSummaryProps) {
  const meta = (Array.isArray(payload.meta) ? payload.meta : []) as { label: string; value: unknown }[];
  if (!meta.length) return null;
  return (
    <div className="flex flex-wrap gap-2" data-testid="alert-meta">
      {meta.slice(0, 4).map((m) => (
        <div key={m.label} className="rounded-lg border border-border-strong bg-slate-950/50 px-3 py-2 min-w-[7.5rem]">
          <p className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{m.label}</p>
          <p className="font-heading text-[1.125rem] font-bold text-text-primary tnum truncate max-w-[14rem]">{str(m.value)}</p>
        </div>
      ))}
    </div>
  );
}
