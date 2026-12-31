import type { CSSProperties, ReactNode } from 'react';
import { useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { Icon } from './Icon';
import { InfoTip } from './InfoTip';
import { Sparkline } from '@/components/charts/Sparkline';

export type KpiTone = 'teal' | 'gold' | 'success' | 'ai' | 'warning' | 'igOrange' | 'igPink' | 'igPurple' | 'facebook';

/** One accent colour per tone; the card's tint, glow, icon and top line are all mixed from it. */
const TONE_HEX: Record<KpiTone, string> = {
  teal: '#0ea5e9',
  gold: '#f5b82e',
  success: '#10b981',
  ai: '#8b5cf6',
  warning: '#f97316',
  igOrange: '#fb923c',
  igPink: '#ec4899',
  igPurple: '#a855f7',
  facebook: '#1877F2',
};

/** Gradient background of each tone in the `gradient` look (classes in styles/index.css). */
const TONE_GRAD: Record<KpiTone, string> = {
  teal: 'grad-teal',
  gold: 'grad-amber',
  success: 'grad-emerald',
  ai: 'grad-violet',
  warning: 'grad-orange',
  igOrange: 'grad-orange',
  igPink: 'grad-fuchsia',
  igPurple: 'grad-violet',
  facebook: 'grad-blue',
};

/** `tint`: the app's light-tinted tile. `gradient`: a 3D gradient card with white text. `glass`: a translucent tile
 * for inside a gradient card. */
export type KpiVariant = 'tint' | 'gradient' | 'glass';

const mix = (pct: number, base = 'var(--app-surface)') => `color-mix(in srgb, var(--kpi-tone) ${pct}%, ${base})`;

/** Progress-bar / icon colour of a glass tile (the "progress tiles" look): mint, sky, amber or pink by tone. */
const TONE_TILE: Record<KpiTone, string> = {
  teal: '#7dd3fc',
  gold: '#fbbf24',
  success: '#6ee7b7',
  ai: '#f472b6',
  warning: '#fbbf24',
  igOrange: '#fbbf24',
  igPink: '#f472b6',
  igPurple: '#f472b6',
  facebook: '#7dd3fc',
};

/**
 * Number card. Default look (`gradient`, DISHA's colours): 3D gradient card, gold icon chip, big number, a green/red
 * change chip with an arrow when there is a change, and a sparkline when the caller passes a real daily series.
 * `glass`: a translucent tile for inside a gradient panel (icon + label, share % on the right and a thin bar when the
 * caller passes a real share). `tint`: the older light tile.
 * `label` is English source text and is translated here; `hint` becomes an (i) tooltip instead of extra lines.
 */
export function KpiCard({
  label,
  value,
  delta,
  deltaLabel,
  footnote,
  hint,
  icon,
  tone = 'teal',
  highlight,
  className,
  onClick,
  variant = 'gradient',
  trend,
  share,
}: {
  label: string;
  value: ReactNode;
  /** Percent change; positive renders green, negative red. */
  delta?: number;
  deltaLabel?: string;
  footnote?: ReactNode;
  hint?: string;
  icon?: string;
  tone?: KpiTone;
  highlight?: boolean;
  className?: string;
  onClick?: () => void;
  variant?: KpiVariant;
  /** Real daily values for this number (gradient look): drawn as a sparkline. Never pass a made-up series. */
  trend?: number[];
  /** Real share in percent (glass look): shown on the right with a thin bar. */
  share?: number | null;
}) {
  const t = useT();
  const positive = (delta ?? 0) >= 0;
  const Wrapper = onClick ? 'button' : 'div';
  const hintEl =
    hint &&
    (onClick ? (
      <span title={t(hint)} className="flex text-text-secondary">
        <Icon name="info" className="text-[1rem]" />
      </span>
    ) : (
      <InfoTip text={t(hint)} className="[&>button]:text-text-secondary [&>button:hover]:text-white" />
    ));
  if (variant === 'glass') {
    const color = TONE_TILE[tone];
    const hasShare = share !== undefined && share !== null && Number.isFinite(share);
    return (
      <Wrapper
        type={onClick ? 'button' : undefined}
        onClick={onClick}
        style={{ '--kpi-tone': highlight ? '#e11d48' : TONE_HEX[tone] } as CSSProperties}
        className={cn('kpi-card kpi-fit group/kpi relative text-left flex flex-col min-w-0 on-grad glass p-3.5 gap-1.5', onClick && 'cursor-pointer', className)}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 min-w-0 leading-tight text-[0.875rem] font-semibold text-text-secondary break-words">
            {icon && (
              <span aria-hidden className="flex shrink-0" style={{ color }}>
                <Icon name={icon} className="text-[1.125rem]" />
              </span>
            )}
            <span className="min-w-0">{t(label)}</span>
            {hintEl}
          </span>
          {hasShare && (
            <span className="font-bold tnum text-[0.875rem] shrink-0" style={{ color }}>
              {share! < 10 ? share!.toFixed(1) : Math.round(share!)}%
            </span>
          )}
        </div>
        <span className={cn('font-heading font-extrabold leading-none tracking-tight tnum kpi-glass-value mt-0.5', value === '—' ? 'text-slate-400' : 'text-white')}>{value}</span>
        {hasShare && (
          <span aria-hidden className="block h-1.5 overflow-hidden rounded-[9999px] mt-1" style={{ background: 'rgba(255,255,255,0.15)' }}>
            <span className="block h-full rounded-[9999px]" style={{ width: `${Math.min(100, Math.max(0, share!))}%`, background: color }} />
          </span>
        )}
        {(delta !== undefined || footnote) && (
          <span className="text-[0.75rem] text-text-secondary">
            {delta !== undefined && `${positive ? '▲' : '▼'} ${Math.abs(delta).toFixed(1)}% `}
            {footnote}
          </span>
        )}
      </Wrapper>
    );
  }
  if (variant === 'gradient')
    return (
      <Wrapper
        type={onClick ? 'button' : undefined}
        onClick={onClick}
        style={{ '--kpi-tone': highlight ? '#e11d48' : TONE_HEX[tone] } as CSSProperties}
        className={cn(
          'kpi-card kpi-fit group/kpi relative text-left flex flex-col min-w-0 on-grad card3d p-5 gap-3 transition-transform duration-200 hover:-translate-y-1',
          highlight ? 'grad-crimson' : TONE_GRAD[tone],
          onClick && 'cursor-pointer',
          className,
        )}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 min-w-0 leading-tight font-bold text-[1rem]">
            <span className="min-w-0">{t(label)}</span>
            {hintEl}
          </span>
          {icon && (
            <span aria-hidden className="grad-icon grad-icon-gold !w-10 !h-10">
              <Icon name={icon} className="text-[1.375rem] text-[#2a1700]" />
            </span>
          )}
        </div>
        <div className="flex items-end justify-between gap-3 min-w-0">
          <span className="font-heading font-extrabold leading-none tracking-tight tnum text-white kpi-grad-value min-w-0">{value}</span>
          {trend && trend.length > 1 && <Sparkline values={trend} width={104} height={38} />}
        </div>
        {(delta !== undefined || footnote) && (
          <div className="flex flex-wrap items-center gap-2">
            {delta !== undefined && (
              <span
                className="inline-flex items-center gap-0.5 rounded-[14px] px-2.5 py-[0.3rem] text-[0.8125rem] font-semibold tnum"
                style={positive ? { background: 'rgba(16,185,129,0.28)', color: '#bbf7d0' } : { background: 'rgba(244,63,94,0.3)', color: '#fecdd3' }}
                title={deltaLabel ? t(deltaLabel) : undefined}
              >
                <Icon name={positive ? 'arrow_upward' : 'arrow_downward'} className="text-[0.875rem]" />
                {Math.abs(delta).toFixed(1)}%
                {deltaLabel && <span className="font-medium opacity-90 ml-1">{t(deltaLabel)}</span>}
              </span>
            )}
            {footnote && <span className="grad-chip">{footnote}</span>}
          </div>
        )}
      </Wrapper>
    );
  return (
    <Wrapper
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      style={
        {
          '--kpi-tone': TONE_HEX[highlight ? 'gold' : tone],
          background: `radial-gradient(120% 90% at 100% 0%, ${mix(14)} 0%, var(--app-surface) 60%)`,
          borderColor: highlight ? mix(70) : mix(22, 'var(--app-border-strong)'),
        } as CSSProperties
      }
      className={cn(
        'group/kpi relative overflow-hidden text-left border rounded-2xl p-4 flex flex-col gap-3',
        'shadow-card transition-all duration-200',
        'kpi-card hover:-translate-y-1',
        onClick && 'cursor-pointer',
        className,
      )}
    >
      {/* Decorative: a thin tone-coloured line on top and a soft glow in the corner. */}
      <span aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[3px]" style={{ background: `linear-gradient(90deg, var(--kpi-tone), ${mix(0, 'transparent')})` }} />
      <span
        aria-hidden
        className="pointer-events-none absolute -top-10 -right-10 h-28 w-28 rounded-[9999px] blur-2xl opacity-25 transition-opacity duration-200 group-hover/kpi:opacity-40"
        style={{ background: 'var(--kpi-tone)' }}
      />
      <div className="relative flex items-center gap-2.5">
        {icon && (
          <span
            className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0 ring-1"
            style={{ background: `linear-gradient(135deg, ${mix(30)} 0%, ${mix(10)} 100%)`, color: 'var(--kpi-tone)', ['--tw-ring-color' as string]: mix(35) }}
          >
            <Icon name={icon} className="text-[1.25rem]" />
          </span>
        )}
        <span className="text-body-sm font-medium text-text-secondary leading-tight">{t(label)}</span>
        {hint &&
          (onClick ? (
            // The whole card is a button here, so the hint is a plain tooltip rather than a nested (i) button.
            <span title={t(hint)} className="ml-auto text-text-tertiary flex">
              <Icon name="info" className="text-[1rem]" />
            </span>
          ) : (
            <InfoTip text={t(hint)} className="ml-auto" />
          ))}
      </div>
      <div className="relative flex items-end justify-between gap-2 flex-wrap">
        <span className="font-heading text-[2rem] leading-none font-extrabold tracking-tight text-text-primary tnum">{value}</span>
        {delta !== undefined && (
          <span
            className={cn(
              'text-[0.6875rem] font-semibold flex items-center gap-0.5 rounded-full px-2 py-0.5',
              positive ? 'bg-status-active-subtle text-status-active' : 'bg-error-container text-error',
            )}
            title={deltaLabel ? t(deltaLabel) : undefined}
          >
            <Icon name={positive ? 'arrow_upward' : 'arrow_downward'} className="text-[0.75rem]" />
            {Math.abs(delta).toFixed(1)}%
          </span>
        )}
      </div>
      {footnote && <span className="relative text-[0.75rem] text-text-tertiary -mt-1">{footnote}</span>}
    </Wrapper>
  );
}
