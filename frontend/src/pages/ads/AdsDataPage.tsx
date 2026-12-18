import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { PageHeader } from '@/components/layout/PageHeader';
import { TrendChart } from '@/components/charts/TrendChart';
import { Badge, type Tone } from '@/components/ui/Badge';
import { Card } from '@/components/ui/Card';
import { Field, TextInput } from '@/components/ui/Controls';
import { EmptyState, QueryState } from '@/components/ui/States';
import { AdsTabs } from '@/features/ads/AdsTabs';
import { count, money, pct } from '@/features/ads-reports/reportFormat';
import { DemoTitleBadge } from '@/features/ads-reports/ReportUi';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import { adsDataService } from '@/services/adsData';
import type { AdsDataAccount, AdsDataEntity, AdsDataFreshness, AdsDataLevel, RangeMetrics } from '@/types/adsData';

const CHILD: Record<AdsDataLevel, AdsDataLevel | null> = { campaign: 'adset', adset: 'ad', ad: null };
const LEVEL_TITLE = { campaign: msg('Campaigns'), adset: msg('Ad sets'), ad: msg('Ads') } as const;
const STATE: Record<AdsDataFreshness, { label: string; tone: Tone }> = {
  never: { label: msg('Not synced yet'), tone: 'neutral' },
  complete: { label: msg('Up to date'), tone: 'active' },
  partial: { label: msg('Partly synced'), tone: 'amber' },
  failed: { label: msg('Sync failed'), tone: 'error' },
  stale: { label: msg('Out of date'), tone: 'amber' },
};

const iso = (d: Date) => d.toISOString().slice(0, 10);
const daysAgo = (n: number) => iso(new Date(Date.now() - n * 86400000));
const isDay = (v: string | null): v is string => !!v && /^\d{4}-\d{2}-\d{2}$/.test(v);

/** Ads → Campaign data: every campaign, ad set and ad (all of them, not one ad per campaign) for a date range. */
export default function AdsDataPage() {
  const t = useT();
  useDocumentTitle(t('Campaign data'));
  const [params, setParams] = useSearchParams();
  const since = isDay(params.get('since')) ? params.get('since')! : daysAgo(29);
  const until = isDay(params.get('until')) ? params.get('until')! : daysAgo(0);
  const level = (['campaign', 'adset', 'ad'].includes(params.get('level') ?? '') ? params.get('level') : 'campaign') as AdsDataLevel;
  const parentId = level === 'campaign' ? null : params.get('parent');
  const [trail, setTrail] = useState<{ level: AdsDataLevel; id: string; name: string }[]>([]);
  const [selected, setSelected] = useState<AdsDataEntity | null>(null);

  const query = useQuery(`ads:data:${level}:${parentId ?? ''}:${since}:${until}`, () => adsDataService.list({ level, parentId, since, until }));

  const setRange = (key: 'since' | 'until', value: string) => {
    if (!isDay(value)) return;
    const next = new URLSearchParams(params);
    next.set(key, value);
    setParams(next, { replace: true });
  };
  const open = (e: AdsDataEntity) => {
    const child = CHILD[e.level];
    if (!child) return setSelected(e);
    const next = new URLSearchParams(params);
    next.set('level', child);
    next.set('parent', e.id);
    setTrail((tr) => [...tr.filter((x) => e.level === 'adset' && x.level === 'campaign'), { level: e.level, id: e.id, name: e.name || e.id }]);
    setSelected(null);
    setParams(next);
  };
  const back = (to: AdsDataLevel | 'root') => {
    const next = new URLSearchParams(params);
    if (to === 'root') {
      next.delete('level');
      next.delete('parent');
      setTrail([]);
    } else {
      const crumb = trail.find((c) => c.level === to);
      if (!crumb) return;
      next.set('level', CHILD[to]!);
      next.set('parent', crumb.id);
      setTrail((tr) => tr.slice(0, tr.findIndex((c) => c.level === to) + 1));
    }
    setSelected(null);
    setParams(next);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Campaign data')}
        titleAddon={<DemoTitleBadge />}
        description={t('Every campaign, ad set and ad, with numbers for the dates you choose.')}
      />
      <AdsTabs />
      <div className="flex flex-wrap items-end gap-3">
        <Field label={t('From')} htmlFor="ads-data-since">
          <TextInput id="ads-data-since" type="date" value={since} max={until} onChange={(e) => setRange('since', e.target.value)} />
        </Field>
        <Field label={t('To')} htmlFor="ads-data-until">
          <TextInput id="ads-data-until" type="date" value={until} min={since} max={daysAgo(0)} onChange={(e) => setRange('until', e.target.value)} />
        </Field>
      </div>
      <nav aria-label={t('Where you are')} className="flex flex-wrap items-center gap-1 text-body-sm">
        <button type="button" className="text-primary hover:underline" onClick={() => back('root')}>{t('All campaigns')}</button>
        {level !== 'campaign' &&
          trail.map((c) => (
            <span key={c.level} className="flex items-center gap-1">
              <span aria-hidden>›</span>
              <button type="button" className="text-primary hover:underline" onClick={() => back(c.level)}>{c.name}</button>
            </span>
          ))}
      </nav>
      <QueryState query={query}>
        {(data) => (
          <div className="space-y-6">
            {data.accounts.map((a) => <AccountBanner key={a.accountId} account={a} />)}
            {data.accounts.length === 0 ? (
              <EmptyState icon="sync" title={t('No campaign data yet')} description={t('Campaigns, ad sets and ads appear here after the next Meta Ads sync.')} />
            ) : data.items.length === 0 ? (
              <EmptyState icon="campaign" title={t('Nothing at this level')} description={t('Meta lists no {level} here.', { level: t(LEVEL_TITLE[level]).toLowerCase() })} />
            ) : (
              <EntityTable level={level} items={data.items} currency={data.accounts[0]?.currency} onOpen={open} />
            )}
            {data.total > data.items.length && <p className="text-body-sm text-text-secondary">{t('Showing {shown} of {total}.', { shown: data.items.length, total: data.total })}</p>}
            {selected && <DailyPanel entity={selected} since={since} until={until} />}
          </div>
        )}
      </QueryState>
    </div>
  );
}

function AccountBanner({ account }: { account: AdsDataAccount }) {
  const t = useT();
  const s = STATE[account.state];
  return (
    <Card className="p-4 flex flex-wrap items-center gap-3" data-testid="ads-data-account">
      <Badge tone={s.tone} dot>{t(s.label)}</Badge>
      <span className="text-body-sm text-text-secondary">
        {t('Ad account {id}', { id: account.accountId })}
        {account.completedAt ? ` · ${t('last full sync {date}', { date: formatDate(account.completedAt, { year: true }) })}` : ''}
      </span>
      {account.coverage !== 'full' && (
        <span className="text-body-sm text-warning" role="note">
          {account.coverage === 'none'
            ? t('No stored days in this range: numbers below are missing, not zero.')
            : t('Only part of this range is stored ({from} to {to}).', { from: account.insightsFrom ?? '-', to: account.insightsThrough ?? '-' })}
        </span>
      )}
      {account.problems && account.problems.length > 0 && (
        <span className="text-body-sm text-text-secondary">{t('{count} parts could not be read from Meta last time.', { count: account.problems.length })}</span>
      )}
    </Card>
  );
}

function reachText(m: RangeMetrics, t: ReturnType<typeof useT>): string {
  if (m.reachStatus === 'reported') return count(m.reach);
  return m.reachStatus === 'not_additive' ? t('One day only') : '-';
}

function EntityTable({ level, items, currency, onOpen }: { level: AdsDataLevel; items: AdsDataEntity[]; currency?: string | null; onOpen: (e: AdsDataEntity) => void }) {
  const t = useT();
  const spend = (v: number | null | undefined) =>
    currency && currency !== 'INR' && v !== null && v !== undefined
      ? new Intl.NumberFormat('en-IN', { style: 'currency', currency, maximumFractionDigits: 2 }).format(v)
      : money(v);
  return (
    <Card className="overflow-x-auto">
      <table className="w-full text-body-sm" data-testid="ads-data-table">
        <caption className="sr-only">{t(LEVEL_TITLE[level])}</caption>
        <thead>
          <tr className="text-left text-text-secondary">
            <th className="p-3">{t('Name')}</th>
            <th className="p-3">{t('Status')}</th>
            <th className="p-3 text-right">{t('Spend')}</th>
            <th className="p-3 text-right">{t('Impressions')}</th>
            <th className="p-3 text-right">{t('Reach')}</th>
            <th className="p-3 text-right">{t('Clicks')}</th>
            <th className="p-3 text-right">{t('CTR')}</th>
            <th className="p-3 text-right">{t('Leads')}</th>
            <th className="p-3 text-right">{t('Cost per lead')}</th>
          </tr>
        </thead>
        <tbody>
          {items.map((e) => {
            const m = e.metrics;
            return (
              <tr key={e.id} className="border-t border-border">
                <td className="p-3">
                  <button type="button" className="text-left text-primary hover:underline" onClick={() => onOpen(e)}>
                    {e.name || e.id}
                  </button>
                  {CHILD[e.level] && <span className="block text-text-secondary">{t(e.level === 'campaign' ? '{count} ad sets' : '{count} ads', { count: e.children })}</span>}
                </td>
                <td className="p-3">{e.effectiveStatus ?? e.status ?? '-'}</td>
                {m ? (
                  <>
                    <td className="p-3 text-right">{spend(m.spend)}</td>
                    <td className="p-3 text-right">{count(m.impressions)}</td>
                    <td className="p-3 text-right">{reachText(m, t)}</td>
                    <td className="p-3 text-right">{count(m.clicks)}</td>
                    <td className="p-3 text-right">{pct(m.ctr, 2)}</td>
                    <td className="p-3 text-right">{count(m.leads)}</td>
                    <td className="p-3 text-right">{spend(m.cpl)}</td>
                  </>
                ) : (
                  <td className="p-3 text-text-secondary" colSpan={7}>{t('No data stored for these dates')}</td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}

function DailyPanel({ entity, since, until }: { entity: AdsDataEntity; since: string; until: string }) {
  const t = useT();
  const query = useQuery(`ads:data:detail:${entity.level}:${entity.id}:${since}:${until}`, () => adsDataService.detail(entity.level, entity.id, { since, until }));
  const series = useMemo(
    () => (query.data?.days ?? []).map((d) => ({ date: formatDate(d.day), current: d.spend, previous: 0 })),
    [query.data],
  );
  return (
    <Card className="p-4 space-y-3" data-testid="ads-data-daily">
      <h2 className="font-heading text-title-md text-text-primary">{t('Daily spend: {name}', { name: entity.name || entity.id })}</h2>
      <QueryState query={query}>
        {(data) =>
          data.days.length === 0 ? (
            <p className="text-body-sm text-text-secondary">{t('No data stored for these dates')}</p>
          ) : (
            <TrendChart data={series} showPrevious={false} valueFormatter={(v) => money(v)} currentLabel={t('Spend')} showYAxis />
          )
        }
      </QueryState>
    </Card>
  );
}
