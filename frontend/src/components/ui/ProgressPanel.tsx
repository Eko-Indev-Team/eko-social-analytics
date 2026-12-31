import type { ReactNode } from 'react';
import { useT } from '@/i18n/I18nContext';
import { cn, formatPercent } from '@/lib/format';
import { Icon } from './Icon';
import { InfoTip } from './InfoTip';

/** Bar / percent colours of progress tiles (sample 1 on /dashboard/samples). */
export const TILE_COLORS = { mint: '#6ee7b7', sky: '#7dd3fc', amber: '#fbbf24', pink: '#f472b6' } as const;
export type TileColor = keyof typeof TILE_COLORS;

const WHITE = '#ffffff';

/** "12%" / "4.5%" (one decimal under 10); "—" without a value. */
export const shareText = (v: number | null | undefined) => (v === null || v === undefined || !Number.isFinite(v) ? '—' : formatPercent(v, v < 10 ? 1 : 0));

/** Part of a whole in percent; null when either side is missing or the whole is 0. */
export const shareOf = (part: number | null | undefined, whole: number | null | undefined) =>
  part !== null && part !== undefined && whole ? (part / whole) * 100 : null;

const COLS: Record<number, string> = { 1: '', 2: 'sm:grid-cols-2', 3: 'sm:grid-cols-2 xl:grid-cols-3', 4: 'sm:grid-cols-2 xl:grid-cols-4', 5: 'sm:grid-cols-3 xl:grid-cols-5' };

/**
 * Progress panel (sample 1 on /dashboard/samples): one deep-teal 3D panel holding glass progress tiles, with an
 * optional header (gold icon chip, gold eyebrow and the whole the shares are taken of). `title` is English source text.
 */
export function ProgressPanel({
  title,
  icon = 'donut_large',
  total,
  children,
  count,
  testId,
  className,
}: {
  title?: string;
  icon?: string;
  /** The whole (e.g. all leads), shown big under the title. */
  total?: ReactNode;
  children: ReactNode;
  /** Number of tiles, for the columns on wide screens (default 4, at most 5). */
  count?: number;
  testId?: string;
  className?: string;
}) {
  const t = useT();
  const cols = COLS[Math.min(5, Math.max(1, count ?? 4))];
  return (
    <section className={cn('grad-panel card3d on-grad progress-panel p-5 sm:p-6 space-y-4 min-w-0', className)} data-testid={testId} aria-label={title ? t(title) : undefined}>
      {title && (
        <div className="flex items-center gap-3">
          <span aria-hidden className="grad-icon grad-icon-gold" style={{ width: 40, height: 40 }}>
            <Icon name={icon} className="text-[1.3rem]" />
          </span>
          <div className="min-w-0">
            <p className="panel-eyebrow">{t(title)}</p>
            {total !== undefined && (
              <p className="font-heading font-extrabold text-[1.5rem] leading-tight tnum" style={{ color: WHITE }}>
                {total}
              </p>
            )}
          </div>
        </div>
      )}
      <div className={cn('grid grid-cols-1 gap-3', cols)}>{children}</div>
    </section>
  );
}

/**
 * Progress tile (a glass tile inside a ProgressPanel): icon + label on the left, the share in colour on the right, the
 * big number, a thin bar of the share and a small caption ("Share of all leads"). Only pass a real share; without one
 * no percent or bar is drawn. Keeps the `kpi-card` class of the number cards.
 */
export function ProgressTile({
  label,
  value,
  icon,
  share,
  color = 'mint',
  caption,
  hint,
  onClick,
  className,
  shareInValue,
}: {
  label: string;
  value: ReactNode;
  icon?: string;
  /** Real share in percent (0–100). */
  share?: number | null;
  /** The big number already is the percent: draw the bar only, not the percent again on the right. */
  shareInValue?: boolean;
  /** One of the sample's four colours, or a hex colour. */
  color?: TileColor | (string & {});
  caption?: ReactNode;
  hint?: string;
  onClick?: () => void;
  className?: string;
}) {
  const t = useT();
  const c = color in TILE_COLORS ? TILE_COLORS[color as TileColor] : color;
  const has = share !== undefined && share !== null && Number.isFinite(share);
  const Wrapper = onClick ? 'button' : 'div';
  return (
    <Wrapper
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      className={cn('kpi-card kpi-fit progress-tile glass p-4 flex flex-col gap-2 min-w-0 text-left', onClick && 'cursor-pointer hover:bg-white/10 transition-colors', className)}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2 min-w-0 text-[0.875rem] font-semibold" style={{ color: 'rgba(255,255,255,0.92)' }}>
          {icon && (
            <span aria-hidden className="flex shrink-0" style={{ color: c }}>
              <Icon name={icon} className="text-[1.25rem]" />
            </span>
          )}
          <span className="min-w-0 break-words">{t(label)}</span>
          {hint &&
            (onClick ? (
              <span title={t(hint)} className="flex shrink-0" style={{ color: 'rgba(255,255,255,0.75)' }}>
                <Icon name="info" className="text-[1rem]" />
              </span>
            ) : (
              <InfoTip text={t(hint)} className="[&>button]:text-white/75 [&>button:hover]:text-white" />
            ))}
        </span>
        {has && !shareInValue && (
          <span className="font-bold tnum text-[0.9375rem] shrink-0" style={{ color: c }}>
            {shareText(share)}
          </span>
        )}
      </div>
      <span className="font-heading font-extrabold text-[1.75rem] leading-none tracking-tight tnum" style={{ color: value === '—' ? 'rgba(255,255,255,0.7)' : WHITE }}>
        {value}
      </span>
      {has && <ProgressBar pct={share!} color={c} />}
      {caption && (
        <span className="text-[0.75rem]" style={{ color: 'rgba(255,255,255,0.75)' }}>
          {caption}
        </span>
      )}
    </Wrapper>
  );
}

function ProgressBar({ pct, color }: { pct: number; color: string }) {
  return (
    <div aria-hidden className="h-1.5 overflow-hidden rounded-[9999px]" style={{ background: 'rgba(255,255,255,0.15)' }}>
      <div className="h-full rounded-[9999px]" style={{ width: `${Math.min(100, Math.max(pct, pct ? 2 : 0))}%`, background: color }} />
    </div>
  );
}
