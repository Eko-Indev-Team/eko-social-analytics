import { useState } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useSearchParams } from 'react-router-dom';
import { chartTooltipStyle } from '@/components/charts/chartTheme';
import { LinkButton } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { SegmentedControl } from '@/components/ui/Controls';
import { GradientPanel, GradientPanelHeader } from '@/components/ui/GradientPanel';
import { KpiCard, type KpiTone, type KpiVariant } from '@/components/ui/KpiCard';
import { ProgressPanel, shareOf } from '@/components/ui/ProgressPanel';
import { ImageWithFallback, Notice } from '@/components/ui/Misc';
import { FacebookIcon, InstagramIcon } from '@/components/ui/Platform';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { formatSyncTime } from '@/features/synced/syncedMeta';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatDate, formatNumber } from '@/lib/format';
import { dashboardService } from '@/services/dashboard';
import {
  DASH_DAYS,
  type AdsCurrencyKpis,
  type BestPostMetric,
  type DashDays,
  type DashMetric,
  type DashLeads,
  type DashPeriod,
  type DashReason,
  type GrowthSeries,
  type OrganicSourceKpis,
} from '@/types/dashboard';
import type { PlatformFilter } from '@/types/platform';

/**
 * Live dashboard (Unit 11, docs/METRICS.md §2a): every number comes from GET /dashboard/metrics with its status.
 * One card per Instagram account and Facebook Page (reach is never added across them, views never added to ad
 * impressions), Meta ads per account currency (lifetime, labelled), leads counted once per person.
 * A missing number says why; a partial sum names what is missing; an old value says "as of".
 */

const REASON: Record<DashReason, string> = {
  not_connected: msg('Not connected'),
  not_synced: msg('Not synced yet'),
  not_collected: msg('Meta did not return this number'),
  period_not_supported: msg('Instagram reports this for 28 days only'),
  not_additive: msg('Not added up: one person can be counted on several days'),
  insights_failed: msg('Meta could not be read for this ad'),
  breakdown_missing: msg('No Facebook / Instagram split from Meta'),
  no_reach: msg('No reach to divide by'),
  currency_unknown: msg('Currency not reported'),
  no_clicks: msg('No clicks yet'),
  no_impressions: msg('No impressions yet'),
  no_leads: msg('No leads yet'),
  no_lead_ads: msg('No lead-form ads'),
};

/** `?days=` of the URL (7, 28, 30 or 90; default 28). */
export function useDashDays(): [DashDays, (d: DashDays) => void] {
  const [params, setParams] = useSearchParams();
  const raw = Number(params.get('days'));
  const days = (DASH_DAYS as number[]).includes(raw) ? (raw as DashDays) : 28;
  const set = (d: DashDays) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (d === 28) next.delete('days');
        else next.set('days', String(d));
        return next;
      },
      { replace: true },
    );
  return [days, set];
}

export function PeriodPicker({ days, onChange }: { days: DashDays; onChange: (d: DashDays) => void }) {
  const t = useT();
  return (
    <SegmentedControl<string>
      ariaLabel={t('Period')}
      value={String(days)}
      onChange={(v) => onChange(Number(v) as DashDays)}
      options={DASH_DAYS.map((d) => ({ value: String(d), label: t('{days} days', { days: d }) }))}
    />
  );
}

export function PeriodLine({ period }: { period: DashPeriod }) {
  const t = useT();
  return (
    <p className="text-body-sm text-text-tertiary" data-testid="dash-period">
      {t('{from} – {to} ({days} complete days, {timezone})', {
        from: formatDate(period.dateFrom),
        to: formatDate(period.dateTo, { year: true }),
        days: period.days,
        timezone: period.timezone,
      })}
    </p>
  );
}

/** A metric as a KPI value + footnote: status-aware, never a 0 for a missing number. */
function useShow() {
  const t = useT();
  return (m: DashMetric, format: (v: number) => string = formatNumber) => {
    if (m.status === 'not_applicable') return { value: '—', footnote: t('Not applicable'), status: m.status };
    if (m.value === null || m.status === 'unavailable')
      return { value: '—', footnote: m.reason ? t(REASON[m.reason]) : t('Unavailable'), status: 'unavailable' as const };
    const notes: string[] = [];
    if (m.status === 'partial')
      notes.push(
        t('Partial: missing {names}', {
          names: [...new Set(m.missing.map((x) => x.name ?? x.accountId))].join(', '),
        }),
      );
    if (m.stale) notes.push(t('As of {time}', { time: formatSyncTime(m.capturedAt) }));
    return { value: format(m.value), footnote: notes.join(' · ') || undefined, status: m.status };
  };
}

export function Kpi({ label, metric, format, icon, tone, hint, testId, variant, share, shareCaption }: {
  label: string; metric: DashMetric; format?: (v: number) => string; icon: string; tone?: KpiTone; hint?: string; testId: string; variant?: KpiVariant;
  /** Real share in percent (progress tile): drawn as a percent and a bar. */
  share?: number | null;
  /** What the share is of; shown when there is no status note. */
  shareCaption?: string;
}) {
  const show = useShow();
  const { value, footnote, status } = show(metric, format);
  const hasValue = metric.value !== null && status !== 'unavailable' && status !== 'not_applicable';
  return (
    <div data-testid={testId} data-metric-status={status} className="min-w-0">
      <KpiCard
        label={label}
        icon={icon}
        tone={tone}
        hint={hint}
        value={value}
        footnote={footnote ?? (hasValue && share !== undefined && share !== null ? shareCaption : undefined)}
        variant={variant}
        share={hasValue ? share : undefined}
        className="h-full"
      />
    </div>
  );
}

const pct = (v: number) => `${v.toFixed(2)}%`;

function money(currency: string | null) {
  return (v: number) =>
    currency
      ? new Intl.NumberFormat('en-IN', { style: 'currency', currency, minimumFractionDigits: 0, maximumFractionDigits: v < 1000 ? 2 : 0 }).format(v)
      : new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(v);
}

export function SourceCard({ s }: { s: OrganicSourceKpis }) {
  const t = useT();
  const ig = s.platform === 'instagram';
  const tone: KpiTone | undefined = ig ? undefined : 'facebook';
  return (
    <GradientPanel data-testid={`dash-source-${s.platform}`}>
      <GradientPanelHeader
        brand={ig ? 'instagram' : 'facebook'}
        eyebrow={ig ? t('Instagram') : t('Facebook Page')}
        title={s.name ?? (ig ? t('Instagram account') : t('Facebook Page'))}
      />
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
        <Kpi variant="glass" testId="dash-followers" label={msg('Followers')} icon="group_add" tone={tone ?? 'igOrange'} metric={s.followers} format={formatCompact} />
        <Kpi variant="glass" testId="dash-new-followers" label={msg('New followers')} icon="person_add" tone={tone ?? 'igOrange'} metric={s.newFollowers} />
        <Kpi variant="glass" testId="dash-reach" label={msg('People reached')} icon="groups" tone={tone ?? 'igPink'} metric={s.reach} format={formatCompact}
          hint={msg('Unique people in this period for this account only. Never added to another account or platform.')} />
        <Kpi variant="glass" testId="dash-views" label={ig ? msg('Views') : msg('Views / impressions (Facebook)')} icon="visibility" tone={tone ?? 'igPurple'}
          metric={s.views} format={formatCompact} hint={msg('Organic views of this account. Not added to ad impressions.')} />
        <Kpi variant="glass" testId="dash-interactions" label={msg('Interactions')} icon="favorite" tone={tone ?? 'igPink'} metric={s.interactions} format={formatCompact} />
        <Kpi variant="glass" testId="dash-engagement" label={msg('Engagement rate')} icon="percent" tone={tone ?? 'igPurple'} metric={s.engagementRate} format={pct}
          hint={msg('Interactions ÷ people reached, for this account and the same 28 days.')} />
      </div>
    </GradientPanel>
  );
}

function AdsCard({ a }: { a: AdsCurrencyKpis }) {
  const t = useT();
  const fmt = money(a.currency);
  return (
    <GradientPanel data-testid="dash-ads" data-currency={a.currency ?? 'unknown'}>
      <GradientPanelHeader
        brand="ads"
        eyebrow={t('Lifetime')}
        title={a.currency ? t('Meta ads in {currency}', { currency: a.currency }) : t('Meta ads (currency not reported)')}
        subtitle={t('Lifetime totals at the last sync, not limited to this period · {count} ads', { count: a.ads })}
      />
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
        <Kpi variant="glass" testId="dash-spend" label={msg('Spend')} icon="payments" tone="facebook" metric={a.spend} format={fmt} />
        <Kpi variant="glass" testId="dash-impressions" label={msg('Ad impressions')} icon="visibility" tone="facebook" metric={a.impressions} format={formatCompact} />
        <Kpi variant="glass" testId="dash-clicks" label={msg('Clicks (all)')} icon="ads_click" tone="facebook" metric={a.clicks} format={formatCompact} />
        <Kpi variant="glass" testId="dash-ctr" label={msg('CTR (all clicks)')} icon="percent" tone="facebook" metric={a.ctrAllClicks} format={pct} />
        <Kpi variant="glass" testId="dash-cpc" label={msg('CPC (all clicks)')} icon="price_change" tone="facebook" metric={a.cpcAllClicks} format={fmt} />
        <Kpi variant="glass" testId="dash-cpl" label={msg('Cost per ad lead')} icon="person_add" tone="facebook" metric={a.costPerAdLead} format={fmt}
          hint={msg('Spend of lead-form ads ÷ their leads. Spend of other ads is not included.')} />
      </div>
    </GradientPanel>
  );
}

export function LeadsRow({ leads: l }: { leads: DashLeads }) {
  const t = useT();
  const dup = l.duplicateSubmissions.value ?? 0;
  const part = (m: DashMetric) => shareOf(m.value, l.total.value);
  const allLeads = t('Share of all leads');
  return (
    <div className="space-y-2">
      {/* The two chosen looks: a trend tile for all leads, a progress panel for each kind's share of them. */}
      <div className="grid grid-cols-1 xl:grid-cols-4 gap-4" data-testid="dash-leads">
        <Kpi variant="gradient" testId="dash-leads-total" label={msg('Leads')} icon="person_add" tone="success" metric={l.total}
          hint={msg('Each person counted once per source. Instagram leads cannot be matched to form leads, so one person may appear in both.')} />
        <ProgressPanel count={3} className="xl:col-span-3">
          <Kpi variant="glass" testId="dash-leads-instagram" label={msg('Instagram leads')} icon="chat" tone="igPink" metric={l.instagramConversations} share={part(l.instagramConversations)} shareCaption={allLeads} />
          <Kpi variant="glass" testId="dash-leads-forms" label={msg('Lead-form people')} icon="assignment_ind" tone="facebook" metric={l.adLeadPeople} share={part(l.adLeadPeople)} shareCaption={allLeads} />
          <Kpi variant="glass" testId="dash-leads-strong" label={msg('Strongly qualified')} icon="verified" tone="gold" metric={l.stronglyQualified} share={part(l.stronglyQualified)} shareCaption={allLeads} />
        </ProgressPanel>
      </div>
      <p className="text-body-sm text-text-tertiary">
        {dup > 0 && t('{count} repeat form submissions by the same people are counted once.', { count: dup })}{' '}
        {l.totalIsUpperBound && t('The total may count one person twice (Instagram and a lead form).')}
      </p>
    </div>
  );
}

// Which kinds of source the chosen platform needs but the workspace has not connected (named, never shown as 0).
const SOURCE_LABEL = { instagram: msg('Instagram'), facebook: msg('Facebook Page'), meta_ads: msg('Meta ads') } as const;
type SourceKind = keyof typeof SOURCE_LABEL;
function missingSources(sources: { platform: SourceKind }[], platform: PlatformFilter): SourceKind[] {
  const wanted: SourceKind[] = platform === 'instagram' ? ['instagram'] : platform === 'facebook' ? ['facebook'] : ['instagram', 'facebook', 'meta_ads'];
  const have = new Set(sources.map((s) => s.platform));
  return wanted.filter((k) => !have.has(k));
}

export function LiveDashboardKpis({ platform, days }: { platform: PlatformFilter; days: DashDays }) {
  const t = useT();
  const q = useQuery(`dashboard:metrics:${platform}:${days}`, () => dashboardService.metrics(platform, days), { isEmpty: () => false });
  return (
    <QueryState
      query={q}
      loading={<Skeleton className="h-64" />}
      error={(err, retry) => <ErrorState title={t('Could not load your numbers')} error={err} onRetry={retry} />}
    >
      {(m) => (
        <div className="space-y-4" data-testid="live-dashboard">
          <PeriodLine period={m.period} />
          {m.sources.length === 0 && (
            <Notice tone="warning" title={t('Nothing connected yet')}>
              <span className="flex flex-wrap items-center gap-2">
                {t('Connect an Instagram account, a Facebook Page or Meta ads to see real numbers. Nothing is guessed.')}
                <LinkButton to="/accounts" size="xs" icon="link">
                  {t('Accounts')}
                </LinkButton>
              </span>
            </Notice>
          )}
          {m.sources.length > 0 && missingSources(m.sources, platform).length > 0 && (
            <Notice
              tone="warning"
              title={t('Not connected: {sources}', { sources: missingSources(m.sources, platform).map((k) => t(SOURCE_LABEL[k])).join(', ') })}
            >
              <span className="flex flex-wrap items-center gap-2">
                {t('These numbers are left empty, not guessed. Connect them to see real numbers.')}
                <LinkButton to="/accounts" size="xs" icon="link">
                  {t('Accounts')}
                </LinkButton>
              </span>
            </Notice>
          )}
          {m.organic.map((s) => (
            <SourceCard key={`${s.platform}:${s.accountId}`} s={s} />
          ))}
          {m.ads.map((a) => (
            <AdsCard key={a.currency ?? 'unknown'} a={a} />
          ))}
          <LeadsRow leads={m.leads} />
        </div>
      )}
    </QueryState>
  );
}

// ------------------------------------------------------------------------------------------------ growth
const SERIES_LABEL: Record<GrowthSeries['metric'], string> = {
  reach: msg('People reached per day'),
  followers: msg('Followers'),
  views: msg('Views / impressions per day'),
};

function SeriesChart({ s }: { s: GrowthSeries }) {
  const t = useT();
  const data = s.points.map((p) => ({ label: formatDate(p.date), value: p.value }));
  const known = s.points.filter((p) => p.value !== null).length;
  return (
    <div data-testid={`dash-growth-${s.platform}-${s.metric}`}>
      <p className="text-body-sm font-medium text-text-secondary">
        {s.name ?? s.accountId} · {t(SERIES_LABEL[s.metric])}
      </p>
      {known === 0 ? (
        <p className="text-body-sm text-text-tertiary py-6">{t('No days synced in this period yet.')}</p>
      ) : (
        <div role="img" aria-label={t(SERIES_LABEL[s.metric])} className="h-40 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--chart-track)" strokeDasharray="4 4" />
              <XAxis dataKey="label" tickLine={false} axisLine={false} tick={{ fill: 'var(--app-muted)', fontSize: 11 }} minTickGap={24} />
              <YAxis hide domain={['auto', 'auto']} />
              <Tooltip contentStyle={chartTooltipStyle} formatter={(v: number) => [formatNumber(v), t(SERIES_LABEL[s.metric])]} />
              <Line type="monotone" dataKey="value" stroke={s.platform === 'facebook' ? '#1877F2' : '#ec4899'} strokeWidth={2} dot={false} connectNulls={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
      {known > 0 && known < s.points.length && (
        <p className="text-[0.75rem] text-text-tertiary">{t('{missing} of {days} days have no value from Meta (gaps, not zeros).', { missing: s.points.length - known, days: s.points.length })}</p>
      )}
    </div>
  );
}

export function LiveGrowth({ days }: { days: DashDays }) {
  const t = useT();
  const q = useQuery(`dashboard:growth:${days}`, () => dashboardService.growth(days), { isEmpty: (g) => g.series.length === 0 });
  return (
    <Card className="p-4 space-y-4" data-testid="live-growth">
      <CardHeader title={t('Growth')} subtitle={t('Each account separately, by day. Nothing is added across accounts.')} />
      <QueryState
        query={q}
        loading={<Skeleton className="h-40" />}
        error={(err, retry) => <ErrorState title={t('Could not load growth')} error={err} onRetry={retry} />}
        empty={<EmptyState icon="show_chart" title={t('No growth data yet')} description={t('Connect and sync an account to see daily numbers.')} />}
      >
        {(g) => (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {g.series.map((s) => (
              <SeriesChart key={`${s.platform}:${s.accountId}:${s.metric}`} s={s} />
            ))}
          </div>
        )}
      </QueryState>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ best posts
const METRICS: Array<{ value: BestPostMetric; label: string }> = [
  { value: 'reach', label: msg('Reach') },
  { value: 'likes', label: msg('Likes') },
  { value: 'comments', label: msg('Comments') },
  { value: 'shares', label: msg('Shares') },
  { value: 'saves', label: msg('Saves') },
  { value: 'views', label: msg('Views') },
];

export function LiveBestPosts({ days, platform }: { days: DashDays; platform: PlatformFilter }) {
  const t = useT();
  const [metric, setMetric] = useState<BestPostMetric>('reach');
  const q = useQuery(`dashboard:best:${days}:${metric}`, () => dashboardService.bestPosts(days, metric), {
    isEmpty: (b) => b.platforms.length === 0,
  });
  return (
    <Card className="p-4 space-y-4 lg:col-span-2" data-testid="live-best-posts">
      <CardHeader
        title={t('Best posts')}
        subtitle={t('Posts published in this period, ranked within each platform.')}
        actions={<SegmentedControl<BestPostMetric> size="xs" ariaLabel={t('Rank by')} value={metric} onChange={setMetric}
          options={METRICS.map((m) => ({ value: m.value, label: t(m.label) }))} />}
      />
      <QueryState
        query={q}
        loading={<Skeleton className="h-40" />}
        error={(err, retry) => <ErrorState title={t('Could not load best posts')} error={err} onRetry={retry} />}
        empty={<EmptyState icon="photo_library" title={t('No posts in this period')} description={t('Posts appear here after they are published and synced.')} />}
      >
        {(b) => (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {b.platforms
              .filter((p) => platform === 'all' || p.platform === platform)
              .map((p) => (
                <div key={p.platform} data-testid={`dash-best-${p.platform}`} className="space-y-2">
                  <p className="flex items-center gap-2 text-body-sm font-medium text-text-secondary">
                    {p.platform === 'instagram' ? <InstagramIcon className="h-4 w-4" /> : <FacebookIcon className="h-4 w-4" />}
                    {p.platform === 'instagram' ? t('Instagram') : t('Facebook Page')}
                  </p>
                  {p.notApplicable ? (
                    <p className="text-body-sm text-text-tertiary">{t('Facebook posts do not have this number.')}</p>
                  ) : (
                    <ol className="space-y-2">
                      {p.items.map((post, i) => (
                        <li key={post.id} className="flex items-center gap-3" data-testid="dash-best-item">
                          <span className="tnum text-text-tertiary w-4">{i + 1}</span>
                          <ImageWithFallback src={post.thumbnailUrl ?? undefined} alt="" className="h-10 w-10 rounded-md object-cover" />
                          <span className="min-w-0 flex-1 truncate text-body-sm text-text-primary">
                            {post.permalink ? (
                              <a href={post.permalink} target="_blank" rel="noreferrer noopener" className="hover:underline">
                                {post.caption || t('(no caption)')}
                              </a>
                            ) : (
                              post.caption || t('(no caption)')
                            )}
                          </span>
                          <span className="tnum font-semibold text-text-primary">{formatCompact(post.metricValue)}</span>
                        </li>
                      ))}
                      {p.items.length === 0 && <li className="text-body-sm text-text-tertiary">{t('No post has this number yet.')}</li>}
                    </ol>
                  )}
                  {p.excluded > 0 && (
                    <p className="text-[0.75rem] text-text-tertiary">{t('{count} posts without this number from Meta are not ranked.', { count: p.excluded })}</p>
                  )}
                </div>
              ))}
          </div>
        )}
      </QueryState>
    </Card>
  );
}
