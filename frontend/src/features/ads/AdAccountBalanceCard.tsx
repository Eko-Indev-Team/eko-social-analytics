import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Card, CardHeader } from '@/components/ui/Card';
import { Icon } from '@/components/ui/Icon';
import { KpiCard } from '@/components/ui/KpiCard';
import { Notice } from '@/components/ui/Misc';
import { ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { AdAccountBalance } from '@/types/adStudio';
import { formatDateTime } from './adsFormat';

const REASONS: Record<NonNullable<AdAccountBalance['reason']>, string> = {
  not_connected: msg('Connect the Facebook business (Settings → Facebook) with an ad account to see the amount due.'),
  no_ad_account: msg('No ad account is selected for this workspace.'),
  meta_unavailable: msg('Meta could not be read just now. Try again later; this is not a zero.'),
  balance_missing: msg('Meta did not return the amount due. This is not a zero.'),
};

/** An amount in the account's own currency, 2 decimals. "—" when missing (never 0). */
export function money(value: number | null | undefined, currency: string | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  const code = currency || 'INR';
  try {
    return new Intl.NumberFormat('en-IN', { style: 'currency', currency: code, minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value);
  } catch {
    return `${code} ${value.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
}

export function BalanceFigures({ data }: { data: AdAccountBalance }) {
  const t = useT();
  if (!data.available) {
    return (
      <Notice tone="warning" icon="cloud_off" title={t('Outstanding balance unavailable')}>
        {t(data.reason ? REASONS[data.reason] : REASONS.meta_unavailable)}
      </Notice>
    );
  }
  const hasGst = data.gstAmount !== null && data.gstPercent !== null;
  return (
    <div className="space-y-3">
      <div className="grid gap-4 grid-cols-1 sm:grid-cols-3" data-testid="ad-balance-figures">
        <KpiCard
          label="Amount due (Meta)"
          icon="receipt_long"
          tone="teal"
          value={money(data.outstandingBalance, data.currency)}
          footnote={data.amountSpent !== null ? t('Spent so far: {amount}', { amount: money(data.amountSpent, data.currency) }) : undefined}
        />
        <KpiCard
          label="GST"
          icon="percent"
          tone="warning"
          value={hasGst ? money(data.gstAmount, data.currency) : '—'}
          footnote={
            hasGst
              ? t('{percent}% of the amount due', { percent: data.gstPercent ?? 0 })
              : t('GST is estimated only for ad accounts billed in rupees (INR).')
          }
        />
        <KpiCard
          label="Total with GST"
          icon="account_balance_wallet"
          tone="gold"
          highlight={hasGst}
          value={hasGst ? money(data.outstandingWithGst, data.currency) : '—'}
          footnote={hasGst ? t('Amount due plus GST') : undefined}
        />
      </div>
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.75rem] text-text-tertiary" data-testid="ad-balance-note">
        <span className="inline-flex items-center gap-1">
          <Icon name="info" className="text-[0.875rem]" />
          {t('Estimate: check your Meta invoice')}
        </span>
        <span>{t('As of {time}', { time: formatDateTime(data.asOf) })}</span>
      </p>
    </div>
  );
}

/** Ads dashboard: what the workspace's Meta ad account owes, with NADIA's GST estimate and the total (read live). */
export function AdAccountBalanceCard() {
  const t = useT();
  const query = useQuery('ads:account-balance', adStudioService.accountBalance);
  const data = query.data;
  return (
    <Card className="p-5 space-y-4" data-testid="ad-balance-card">
      <CardHeader
        title={t('Outstanding balance')}
        subtitle={t('What this ad account owes Meta, with GST added by NADIA.')}
        icon={<Icon name="request_quote" className="text-[1.25rem] text-text-secondary" />}
        titleAddon={
          <>
            {data?.sample && <DemoBadge />}
            {data?.available && data.isPrepay && <Badge tone="neutral">{t('Prepaid account')}</Badge>}
          </>
        }
      />
      <QueryState
        query={query}
        loading={<Skeleton className="h-28" />}
        error={(err, retry) => <ErrorState title={t('Could not load the outstanding balance')} error={err} onRetry={retry} />}
      >
        {(d) => <BalanceFigures data={d} />}
      </QueryState>
    </Card>
  );
}
