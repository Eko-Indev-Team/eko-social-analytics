import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { msg, useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import type { ReportContext, ReportListItem } from '@/types/reports';

/**
 * Four headline numbers in the two chosen looks: trend tiles for reports ready and leads (change vs last month), and a
 * progress panel for campaigns covered (share of all campaigns) and scheduled reports (share of all reports). Report
 * counts come from the report library; leads from the account overview.
 */
export function ReportsKpis({ items, ctx }: { items: ReportListItem[]; ctx: ReportContext }) {
  const t = useT();
  const ready = items.filter((r) => r.status === 'ready' || r.status === 'ready_demo' || r.status === 'archived').length;
  const scheduled = items.filter((r) => r.schedule !== 'none' && r.status !== 'archived').length;
  const analyzedIds = new Set(items.flatMap((r) => r.campaignIds));
  const analyzed = ctx.campaigns.filter((c) => analyzedIds.has(c.id) && c.metrics).length;
  const o = ctx.overview;

  return (
    <section className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      <KpiCard label={msg('Reports ready')} icon="description" tone="teal" value={formatNumber(ready)} />
      <KpiCard
        label={msg('Leads')}
        icon="person_add"
        highlight
        value={formatNumber(o.leads.value)}
        delta={o.leads.delta}
        deltaLabel={msg('vs last month')}
        footnote={t('Goal: {target}', { target: formatNumber(o.leads.target) })}
      />
      <ProgressPanel count={2} className="sm:col-span-2">
        <ProgressTile
          label={msg('Campaigns covered')}
          icon="campaign"
          color="sky"
          value={
            <>
              {analyzed} <span className="text-body-md font-normal" style={{ color: 'rgba(255,255,255,0.75)' }}>{t('of {total}', { total: ctx.campaigns.length })}</span>
            </>
          }
          share={shareOf(analyzed, ctx.campaigns.length)}
          caption={t('Share of all campaigns')}
        />
        <ProgressTile
          label={msg('Scheduled')}
          icon="schedule"
          color="amber"
          value={formatNumber(scheduled)}
          share={shareOf(scheduled, items.length)}
          caption={t('Share of all reports')}
          hint={msg('Reports set to run again on a schedule.')}
        />
      </ProgressPanel>
    </section>
  );
}
