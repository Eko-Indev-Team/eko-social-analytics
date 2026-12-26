import { GroupTotals } from '@/features/ads/AdsPeriodTotals';
import { LeadsRow, SourceCard } from '@/features/dashboard/live/LiveDashboard';
import { SyncedEmpty } from '@/features/synced/syncedMeta';
import { useT } from '@/i18n/I18nContext';
import type { LiveReport } from '@/types/reportsLive';
/** The figures of one live report (on demand or a saved run): organic per source, ads per currency, leads. */
export function ReportFigures({ r }: { r: LiveReport }) {
  const t = useT();
  return (
    <>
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
    </>
  );
}
