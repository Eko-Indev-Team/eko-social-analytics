import { Icon } from '@/components/ui/Icon';
import { cn } from '@/lib/format';
import type { TelemetryTile, TileTone } from '@/types/accounts';

const dotColor: Partial<Record<TileTone, string>> = { active: '#6ee7b7', warning: '#fbbf24', error: '#fda4af' };

const footCls = { active: 'text-status-active', neutral: 'text-text-primary', error: 'text-error', warning: 'text-[#fbbf24]' } as const;

/** DISHA gradients in turn, one per card. */
const GRADS = ['grad-teal', 'grad-crimson', 'grad-orange', 'grad-violet'];

/** Four data health cards (labels come from the sample data), in the gradient card look. */
export function TelemetryTiles({ tiles }: { tiles: TelemetryTile[] }) {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
      {tiles.map((t, i) => (
        <div key={t.key} className={cn('card3d on-grad p-5 flex flex-col justify-between min-w-0', GRADS[i % GRADS.length])}>
          <div className="flex items-start justify-between gap-2">
            <span className="font-bold text-[1rem] leading-tight">{t.label}</span>
            <span className="grad-chip inline-flex items-center gap-1 !text-[0.75rem] whitespace-nowrap">
              {t.badge.icon ? (
                <Icon name={t.badge.icon} className="text-[0.875rem]" />
              ) : (
                dotColor[t.badge.tone] && <span className="w-1.5 h-1.5 rounded-[9999px]" style={{ background: dotColor[t.badge.tone] }} />
              )}
              {t.badge.label}
            </span>
          </div>
          <div className="my-3">
            <div className="font-heading font-extrabold text-[2rem] leading-none tracking-tight text-white tnum">{t.value}</div>
            <p className="text-body-sm text-text-secondary mt-1.5">{t.caption}</p>
          </div>
          {t.progress !== undefined ? (
            <div
              className="w-full h-1.5 overflow-hidden rounded-[9999px]"
              style={{ background: 'rgba(255,255,255,0.15)' }}
              role="progressbar"
              aria-valuenow={t.progress}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label={t.label}
            >
              <div className="h-full rounded-[9999px]" style={{ width: `${t.progress}%`, background: '#f6a81a' }} />
            </div>
          ) : (
            <div className="pt-2 border-t border-border-subtle flex items-center justify-between gap-2 text-[0.6875rem] text-text-tertiary">
              <span>{t.footLabel}</span>
              <span className={cn('font-semibold tnum text-right', footCls[t.footTone ?? 'neutral'])}>{t.footValue}</span>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
