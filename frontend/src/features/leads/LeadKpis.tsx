import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile } from '@/components/ui/ProgressPanel';
import { Skeleton } from '@/components/ui/States';
import { msg, useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import type { LeadPipelineSummary } from '@/types/domain';

/**
 * Four lead numbers for the period in the two chosen looks: trend tiles for comment questions and leads (with the
 * change vs last month), and a progress panel for likely leads (share of comments) and new agents (share of leads).
 */
export function LeadKpis({ summary }: { summary: LeadPipelineSummary }) {
  const t = useT();
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      <KpiCard label={msg('Comment questions')} icon="chat_bubble" tone="teal" value={formatNumber(summary.totalCommentInquiries)} hint={msg('All questions asked in Instagram comments.')} />
      <KpiCard label={msg('Leads')} icon="person_add" value={formatNumber(summary.qualifiedLeads)} delta={summary.qualifiedLeadsDelta} deltaLabel={msg('vs last month')} highlight />
      <ProgressPanel count={2} className="sm:col-span-2">
        <ProgressTile
          label={msg('Likely leads')}
          icon="auto_awesome"
          color="pink"
          value={formatNumber(summary.aiFilteredPotential)}
          share={summary.aiIntentRate}
          caption={t('{rate}% of comments', { rate: summary.aiIntentRate.toFixed(1) })}
          hint={msg('Comments that AI thinks show real interest.')}
        />
        <ProgressTile
          label={msg('Became agents')}
          icon="verified"
          color="mint"
          value={formatNumber(summary.convertedOperators)}
          share={summary.closeRate}
          caption={t('{rate}% of leads', { rate: summary.closeRate.toFixed(1) })}
        />
      </ProgressPanel>
    </div>
  );
}

export function LeadKpisSkeleton() {
  const t = useT();
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" role="status" aria-label={t('Loading…')}>
      {Array.from({ length: 4 }, (_, i) => (
        <Skeleton key={i} className="h-28" />
      ))}
    </div>
  );
}
