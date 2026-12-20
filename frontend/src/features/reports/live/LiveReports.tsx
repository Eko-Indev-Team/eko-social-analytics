import { useState } from 'react';
import { Link, Navigate, useParams } from 'react-router-dom';
import { PageHeader } from '@/components/layout/PageHeader';
import { Button, LinkButton } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Notice } from '@/components/ui/Misc';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { GroupTotals } from '@/features/ads/AdsPeriodTotals';
import { LeadsRow, PeriodLine, SourceCard } from '@/features/dashboard/live/LiveDashboard';
import { SyncedEmpty, formatSyncTime } from '@/features/synced/syncedMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { reportsLiveService } from '@/services/reportsLive';
import { DASH_DAYS, type DashDays } from '@/types/dashboard';

const reportId = (days: DashDays) => `performance-${days}`;
const daysOf = (id: string): DashDays | null => {
  const m = /^performance-(\d+)$/.exec(id);
  const d = m ? (Number(m[1]) as DashDays) : null;
  return d && DASH_DAYS.includes(d) ? d : null;
};

/**
 * Reports of a live workspace (Batch 14, P1-2): performance reports computed by the server from synced data when they
 * are opened. Saved, scheduled and e-mailed reports belong to the sample screen only for now; this list never shows them.
 */
export function LiveReportsPage() {
  const t = useT();
  useDocumentTitle(t('Reports'));
  return (
    <div className="space-y-6" data-testid="live-reports">
      <PageHeader title={t('Reports')} description={t('Performance reports built from your synced data when you open them.')} />
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
        {DASH_DAYS.map((d) => (
          <Card key={d} className="p-4 space-y-3">
            <CardHeader title={t('Performance summary')} subtitle={t('Last {days} complete days', { days: d })} />
            <LinkButton to={`/reports/${reportId(d)}`} iconRight="arrow_forward">
              {t('Open report')}
            </LinkButton>
          </Card>
        ))}
      </div>
      <Notice tone="info">{t('Saved, scheduled and e-mailed reports are not available for live workspaces yet. Nothing is sent by e-mail.')}</Notice>
    </div>
  );
}

export function LiveReportDetail() {
  const t = useT();
  const toast = useToast();
  const { reportId: id = '' } = useParams();
  const days = daysOf(id);
  useDocumentTitle(t('Performance summary'));
  const q = useQuery(`reports:live:${days}`, () => reportsLiveService.get(days ?? 28), { enabled: days !== null, isEmpty: () => false });
  const [downloading, setDownloading] = useState(false);
  if (days === null) return <Navigate to="/reports" replace />;
  const r = q.data;

  const download = async () => {
    setDownloading(true);
    try {
      await reportsLiveService.downloadCsv(days);
    } catch (e) {
      toast({ tone: 'error', title: e instanceof Error ? e.message : t('Download failed') });
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div className="space-y-6" data-testid="live-report">
      <PageHeader
        title={t('Performance summary')}
        description={t('Last {days} complete days', { days })}
        actions={
          <div className="flex gap-2">
            <LinkButton to="/reports" icon="arrow_back">{t('Reports')}</LinkButton>
            {r?.status === 'ready' && (
              <Button icon="download" onClick={download} loading={downloading}>
                {t('Download CSV')}
              </Button>
            )}
          </div>
        }
      />
      {q.status === 'loading' && <Skeleton className="h-64" />}
      {q.status === 'error' && <ErrorState error={q.error ?? undefined} onRetry={q.refetch} />}
      {r && (
        <>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <PeriodLine period={r.period} />
            <span className="text-body-sm text-text-tertiary" data-testid="live-report-generated">
              {t('Computed {time} from synced data', { time: formatSyncTime(r.generatedAt) })}
            </span>
          </div>
          {r.status === 'no_data' ? (
            <SyncedEmpty kind={r.sources.length ? 'not_synced' : 'no_connection'} lastSyncedAt={null} title={t('Reports')} />
          ) : (
            <>
              {r.organic.length > 0 && (
                <section className="space-y-3">
                  <h2 className="font-heading text-lg font-semibold text-text-primary">{t('Instagram and Facebook')}</h2>
                  <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                    {r.organic.map((s) => <SourceCard key={`${s.platform}:${s.accountId}`} s={s} />)}
                  </div>
                </section>
              )}
              {r.ads.groups.length > 0 && (
                <section className="space-y-3" data-testid="live-report-ads">
                  <h2 className="font-heading text-lg font-semibold text-text-primary">{t('Meta ads in this period')}</h2>
                  <p className="text-body-sm text-text-tertiary">{t('Same dates, as each ad account reports its days. Amounts in different currencies are never added.')}</p>
                  {r.ads.groups.map((g) => <GroupTotals key={g.currency ?? 'unknown'} group={g} />)}
                </section>
              )}
              <section className="space-y-3">
                <h2 className="font-heading text-lg font-semibold text-text-primary">{t('Leads')}</h2>
                <LeadsRow leads={r.leads} />
              </section>
            </>
          )}
          <p className="text-body-sm text-text-tertiary">
            {t('Computed when you open it, from the data NADIA synced. A missing figure is shown as unavailable, never as 0.')}{' '}
            <Link to="/settings" className="underline">{t('Sync settings')}</Link>
          </p>
        </>
      )}
    </div>
  );
}
