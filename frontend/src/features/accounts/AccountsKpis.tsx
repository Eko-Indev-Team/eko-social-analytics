import { useAppUi } from '@/app/AppUiContext';
import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { msg, useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import type { AccountsSummaryMeta } from '@/types/accounts';
import type { InstagramAccount } from '@/types/domain';

/** Four summary numbers (trend tiles for last sync and the Instagram connection; a progress panel for active accounts
 * and accounts needing attention, each as a share of all accounts); counts are derived from the (sample) account list. */
export function AccountsKpis({ accounts, meta }: { accounts: InstagramAccount[]; meta: AccountsSummaryMeta }) {
  const t = useT();
  const { lastSyncedLabel } = useAppUi();
  const active = accounts.filter((a) => a.status !== 'expired');
  const business = active.filter((a) => a.type === 'business').length;
  const creator = active.filter((a) => a.type === 'creator').length;
  const attention = accounts.filter((a) => a.status === 'action_required' || a.status === 'expired').length;
  const lastSync = lastSyncedLabel.replace(/^Synced\s+/i, '');

  return (
    <section className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4" aria-label={t('Account summary')}>
      <KpiCard label={msg('Last sync')} icon="update" tone="success" value={<span className="text-[1.25rem] first-letter:uppercase">{lastSync}</span>} footnote={meta.cadenceLabel} />
      <KpiCard
        label={msg('Instagram connection')}
        icon="speed"
        tone="ai"
        value={`${meta.apiHealthPercent}%`}
        footnote={t('Calls used: {used} of {limit} (sample)', { used: formatNumber(meta.apiCallsUsed), limit: formatNumber(meta.apiCallsLimit) })}
      />
      <ProgressPanel count={2} className="sm:col-span-2">
        <ProgressTile
          label={msg('Active accounts')}
          icon="account_circle"
          color="mint"
          value={formatNumber(active.length)}
          share={shareOf(active.length, accounts.length)}
          caption={`${t('Share of all accounts')} · ${t('Business {business} · Creator {creator}', { business, creator })}`}
        />
        <ProgressTile
          label={msg('Need attention')}
          icon="warning"
          color="amber"
          value={formatNumber(attention)}
          share={shareOf(attention, accounts.length)}
          caption={t('Share of all accounts')}
          hint={msg('Accounts that need a new login or have expired.')}
        />
      </ProgressPanel>
    </section>
  );
}
