import { useId, type CSSProperties, type ReactNode } from 'react';
import { PageHeader } from '@/components/layout/PageHeader';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { cn, formatCompact, formatNumber, formatPercent } from '@/lib/format';
import { accountService } from '@/services/accounts';
import { dashboardService } from '@/services/dashboard';
import type { DashboardSummary } from '@/types/dashboard';
import type { TrendMetric, TrendPoint } from '@/types/domain';

/**
 * /dashboard/samples: five ways to show the dashboard's numbers, side by side, so the owner can choose a look.
 * Every figure comes from the same sample summary and growth chart data as the dashboard; anything that needs a goal
 * the app does not have is marked "Example target". Not linked from the menu.
 */

const inr = (v: number) => `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 }).format(v)}`;
const share = (part: number | null | undefined, whole: number | null | undefined) => (part != null && whole ? (part / whole) * 100 : null);
const pctText = (v: number | null) => (v == null ? '—' : formatPercent(v, v < 10 ? 1 : 0));

const MINT = '#6ee7b7';
const SKY = '#7dd3fc';
const AMBER = '#fbbf24';
const PINK = '#f472b6';
const GOLD = '#f6a81a';
const FB = '#1877f2';
const IG = '#c13584';
const WHITE = '#ffffff';

/** Example goals (the app has none): shown only with an "Example target" label. */
const EXAMPLE_AD_LEADS = 100;
const EXAMPLE_ENGAGEMENT = 5;
const EXAMPLE_CPL = 2000;

export default function DashboardSamplesPage() {
  const t = useT();
  useDocumentTitle(t('Display samples'));
  const summary = useQuery('dashboard:summary:all', () => dashboardService.summary('all'), { isEmpty: () => false });
  const trends = useQuery('accounts:trends', accountService.trends);

  return (
    <div className="space-y-8">
      <PageHeader title={t('Display samples')} breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Display samples' }]} />
      <Notice tone="demo" icon="palette">
        {t('Samples for choosing a look. Sample data in demo mode.')}
      </Notice>

      <QueryState
        query={summary}
        loading={<Skeleton className="h-96" />}
        error={(err, retry) => <ErrorState title={t('Could not load your numbers')} error={err} onRetry={retry} />}
      >
        {(s) => (
          <div className="space-y-10">
            <Sample n={1} title="Progress tiles" blurb="Shares and progress side by side in one panel.">
              <ProgressTiles s={s} />
            </Sample>
            <Sample n={2} title="Trend tiles" blurb="The big number, how it moved since last month, and its day-by-day shape. From the Instagram growth chart.">
              <QueryState query={trends} loading={<Skeleton className="h-44" />}>
                {(d) => <TrendTiles data={d} />}
              </QueryState>
            </Sample>
            <Sample n={3} title="Facebook vs Instagram" blurb="Each measure as one bar, split between the two platforms.">
              <SplitBars s={s} />
            </Sample>
            <Sample n={4} title="Lead funnel" blurb="How many leads are left at each step.">
              <Funnel s={s} />
            </Sample>
            <Sample n={5} title="Ring gauges" blurb="One number against a goal, shown as a ring.">
              <RingGauges s={s} />
            </Sample>
          </div>
        )}
      </QueryState>
    </div>
  );
}

function Sample({ n, title, blurb, children }: { n: number; title: string; blurb: string; children: ReactNode }) {
  const t = useT();
  const id = `sample-${n}`;
  return (
    <section aria-labelledby={id} className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 id={id} className="font-heading text-[1.125rem] font-bold text-text-primary flex items-center gap-2">
          <span aria-hidden className="grad-icon grad-icon-gold !w-7 !h-7 !rounded-[8px] text-[0.875rem] font-extrabold">
            {n}
          </span>
          <span>
            {n} · {t(title)}
          </span>
        </h2>
        <p className="text-body-sm text-text-secondary">{t(blurb)}</p>
      </div>
      {children}
    </section>
  );
}

function GoldIcon({ name, size = 40 }: { name: string; size?: number }) {
  return (
    <span aria-hidden className="grad-icon grad-icon-gold" style={{ width: size, height: size }}>
      <Icon name={name} className="text-[1.3rem]" />
    </span>
  );
}

/* ------------------------------------------------------------------------------------------ 1 · Progress tiles */

function ProgressTiles({ s }: { s: DashboardSummary }) {
  const t = useT();
  const k = s.kpis;
  const fb = s.byPlatform.facebook;
  const ig = s.byPlatform.instagram;
  const tiles = [
    { icon: 'photo_camera', label: 'Instagram leads', value: formatNumber(ig.leads), pct: share(ig.leads, k.leads), color: MINT, note: t('Share of all leads') },
    { icon: 'payments', label: 'Facebook spend', value: fb.adSpendInr == null ? '—' : inr(fb.adSpendInr), pct: share(fb.adSpendInr, k.adSpendInr), color: SKY, note: t('Share of total spent') },
    { icon: 'verified', label: 'Strongly qualified', value: formatNumber(k.qualifiedLeads), pct: share(k.qualifiedLeads, k.leads), color: AMBER, note: t('Share of all leads') },
    {
      icon: 'assignment',
      label: 'Ad leads',
      value: formatNumber(k.adLeads),
      pct: share(k.adLeads, EXAMPLE_AD_LEADS),
      color: PINK,
      note: t('Example target: {value}', { value: formatNumber(EXAMPLE_AD_LEADS) }),
    },
  ];
  return (
    <div className="grad-panel card3d on-grad p-5 sm:p-6 space-y-4">
      <div className="flex items-center gap-3">
        <GoldIcon name="donut_large" />
        <div className="min-w-0">
          <p className="panel-eyebrow">{t('All leads')}</p>
          <p className="font-heading font-extrabold text-[1.5rem] leading-tight tnum" style={{ color: WHITE }}>
            {formatNumber(k.leads)}
          </p>
        </div>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
        {tiles.map((tile) => (
          <div key={tile.label} className="glass p-4 flex flex-col gap-2 min-w-0">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-2 min-w-0 text-[0.875rem] font-semibold" style={{ color: 'rgba(255,255,255,0.92)' }}>
                <span className="flex shrink-0" style={{ color: tile.color }}>
                  <Icon name={tile.icon} className="text-[1.25rem]" />
                </span>
                <span className="min-w-0 break-words">{t(tile.label)}</span>
              </span>
              <span className="font-bold tnum text-[0.9375rem] shrink-0" style={{ color: tile.color }}>
                {pctText(tile.pct)}
              </span>
            </div>
            <span className="font-heading font-extrabold text-[1.75rem] leading-none tracking-tight tnum" style={{ color: WHITE }}>
              {tile.value}
            </span>
            <Bar pct={tile.pct} color={tile.color} />
            <span className="text-[0.75rem]" style={{ color: 'rgba(255,255,255,0.75)' }}>
              {tile.note}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function Bar({ pct, color }: { pct: number | null; color: string }) {
  return (
    <div className="h-1.5 overflow-hidden rounded-[9999px]" style={{ background: 'rgba(255,255,255,0.15)' }}>
      <div className="h-full rounded-[9999px]" style={{ width: `${Math.min(100, Math.max(pct ?? 0, pct ? 2 : 0))}%`, background: color }} />
    </div>
  );
}

/* ------------------------------------------------------------------------------------------ 2 · Trend tiles */

const TREND_TILES: Array<{ metric: Extract<TrendMetric, 'views' | 'reach' | 'engagement' | 'leads'>; label: string; icon: string; grad: string }> = [
  { metric: 'views', label: 'Views', icon: 'visibility', grad: 'grad-teal' },
  { metric: 'reach', label: 'Reach', icon: 'groups', grad: 'grad-crimson' },
  { metric: 'engagement', label: 'Engagement', icon: 'favorite', grad: 'grad-orange' },
  { metric: 'leads', label: 'Leads', icon: 'person_add', grad: 'grad-violet' },
];

function TrendTiles({ data }: { data: Record<TrendMetric, TrendPoint[]> }) {
  const t = useT();
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      {TREND_TILES.map(({ metric, label, icon, grad }) => {
        const points = data[metric] ?? [];
        const isRate = metric === 'engagement';
        const sum = (key: 'current' | 'previous') => points.reduce((a, p) => a + p[key], 0);
        const cur = isRate ? sum('current') / (points.length || 1) : sum('current');
        const prev = isRate ? sum('previous') / (points.length || 1) : sum('previous');
        const change = prev ? ((cur - prev) / prev) * 100 : null;
        const up = (change ?? 0) >= 0;
        return (
          <div key={metric} className={cn('card3d on-grad p-5 flex flex-col gap-3 min-w-0', grad)}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-[1rem] min-w-0">{t(label)}</span>
              <GoldIcon name={icon} />
            </div>
            <div className="flex items-end justify-between gap-3">
              <span className="font-heading font-extrabold text-[2rem] leading-none tracking-tight tnum" style={{ color: WHITE }}>
                {isRate ? formatPercent(cur) : formatCompact(cur)}
              </span>
              <Sparkline values={points.map((p) => p.current)} />
            </div>
            {change != null && (
              <span
                className="self-start inline-flex items-center gap-1 rounded-[14px] px-2.5 py-1 text-[0.8125rem] font-semibold tnum"
                style={{ background: up ? 'rgba(16,185,129,0.28)' : 'rgba(244,63,94,0.28)', color: up ? '#bbf7d0' : '#fecdd3' }}
              >
                <Icon name={up ? 'arrow_upward' : 'arrow_downward'} className="text-[0.9rem]" />
                {Math.abs(change).toFixed(1)}% {t('vs last month')}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

function Sparkline({ values, width = 112, height = 40 }: { values: number[]; width?: number; height?: number }) {
  const id = `spark${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  if (values.length < 2) return null;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * width, height - 3 - ((v - min) / span) * (height - 6)] as const);
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden className="shrink-0 overflow-visible">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={GOLD} stopOpacity="0.45" />
          <stop offset="100%" stopColor={GOLD} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${line} L${width},${height} L0,${height} Z`} fill={`url(#${id})`} />
      <path d={line} fill="none" stroke={GOLD} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/* ------------------------------------------------------------------------------------------ 3 · Facebook vs Instagram */

function SplitBars({ s }: { s: DashboardSummary }) {
  const t = useT();
  const fb = s.byPlatform.facebook;
  const ig = s.byPlatform.instagram;
  const rows = [
    { label: 'Leads', fb: fb.leads, ig: ig.leads, fmt: formatNumber },
    { label: 'Spend', fb: fb.adSpendInr, ig: ig.adSpendInr, fmt: inr },
    { label: 'Followers', fb: fb.followers, ig: ig.followers, fmt: (v: number) => formatCompact(v) },
    { label: 'People reached', fb: fb.reach, ig: ig.reach, fmt: (v: number) => formatCompact(v) },
  ];
  return (
    <div className="grad-panel card3d on-grad p-5 sm:p-6 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <GoldIcon name="compare_arrows" />
          <p className="panel-eyebrow">{t('Facebook vs Instagram')}</p>
        </div>
        <div className="flex items-center gap-4 text-[0.8125rem] font-semibold">
          <Swatch color={FB} label={t('Facebook')} />
          <Swatch color={IG} label={t('Instagram')} />
        </div>
      </div>
      {rows.map((r) => {
        const total = (r.fb ?? 0) + (r.ig ?? 0);
        const fbPct = total ? ((r.fb ?? 0) / total) * 100 : 50;
        const igPct = 100 - fbPct;
        return (
          <div key={r.label} className="space-y-1.5">
            <div className="flex items-baseline justify-between gap-2 text-[0.875rem]">
              <span className="font-semibold">{t(r.label)}</span>
              <span className="tnum" style={{ color: 'rgba(255,255,255,0.8)' }}>
                {r.fmt(total)}
              </span>
            </div>
            <div className="flex h-8 gap-[2px] overflow-hidden rounded-[10px]">
              <Segment pct={fbPct} color={FB} />
              <Segment pct={igPct} color={IG} />
            </div>
            <div className="flex justify-between gap-2 text-[0.75rem] tnum" style={{ color: 'rgba(255,255,255,0.85)' }}>
              <span>
                {t('Facebook')} {r.fb == null ? '—' : r.fmt(r.fb)}
              </span>
              <span className="text-right">
                {t('Instagram')} {r.ig == null ? '—' : r.fmt(r.ig)}
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function Segment({ pct, color }: { pct: number; color: string }) {
  return (
    <div className="flex items-center justify-center min-w-[4px] text-[0.75rem] font-bold tnum" style={{ width: `${Math.max(pct, 1.5)}%`, background: color, color: WHITE }}>
      {pct >= 12 ? pctText(pct) : null}
    </div>
  );
}

function Swatch({ color, label }: { color: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span aria-hidden className="inline-block h-3 w-3 rounded-[4px]" style={{ background: color }} />
      {label}
    </span>
  );
}

/* ------------------------------------------------------------------------------------------ 4 · Lead funnel */

function Funnel({ s }: { s: DashboardSummary }) {
  const t = useT();
  const k = s.kpis;
  const steps = [
    { label: 'All leads', value: k.leads, icon: 'groups', grad: 'grad-teal', width: 100 },
    { label: 'Ad leads', value: k.adLeads, icon: 'assignment', grad: 'grad-crimson', width: 78 },
    { label: 'Strongly qualified', value: k.qualifiedLeads, icon: 'verified', grad: 'grad-orange', width: 56 },
  ];
  return (
    <div className="bg-surface-card border border-border-strong rounded-[22px] shadow-card p-5 sm:p-6">
      <ol className="flex flex-col items-center gap-1">
        {steps.map((step, i) => {
          const prev = i ? steps[i - 1].value : null;
          const drop = prev && step.value != null ? (1 - step.value / prev) * 100 : null;
          return (
            <li key={step.label} className="w-full flex flex-col items-center gap-1">
              {drop != null && (
                <span className="inline-flex items-center gap-1 text-[0.8125rem] font-semibold text-text-secondary tnum">
                  <Icon name="south" className="text-[1rem]" />
                  {t('{pct} fewer', { pct: pctText(drop) })}
                </span>
              )}
              <div
                className={cn('card3d on-grad flex items-center justify-between gap-3 px-4 py-3 min-w-0 max-w-full', step.grad)}
                style={{ width: `${step.width}%`, minWidth: 'min(100%, 260px)' }}
              >
                <span className="flex items-center gap-3 min-w-0">
                  <GoldIcon name={step.icon} size={36} />
                  <span className="font-bold min-w-0 break-words">{t(step.label)}</span>
                </span>
                <span className="text-right shrink-0">
                  <span className="block font-heading font-extrabold text-[1.5rem] leading-none tnum" style={{ color: WHITE }}>
                    {formatNumber(step.value)}
                  </span>
                  {i > 0 && (
                    <span className="block text-[0.75rem] tnum" style={{ color: 'rgba(255,255,255,0.8)' }}>
                      {t('{pct} of all leads', { pct: pctText(share(step.value, k.leads)) })}
                    </span>
                  )}
                </span>
              </div>
            </li>
          );
        })}
      </ol>
      <p className="mt-4 text-[0.75rem] text-text-tertiary text-center">{t('Strongly qualified counts every lead, not only ad leads.')}</p>
    </div>
  );
}

/* ------------------------------------------------------------------------------------------ 5 · Ring gauges */

function RingGauges({ s }: { s: DashboardSummary }) {
  const t = useT();
  const k = s.kpis;
  const fb = s.byPlatform.facebook;
  const ig = s.byPlatform.instagram;
  const igShare = share(ig.leads, k.leads);
  const fbSpendShare = share(fb.adSpendInr, k.adSpendInr);
  const gauges = [
    {
      label: 'Engagement',
      grad: 'grad-teal',
      value: formatPercent(k.engagementRate),
      fraction: k.engagementRate == null ? 0 : k.engagementRate / EXAMPLE_ENGAGEMENT,
      note: t('Example target: {value}', { value: formatPercent(EXAMPLE_ENGAGEMENT, 0) }),
    },
    {
      label: 'Cost per ad lead',
      grad: 'grad-crimson',
      value: k.costPerLeadInr == null ? '—' : inr(k.costPerLeadInr),
      // Lower is better: the ring is full when the cost is at or under the example target.
      fraction: k.costPerLeadInr ? EXAMPLE_CPL / k.costPerLeadInr : 0,
      note: `${t('Example target: {value}', { value: inr(EXAMPLE_CPL) })} · ${t('Lower is better')}`,
    },
    { label: 'Instagram leads', grad: 'grad-orange', value: pctText(igShare), fraction: (igShare ?? 0) / 100, note: `${formatNumber(ig.leads)} · ${t('Share of all leads')}` },
    {
      label: 'Facebook spend',
      grad: 'grad-violet',
      value: pctText(fbSpendShare),
      fraction: (fbSpendShare ?? 0) / 100,
      note: `${fb.adSpendInr == null ? '—' : inr(fb.adSpendInr)} · ${t('Share of total spent')}`,
    },
  ];
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      {gauges.map((g) => (
        <div key={g.label} className={cn('card3d on-grad p-5 flex flex-col items-center text-center gap-3 min-w-0', g.grad)}>
          <span className="font-bold text-[1rem]">{t(g.label)}</span>
          <Ring fraction={g.fraction}>
            <span className="font-heading font-extrabold text-[1.25rem] leading-none tnum" style={{ color: WHITE }}>
              {g.value}
            </span>
          </Ring>
          <span className="text-[0.75rem]" style={{ color: 'rgba(255,255,255,0.85)' }}>
            {g.note}
          </span>
        </div>
      ))}
    </div>
  );
}

function Ring({ fraction, children }: { fraction: number; children: ReactNode }) {
  const r = 42;
  const c = 2 * Math.PI * r;
  const f = Math.min(1, Math.max(0, fraction));
  return (
    <div className="relative h-32 w-32">
      <svg viewBox="0 0 100 100" className="h-full w-full" style={{ transform: 'rotate(-90deg)' } as CSSProperties} aria-hidden>
        <circle cx="50" cy="50" r={r} fill="none" stroke="rgba(255,255,255,0.16)" strokeWidth="9" />
        <circle cx="50" cy="50" r={r} fill="none" stroke={GOLD} strokeWidth="9" strokeLinecap="round" strokeDasharray={`${(f * c).toFixed(2)} ${c.toFixed(2)}`} />
      </svg>
      <div className="absolute inset-0 grid place-items-center px-3">{children}</div>
    </div>
  );
}
