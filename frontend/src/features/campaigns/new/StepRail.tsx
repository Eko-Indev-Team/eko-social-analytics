import { Icon } from '@/components/ui/Icon';
import { useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';

export type RailState = 'done' | 'current' | 'todo' | 'skipped';

export interface RailStep {
  key: string;
  label: string;
  hint?: string;
  state: RailState;
  /** Clickable when set (earlier or already reached steps). */
  onSelect?: () => void;
}

/**
 * Left step rail of the New campaign page: numbered steps with done / current / skipped states.
 * On small screens it becomes a horizontal, scrollable strip.
 */
export function StepRail({ steps, ariaLabel }: { steps: RailStep[]; ariaLabel?: string }) {
  const t = useT();
  return (
    <nav aria-label={ariaLabel ?? t('Steps')} className="bg-surface-card border border-border-strong rounded-2xl shadow-card p-2 lg:p-3">
      <ol className="flex lg:flex-col gap-1 overflow-x-auto no-scrollbar">
        {steps.map((s, i) => {
          const n = i + 1;
          const current = s.state === 'current';
          const inner = (
            <>
              <span
                className={cn(
                  'w-7 h-7 rounded-full flex items-center justify-center text-[0.75rem] font-bold shrink-0 border-2 transition-colors',
                  s.state === 'done' && 'bg-status-active-subtle border-status-active/50 text-status-active',
                  current && 'bg-primary-container border-primary-container text-on-primary-container',
                  s.state === 'todo' && 'border-border-strong text-text-tertiary',
                  s.state === 'skipped' && 'border-dashed border-border-strong text-text-tertiary',
                )}
              >
                {s.state === 'done' ? <Icon name="check" className="text-[0.9375rem]" /> : s.state === 'skipped' ? <Icon name="remove" className="text-[0.9375rem]" /> : n}
              </span>
              <span className="min-w-0 text-left">
                <span
                  className={cn(
                    'block text-label-md whitespace-nowrap lg:whitespace-normal',
                    current ? 'font-bold text-text-primary' : s.state === 'todo' || s.state === 'skipped' ? 'text-text-tertiary font-medium' : 'text-text-secondary font-semibold',
                  )}
                >
                  {s.label}
                </span>
                {s.hint && <span className="hidden lg:block text-[0.6875rem] text-text-tertiary truncate">{s.hint}</span>}
              </span>
            </>
          );
          return (
            <li key={s.key} className="shrink-0 lg:shrink">
              {s.onSelect && !current ? (
                <button
                  type="button"
                  onClick={s.onSelect}
                  className="w-full flex items-center gap-2.5 rounded-xl px-2 py-1.5 hover:bg-surface-canvas transition-colors"
                  aria-label={`${n}. ${s.label}`}
                >
                  {inner}
                </button>
              ) : (
                <div
                  aria-current={current ? 'step' : undefined}
                  className={cn('w-full flex items-center gap-2.5 rounded-xl px-2 py-1.5', current && 'bg-surface-canvas ring-1 ring-primary-container/40')}
                >
                  {inner}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
