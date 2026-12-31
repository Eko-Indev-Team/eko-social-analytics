import { useNavigate } from 'react-router-dom';
import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { TrendRow } from '@/components/ui/TrendTile';
import { Skeleton } from '@/components/ui/States';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatNumber, formatPercent } from '@/lib/format';
import type { AccountOverview, ContentItem, TrendMetric, TrendPoint } from '@/types/domain';

export function LibraryKpiSkeleton() {
  const t = useT();
  return (
    <section className="grid grid-cols-2 lg:grid-cols-4 gap-4" aria-label={t('Loading numbers')}>
      {Array.from({ length: 4 }, (_, i) => (
        <Skeleton key={i} className="h-[112px]" />
      ))}
    </section>
  );
}

/**
 * Content library numbers in the two chosen looks: trend tiles (views, reach, engagement and watch time with their
 * day-by-day sparklines) and a progress panel (Reels, posts and carousels as a share of all content, and leads against
 * the lead goal).
 */
export function LibraryKpiStrip({ overview, content, trends }: { overview: AccountOverview; content: ContentItem[] | undefined; trends?: Record<TrendMetric, TrendPoint[]> }) {
  const t = useT();
  // Day-by-day series of the same account totals (the growth chart's data): sparklines only when they exist.
  const spark = (m: TrendMetric) => (trends?.[m]?.length ? trends[m].map((p) => p.current) : undefined);
  const navigate = useNavigate();
  const total = content?.length;
  const ofType = (type: ContentItem['type']) => (content ? content.filter((c) => c.type === type).length : undefined);
  const typeTile = (type: ContentItem['type']) => {
    const n = ofType(type);
    return { value: n === undefined ? '—' : formatNumber(n), share: shareOf(n, total), caption: t('Share of all posts') };
  };

  return (
    <div className="space-y-4">
      <TrendRow>
        <KpiCard label={msg('Views')} icon="visibility" tone="ai" value={formatCompact(overview.views.value)} delta={overview.views.delta} deltaLabel={msg('vs last month')} trend={spark('views')} />
        <KpiCard label={msg('People reached')} icon="groups" tone="teal" value={formatCompact(overview.reach.value)} delta={overview.reach.delta} deltaLabel={msg('vs last month')} trend={spark('reach')} />
        <KpiCard
          label={msg('Engagement')}
          icon="favorite"
          tone="success"
          value={formatPercent(overview.engagementRate.value)}
          delta={overview.engagementRate.delta}
          trend={spark('engagement')}
          deltaLabel={msg('vs last month')}
          hint={msg('Likes, comments, shares and saves as a share of people reached.')}
        />
        <KpiCard
          label={msg('Watch time')}
          icon="schedule"
          tone="warning"
          value={t('{count} hrs', { count: formatNumber(overview.watchTimeHours.value) })}
          delta={overview.watchTimeHours.delta}
          trend={spark('watchTime')}
          deltaLabel={msg('vs last month')}
        />
      </TrendRow>
      <ProgressPanel title={msg('Posts')} icon="movie" total={total === undefined ? '—' : formatNumber(total)}>
        <ProgressTile label={msg('Reels')} icon="movie" color="pink" {...typeTile('reel')} />
        <ProgressTile label={msg('Posts')} icon="image" color="sky" {...typeTile('post')} />
        <ProgressTile label={msg('Carousels')} icon="view_carousel" color="amber" {...typeTile('carousel')} />
        <ProgressTile
          label={msg('Leads')}
          icon="person_add"
          color="mint"
          value={formatNumber(overview.leads.value)}
          share={shareOf(overview.leads.value, overview.leads.target)}
          caption={t('Goal: {count}', { count: formatNumber(overview.leads.target) })}
          onClick={() => navigate('/leads')}
        />
      </ProgressPanel>
    </div>
  );
}
