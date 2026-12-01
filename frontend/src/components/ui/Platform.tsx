import { useId, type ReactNode } from 'react';
import { msg, useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import type { LeadPlatform, Platform, PlatformFilter } from '@/types/platform';

/** Facebook brand blue. */
export const FACEBOOK_BLUE = '#1877F2';

/** English labels (msg-marked); translate with t() where shown. */
export const PLATFORM_LABEL: Record<Platform, string> = {
  facebook: msg('Facebook'),
  instagram: msg('Instagram'),
  both: msg('Facebook + Instagram'),
};

export const PLATFORM_FILTER_LABEL: Record<PlatformFilter, string> = {
  all: msg('All'),
  facebook: msg('Facebook'),
  instagram: msg('Instagram'),
};

/** Small Facebook "f" in a blue circle. Decorative unless `title` is given. */
export function FacebookIcon({ className, title }: { className?: string; title?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={cn('h-4 w-4 shrink-0', className)} role={title ? 'img' : undefined} aria-hidden={title ? undefined : true} aria-label={title}>
      <circle cx="12" cy="12" r="12" fill={FACEBOOK_BLUE} />
      <path fill="#fff" d="M13.4 19.5v-6.1h2.1l.3-2.4h-2.4V9.4c0-.7.2-1.2 1.2-1.2h1.3V6.1c-.2 0-1-.1-1.9-.1-1.9 0-3.1 1.1-3.1 3.2V11H8.8v2.4h2.1v6.1h2.5z" />
    </svg>
  );
}

/** Small Instagram camera glyph on the Instagram gradient. Decorative unless `title` is given. */
export function InstagramIcon({ className, title }: { className?: string; title?: string }) {
  const id = useId().replace(/:/g, '');
  return (
    <svg viewBox="0 0 24 24" className={cn('h-4 w-4 shrink-0', className)} role={title ? 'img' : undefined} aria-hidden={title ? undefined : true} aria-label={title}>
      <defs>
        <linearGradient id={`ig-${id}`} x1="0" y1="1" x2="1" y2="0">
          <stop offset="0" stopColor="#feda75" />
          <stop offset="0.3" stopColor="#fa7e1e" />
          <stop offset="0.55" stopColor="#d62976" />
          <stop offset="0.8" stopColor="#962fbf" />
          <stop offset="1" stopColor="#4f5bd5" />
        </linearGradient>
      </defs>
      <rect x="0" y="0" width="24" height="24" rx="6.5" fill={`url(#ig-${id})`} />
      <rect x="5.5" y="5.5" width="13" height="13" rx="4" fill="none" stroke="#fff" strokeWidth="1.8" />
      <circle cx="12" cy="12" r="3.1" fill="none" stroke="#fff" strokeWidth="1.8" />
      <circle cx="16.1" cy="7.9" r="0.95" fill="#fff" />
    </svg>
  );
}

/** One or two brand icons for a platform ("both" = both icons, overlapping slightly). */
export function PlatformIcons({ platform, className }: { platform: Platform | LeadPlatform | null | undefined; className?: string }) {
  if (platform === 'facebook') return <FacebookIcon className={className} />;
  if (platform === 'instagram') return <InstagramIcon className={className} />;
  if (platform === 'both')
    return (
      <span className="inline-flex items-center">
        <FacebookIcon className={cn('ring-2 ring-[var(--app-surface)] rounded-full', className)} />
        <InstagramIcon className={cn('-ml-1 ring-2 ring-[var(--app-surface)] rounded-[30%]', className)} />
      </span>
    );
  return null;
}

/**
 * Platform badge for rows and cards: icons plus a short label ("FB", "IG", "Both").
 * `iconOnly` keeps just the icons (the full label stays available to screen readers and as a tooltip).
 */
export function PlatformBadge({ platform, iconOnly, className }: { platform: Platform | LeadPlatform | null | undefined; iconOnly?: boolean; className?: string }) {
  const t = useT();
  if (!platform) return null;
  const full = t(PLATFORM_LABEL[platform]);
  const short = platform === 'facebook' ? 'FB' : platform === 'instagram' ? 'IG' : t('Both');
  return (
    <span
      title={full}
      className={cn(
        'inline-flex items-center gap-1 rounded-full whitespace-nowrap shrink-0',
        !iconOnly && 'border border-border-strong bg-surface-card-subtle pl-0.5 pr-2 py-0.5 text-[0.6875rem] font-semibold text-text-secondary',
        className,
      )}
    >
      <PlatformIcons platform={platform} className="h-3.5 w-3.5" />
      {!iconOnly && <span aria-hidden>{short}</span>}
      <span className="sr-only">{full}</span>
    </span>
  );
}

/**
 * All / Facebook / Instagram filter chips with optional counts (campaigns list, drafts, dashboard switch).
 * The active Facebook chip uses Facebook blue, the active Instagram chip the Instagram gradient.
 */
export function PlatformFilterChips({
  value,
  onChange,
  counts,
  ariaLabel,
  className,
}: {
  value: PlatformFilter;
  onChange: (v: PlatformFilter) => void;
  counts?: Partial<Record<PlatformFilter, number | null>>;
  ariaLabel?: string;
  className?: string;
}) {
  const t = useT();
  const options: PlatformFilter[] = ['all', 'facebook', 'instagram'];
  return (
    <div role="tablist" aria-label={ariaLabel ?? t('Filter by platform')} className={cn('inline-flex items-center gap-1.5 flex-wrap', className)}>
      {options.map((o) => {
        const active = o === value;
        const count = counts?.[o];
        return (
          <button
            key={o}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(o)}
            className={cn(
              'px-3 py-1.5 rounded-full text-label-md font-semibold flex items-center gap-1.5 shrink-0 transition-all border',
              !active && 'bg-surface-card border-border-strong text-text-secondary hover:text-text-primary',
              active && o === 'all' && 'bg-primary-container text-on-primary-container border-transparent shadow-sm',
              active && o === 'facebook' && 'text-white border-transparent shadow-sm',
              active && o === 'instagram' && 'ig-gradient text-white border-transparent shadow-sm',
            )}
            style={active && o === 'facebook' ? { background: FACEBOOK_BLUE } : undefined}
          >
            {o === 'facebook' && <FacebookIcon className={cn('h-3.5 w-3.5', active && 'ring-1 ring-white/70 rounded-full')} />}
            {o === 'instagram' && <InstagramIcon className={cn('h-3.5 w-3.5', active && 'ring-1 ring-white/70 rounded-[30%]')} />}
            <span>{t(PLATFORM_FILTER_LABEL[o])}</span>
            {count !== undefined && count !== null && (
              <span className={cn('px-1.5 rounded-full text-[0.6875rem] tnum', active ? 'bg-white/20' : 'text-text-tertiary')}>{count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

/** Wrapper that puts a brand-coloured edge on a card (Facebook blue, Instagram gradient, or both). */
export function PlatformEdge({ platform, children, className }: { platform: Platform | LeadPlatform; children: ReactNode; className?: string }) {
  return (
    <div className={cn('relative overflow-hidden', className)}>
      <span
        aria-hidden
        className={cn('pointer-events-none absolute inset-x-0 top-0 h-[3px]', platform === 'instagram' && 'ig-gradient')}
        style={
          platform === 'facebook'
            ? { background: FACEBOOK_BLUE }
            : platform === 'both'
              ? {
                  background: `linear-gradient(90deg, ${FACEBOOK_BLUE} 0%, ${FACEBOOK_BLUE} 45%, #d62976 70%, #962fbf 100%)`,
                }
              : undefined
        }
      />
      {children}
    </div>
  );
}

/**
 * "Facebook lead" / "Instagram lead" chip for lead rows and drawers. A lead from an Instagram ad placement is an
 * Instagram lead. When Meta did not say the platform the chip says "Platform not known" (never a guess).
 */
export function LeadPlatformChip({ platform, className }: { platform: LeadPlatform | null | undefined; className?: string }) {
  const t = useT();
  const label = platform === 'facebook' ? t('Facebook lead') : platform === 'instagram' ? t('Instagram lead') : t('Platform not known');
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[0.6875rem] font-semibold whitespace-nowrap',
        platform ? 'border-border-strong bg-surface-card-subtle text-text-secondary' : 'border-dashed border-border-strong text-text-tertiary',
        className,
      )}
      data-testid="lead-platform-chip"
    >
      {platform === 'facebook' && <FacebookIcon className="h-3.5 w-3.5" />}
      {platform === 'instagram' && <InstagramIcon className="h-3.5 w-3.5" />}
      {label}
    </span>
  );
}
