import { cn } from '@/lib/format';
import { msg, useT } from '@/i18n/I18nContext';
import type { AdFormat } from '@/types/adStudio';

const FORMATS: { id: AdFormat; title: string; blurb: string; accent: string; ring: string }[] = [
  { id: 'image', title: msg('Single image'), blurb: msg('One photo. Simple and fast to make.'), accent: 'from-sky-400 via-blue-500 to-indigo-500', ring: 'ring-sky-400/60' },
  { id: 'video', title: msg('Single video'), blurb: msg('Motion stops the scroll. Pick your own thumbnail.'), accent: 'from-rose-400 via-fuchsia-500 to-purple-500', ring: 'ring-fuchsia-400/60' },
  { id: 'carousel', title: msg('Carousel'), blurb: msg('2 to 10 swipeable cards, each with its own headline and link.'), accent: 'from-amber-300 via-orange-400 to-rose-500', ring: 'ring-amber-400/60' },
];

/** Little illustrations (pure SVG, theme-safe) so each format reads at a glance. */
function Illustration({ format }: { format: AdFormat }) {
  if (format === 'image')
    return (
      <svg viewBox="0 0 96 64" className="w-full h-full" aria-hidden>
        <rect x="18" y="6" width="60" height="52" rx="8" fill="white" fillOpacity="0.92" />
        <circle cx="36" cy="22" r="6" fill="#fbbf24" />
        <path d="M22 52 L42 32 L54 44 L62 36 L74 52 Z" fill="#3b82f6" fillOpacity="0.85" />
      </svg>
    );
  if (format === 'video')
    return (
      <svg viewBox="0 0 96 64" className="w-full h-full" aria-hidden>
        <rect x="18" y="6" width="60" height="52" rx="8" fill="white" fillOpacity="0.92" />
        <circle cx="48" cy="30" r="13" fill="#c026d3" fillOpacity="0.9" />
        <path d="M44 23 L56 30 L44 37 Z" fill="white" />
        <rect x="26" y="49" width="44" height="3" rx="1.5" fill="#e9d5ff" />
        <rect x="26" y="49" width="20" height="3" rx="1.5" fill="#c026d3" />
      </svg>
    );
  return (
    <svg viewBox="0 0 96 64" className="w-full h-full" aria-hidden>
      <rect x="4" y="12" width="34" height="40" rx="6" fill="white" fillOpacity="0.55" />
      <rect x="31" y="8" width="34" height="48" rx="6" fill="white" fillOpacity="0.95" />
      <rect x="58" y="12" width="34" height="40" rx="6" fill="white" fillOpacity="0.55" />
      <rect x="36" y="14" width="24" height="22" rx="4" fill="#fb923c" />
      <rect x="36" y="40" width="20" height="3" rx="1.5" fill="#f97316" />
      <rect x="36" y="46" width="14" height="3" rx="1.5" fill="#fdba74" />
    </svg>
  );
}

/** Big visual cards for the ad format: single image, single video or carousel. A radio group (arrow keys work). */
export function FormatPicker({ value, onChange, disabled }: { value: AdFormat; onChange: (f: AdFormat) => void; disabled?: boolean }) {
  const t = useT();
  return (
    <div role="radiogroup" aria-label={t('Ad format')} className="grid gap-3 sm:grid-cols-3">
      {FORMATS.map((f, i) => {
        const on = value === f.id;
        return (
          <button
            key={f.id}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={disabled}
            tabIndex={on ? 0 : -1}
            onClick={() => onChange(f.id)}
            onKeyDown={(e) => {
              const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
              if (step) {
                e.preventDefault();
                onChange(FORMATS[(i + step + FORMATS.length) % FORMATS.length].id);
              }
            }}
            className={cn(
              'group relative text-left rounded-2xl border p-3 bg-surface-card transition-all duration-300 ease-out',
              'hover:-translate-y-1 hover:shadow-[0_18px_40px_-18px_rgba(15,23,42,0.45)] focus-visible:outline-none focus-visible:ring-4 disabled:opacity-60 disabled:hover:translate-y-0',
              on ? cn('border-transparent ring-2 shadow-[0_20px_44px_-20px_rgba(99,102,241,0.55)]', f.ring) : 'border-border-strong',
            )}
          >
            <div className={cn('relative h-24 rounded-xl bg-gradient-to-br overflow-hidden p-2 transition-transform duration-500 group-hover:scale-[1.02]', f.accent)}>
              <div className="absolute -right-6 -top-6 h-20 w-20 rounded-full bg-white/20 blur-xl" aria-hidden />
              <Illustration format={f.id} />
            </div>
            <div className="mt-3 flex items-start justify-between gap-2">
              <div>
                <p className="font-heading font-semibold text-text-primary">{t(f.title)}</p>
                <p className="text-[0.75rem] leading-snug text-text-tertiary mt-0.5">{t(f.blurb)}</p>
              </div>
              <span
                className={cn(
                  'mt-0.5 h-5 w-5 shrink-0 rounded-full border-2 grid place-items-center transition-colors',
                  on ? 'border-transparent bg-gradient-to-br text-white ' + f.accent : 'border-border-strong',
                )}
                aria-hidden
              >
                {on && (
                  <svg viewBox="0 0 12 12" className="h-3 w-3">
                    <path d="M2.5 6.2 L5 8.5 L9.5 3.5" stroke="currentColor" strokeWidth="1.8" fill="none" strokeLinecap="round" />
                  </svg>
                )}
              </span>
            </div>
          </button>
        );
      })}
    </div>
  );
}
