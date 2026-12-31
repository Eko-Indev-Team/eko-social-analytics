import type { ReactNode } from 'react';
import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { Skeleton } from '@/components/ui/States';
import { msg, useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import type { ActivitySummary } from '@/types/activity';

export type KpiQuickFilter = 'automated' | 'operator' | 'issues' | null;

/** Clickable tile that toggles a quick filter (keeps aria-pressed). */
function FilterTile({ active, onClick, ariaLabel, children }: { active: boolean; onClick: () => void; ariaLabel: string; children: ReactNode }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={active} aria-label={ariaLabel} className="text-left rounded-[18px] transition-transform hover:-translate-y-0.5 min-w-0">
      {children}
    </button>
  );
}

/**
 * Four numbers in the two chosen looks: trend tiles for events (change vs last month) and problems, and a progress
 * panel for automatic actions and actions by people (each as a share of all events). The last three also filter the list.
 */
export function ActivityKpiStrip({ summary, active, onQuickFilter }: { summary: ActivitySummary; active: KpiQuickFilter; onQuickFilter: (f: KpiQuickFilter) => void }) {
  const t = useT();
  const delta = summary.previousPeriodTotal ? ((summary.total - summary.previousPeriodTotal) / summary.previousPeriodTotal) * 100 : undefined;
  const toggle = (f: Exclude<KpiQuickFilter, null>) => onQuickFilter(active === f ? null : f);
  const ring = (on: boolean) => (on ? 'h-full ring-2 ring-[#f6a81a]' : 'h-full');
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      <KpiCard label={msg('Events')} icon="list_alt" tone="teal" value={formatNumber(summary.total)} delta={delta} deltaLabel={msg('vs last month')} />
      <FilterTile active={active === 'issues'} onClick={() => toggle('issues')} ariaLabel={t('Show problems')}>
        <KpiCard
          label={msg('Problems')}
          icon="warning"
          tone="warning"
          highlight={active === 'issues'}
          className="h-full"
          value={formatNumber(summary.issues)}
          footnote={t('{done} of {total} fixed', { done: summary.issuesAddressed, total: summary.issues })}
        />
      </FilterTile>
      <ProgressPanel count={2} className="sm:col-span-2">
        <FilterTile active={active === 'automated'} onClick={() => toggle('automated')} ariaLabel={t('Show automatic actions')}>
          <ProgressTile
            label={msg('Automatic')}
            icon="smart_toy"
            color="pink"
            className={ring(active === 'automated')}
            value={formatNumber(summary.automated)}
            share={shareOf(summary.automated, summary.total)}
            caption={
              summary.pipelineHealth === null
                ? t('Syncs, AI and scheduled jobs · no automated runs in this period')
                : t('Syncs, AI and scheduled jobs · {pct}% healthy', { pct: summary.pipelineHealth.toFixed(1) })
            }
          />
        </FilterTile>
        <FilterTile active={active === 'operator'} onClick={() => toggle('operator')} ariaLabel={t('Show actions by people')}>
          <ProgressTile
            label={msg('By people')}
            icon="badge"
            color="mint"
            className={ring(active === 'operator')}
            value={formatNumber(summary.operator)}
            share={shareOf(summary.operator, summary.total)}
            caption={`${t('Share of all events')} · ${t('Team members: {count}', { count: summary.activeOperators })}`}
          />
        </FilterTile>
      </ProgressPanel>
    </div>
  );
}

export function ActivityKpiSkeleton() {
  const t = useT();
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" role="status" aria-label={t('Loading summary')}>
      {Array.from({ length: 4 }, (_, i) => (
        <Skeleton key={i} className="h-28 rounded-xl" />
      ))}
    </div>
  );
}
