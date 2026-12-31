import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { TrendRow } from '@/components/ui/TrendTile';
import { Skeleton } from '@/components/ui/States';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatNumber, formatPercent } from '@/lib/format';
import type { AccountOverview, Campaign, TrendMetric, TrendPoint } from '@/types/domain';

const ACCOUNT_HINT = msg('Whole account for this period, campaigns and other posts together.');

/**
 * Campaigns numbers in the two chosen looks: trend tiles (account views, reach, engagement and leads, each with its
 * day-by-day sparkline and change vs last month) and a progress panel (running, starting soon and paused campaigns as
 * a share of all campaigns).
 */
export function CampaignsKpiStrip({ campaigns, overview, trends }: { campaigns: Campaign[]; overview: AccountOverview | undefined; trends?: Record<TrendMetric, TrendPoint[]> }) {
  const t = useT();
  // Day-by-day series of the same account totals (the growth chart's data): sparklines only when they exist.
  const spark = (m: TrendMetric) => (overview && trends?.[m]?.length ? trends[m].map((p) => p.current) : undefined);
  const count = (status: Campaign['status']) => campaigns.filter((c) => c.status === status).length;
  const active = count('active');
  const scheduled = count('scheduled');
  const paused = count('paused');
  const all = campaigns.length;
  const allCaption = t('Share of all campaigns');

  return (
    <div className="space-y-4">
      <TrendRow>
        <KpiCard label={msg('Views')} icon="visibility" tone="teal" value={overview ? formatCompact(overview.views.value) : '—'} delta={overview?.views.delta} deltaLabel={msg('vs last month')} hint={ACCOUNT_HINT} trend={spark('views')} />
        <KpiCard label={msg('People reached')} icon="groups" tone="ai" value={overview ? formatCompact(overview.reach.value) : '—'} delta={overview?.reach.delta} deltaLabel={msg('vs last month')} hint={ACCOUNT_HINT} trend={spark('reach')} />
        <KpiCard label={msg('Engagement')} icon="favorite" tone="warning" value={overview ? formatPercent(overview.engagementRate.value) : '—'} delta={overview?.engagementRate.delta} deltaLabel={msg('vs last month')} hint={ACCOUNT_HINT} trend={spark('engagement')} />
        <KpiCard
          label={msg('Leads')}
          icon="person_add"
          highlight
          value={overview ? formatNumber(overview.leads.value) : '—'} delta={overview?.leads.delta} trend={spark('leads')}
          deltaLabel={msg('vs last month')}
          footnote={overview ? t('Goal: {count}', { count: formatNumber(overview.leads.target) }) : undefined}
        />
      </TrendRow>
      <ProgressPanel title={msg('All campaigns')} icon="folder" total={formatNumber(all)} count={3}>
        <ProgressTile label={msg('Running now')} icon="play_circle" color="mint" value={formatNumber(active)} share={shareOf(active, all)} caption={allCaption} />
        <ProgressTile label={msg('Starting soon')} icon="schedule" color="sky" value={formatNumber(scheduled)} share={shareOf(scheduled, all)} caption={allCaption} />
        <ProgressTile label={msg('Paused')} icon="pause_circle" color="amber" value={formatNumber(paused)} share={shareOf(paused, all)} caption={allCaption} />
      </ProgressPanel>
    </div>
  );
}

export function CampaignsKpiSkeleton() {
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" aria-hidden>
      {Array.from({ length: 4 }, (_, i) => (
        <Skeleton key={i} className="h-28" />
      ))}
    </div>
  );
}
