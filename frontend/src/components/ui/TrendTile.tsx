import type { CSSProperties, ReactNode } from 'react';
import { Sparkline } from '@/components/charts/Sparkline';
import { useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { Icon } from './Icon';
import { InfoTip } from './InfoTip';

/** DISHA gradient of a trend tile (classes in styles/index.css). */
export type TrendGrad = 'grad-teal' | 'grad-crimson' | 'grad-orange' | 'grad-violet' | 'grad-emerald' | 'grad-amber' | 'grad-fuchsia' | 'grad-blue';

/**
 * Trend tile (sample 2 on /dashboard/samples): DISHA gradient card, gold icon chip, big number with a sparkline beside
 * it, and a green/red change chip ("↑ 18.3% vs last month"). The sparkline is drawn only from a real day-by-day series
 * (`trend`); the chip only when there is a real change (`delta`). `label` is English source text, translated here.
 */
export function TrendTile({
  label,
  value,
  icon,
  grad = 'grad-teal',
  glow = '#0ea5e9',
  trend,
  delta,
  deltaLabel,
  footnote,
  hint,
  onClick,
  className,
}: {
  label: string;
  value: ReactNode;
  icon?: string;
  grad?: TrendGrad;
  /** Hover glow colour (`--kpi-tone`). */
  glow?: string;
  /** Real day-by-day values of this number. Never pass a made-up series. */
  trend?: number[];
  /** Percent change; up renders green, down red. */
  delta?: number | null;
  deltaLabel?: string;
  footnote?: ReactNode;
  hint?: string;
  onClick?: () => void;
  className?: string;
}) {
  const t = useT();
  const Wrapper = onClick ? 'button' : 'div';
  const hasDelta = delta !== undefined && delta !== null && Number.isFinite(delta);
  const up = (delta ?? 0) >= 0;
  return (
    <Wrapper
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      style={{ '--kpi-tone': glow } as CSSProperties}
      className={cn(
        'kpi-card kpi-fit trend-tile group/kpi relative text-left flex flex-col min-w-0 on-grad card3d p-5 gap-3 transition-transform duration-200 hover:-translate-y-1',
        grad,
        onClick && 'cursor-pointer',
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 min-w-0 leading-tight font-bold text-[1rem]">
          <span className="min-w-0 break-words">{t(label)}</span>
          {hint &&
            (onClick ? (
              // The whole tile is a button here, so the hint is a plain tooltip rather than a nested (i) button.
              <span title={t(hint)} className="flex text-text-secondary">
                <Icon name="info" className="text-[1rem]" />
              </span>
            ) : (
              <InfoTip text={t(hint)} className="[&>button]:text-text-secondary [&>button:hover]:text-white" />
            ))}
        </span>
        {icon && (
          <span aria-hidden className="grad-icon grad-icon-gold !w-10 !h-10">
            <Icon name={icon} className="text-[1.3rem] text-[#2a1700]" />
          </span>
        )}
      </div>
      <div className="flex items-end justify-between gap-3 min-w-0">
        <span className={cn('font-heading font-extrabold leading-none tracking-tight tnum kpi-grad-value min-w-0', value === '—' ? 'text-white/70' : 'text-white')}>{value}</span>
        {trend && trend.length > 1 && <Sparkline values={trend} />}
      </div>
      {(hasDelta || footnote) && (
        <div className="flex flex-wrap items-center gap-2">
          {hasDelta && <DeltaChip delta={delta!} label={deltaLabel} up={up} />}
          {footnote && <span className="grad-chip">{footnote}</span>}
        </div>
      )}
    </Wrapper>
  );
}

function DeltaChip({ delta, label, up }: { delta: number; label?: string; up: boolean }) {
  const t = useT();
  return (
    <span
      className="self-start inline-flex items-center gap-1 rounded-[14px] px-2.5 py-1 text-[0.8125rem] font-semibold tnum"
      style={{ background: up ? 'rgba(16,185,129,0.28)' : 'rgba(244,63,94,0.28)', color: up ? '#bbf7d0' : '#fecdd3' }}
    >
      <Icon name={up ? 'arrow_upward' : 'arrow_downward'} className="text-[0.9rem]" />
      {Math.abs(delta).toFixed(1)}%{label && <span className="font-medium"> {t(label)}</span>}
    </span>
  );
}

const ROW_COLS = { 2: 'sm:grid-cols-2', 3: 'sm:grid-cols-2 xl:grid-cols-3', 4: 'sm:grid-cols-2 xl:grid-cols-4' } as const;

/** Grid for a row of trend tiles (`cols` on wide screens, default 4): wraps to one column on phones. */
export function TrendRow({ children, className, testId, cols = 4 }: { children: ReactNode; className?: string; testId?: string; cols?: 2 | 3 | 4 }) {
  return (
    <div className={cn('grid grid-cols-1 gap-4', ROW_COLS[cols], className)} data-testid={testId}>
      {children}
    </div>
  );
}
