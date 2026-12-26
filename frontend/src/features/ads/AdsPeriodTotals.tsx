import { useState } from 'react';
import { Badge, type Tone } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Field, TextInput } from '@/components/ui/Controls';
import { ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import { adsDataService } from '@/services/adsData';
import type { AdsDataCoverage, AdsPeriodGroup } from '@/types/adsData';
import { formatCount } from './adsFormat';

const COVERAGE: Record<AdsDataCoverage, { label: string; tone: Tone }> = {
  full: { label: msg('Every day read'), tone: 'active' },
  partial: { label: msg('Some days not read yet'), tone: 'amber' },
  none: { label: msg('No days read yet'), tone: 'neutral' },
};

const isDay = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v);

/** An amount in the group's own currency (never converted or added across currencies). "—" when missing. */
function amount(value: number | null | undefined, currency: string | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  if (!currency) return value.toLocaleString('en-IN', { maximumFractionDigits: 2 });
  try {
    return new Intl.NumberFormat('en-IN', { style: 'currency', currency, maximumFractionDigits: value >= 1000 ? 0 : 2 }).format(value);
  } catch {
    return `${currency} ${value.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
  }
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-border-strong px-3 py-2">
      <p className="text-[0.75rem] text-text-tertiary">{label}</p>
      <p className="font-heading text-[1.0625rem] font-bold text-text-primary tnum">{value}</p>
    </div>
  );
}

export function GroupTotals({ group }: { group: AdsPeriodGroup }) {
  const t = useT();
  const m = group.metrics;
  const cov = COVERAGE[group.coverage];
  return (
    <div className="space-y-2" data-testid="ads-period-group">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-text-primary">{group.currency ?? t('Currency not reported')}</span>
        <Badge tone={cov.tone} dot>
          {t(cov.label)}
        </Badge>
        <span className="text-[0.75rem] text-text-tertiary">{t('{count} ad accounts', { count: group.accountIds.length })}</span>
      </div>
      {m ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
          <Tile label={t('Spent')} value={amount(m.spend, group.currency)} />
          <Tile label={t('Leads')} value={formatCount(m.leads)} />
          <Tile label={t('Cost per lead')} value={amount(m.cpl, group.currency)} />
          <Tile label={t('Shown')} value={formatCount(m.impressions)} />
          <Tile label={t('Link clicks')} value={formatCount(m.linkClicks)} />
          <Tile label={t('Click rate')} value={m.ctr === null ? '—' : `${m.ctr.toFixed(2)}%`} />
        </div>
      ) : (
        <p className="text-body-sm text-text-secondary">{t('No stored days in this range. "—" is not zero: the sync has not read these days.')}</p>
      )}
      {m && m.reachStatus === 'not_additive' && (
        <p className="text-[0.75rem] text-text-tertiary">{t('People reached is not shown for a range: the same person can be counted on several days.')}</p>
      )}
    </div>
  );
}

/** Ads dashboard: totals over one explicit date range from the stored daily rows (M-9). */
export function AdsPeriodTotals() {
  const t = useT();
  const [range, setRange] = useState<{ since?: string; until?: string }>({});
  const query = useQuery(`ads:totals:${range.since ?? ''}:${range.until ?? ''}`, () => adsDataService.totals(range));
  const set = (key: 'since' | 'until', value: string) => {
    if (!isDay(value)) return;
    setRange((r) => {
      const next = { ...r, [key]: value };
      return next.since && next.until && next.since > next.until ? r : next;
    });
  };

  return (
    <Card className="p-5 space-y-4">
      <CardHeader title={t('Ads in a date range')} subtitle={t('Added up from the daily numbers Meta reported. Amounts in different currencies are never added together.')} />
      <QueryState
        query={query}
        loading={<Skeleton className="h-24" />}
        error={(err, retry) => <ErrorState title={t('Could not load the totals for this range')} error={err} onRetry={retry} />}
      >
        {(data) => (
          <div className="space-y-4">
            <div className="flex flex-wrap items-end gap-3">
              <Field label={t('From')} htmlFor="ads-period-since">
                <TextInput id="ads-period-since" type="date" value={data.since} max={data.until} onChange={(e) => set('since', e.target.value)} />
              </Field>
              <Field label={t('To')} htmlFor="ads-period-until">
                <TextInput id="ads-period-until" type="date" value={data.until} min={data.since} onChange={(e) => set('until', e.target.value)} />
              </Field>
              {!data.defaultRange && (
                <Button variant="ghost" onClick={() => setRange({})}>
                  {t('Last 30 days')}
                </Button>
              )}
            </div>
            <p className="text-[0.75rem] text-text-tertiary" data-testid="ads-period-label">
              {t('{from} to {to}, both days included. Each day is the ad account’s own calendar day on Meta.', {
                from: formatDate(data.since),
                to: formatDate(data.until),
              })}
            </p>
            {data.groups.length === 0 ? (
              <p className="text-body-sm text-text-secondary">{t('No ad account has been synced yet.')}</p>
            ) : (
              data.groups.map((g) => <GroupTotals key={g.currency ?? 'none'} group={g} />)
            )}
          </div>
        )}
      </QueryState>
    </Card>
  );
}
