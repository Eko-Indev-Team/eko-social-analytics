import { useNavigate } from 'react-router-dom';
import { LinkButton } from '@/components/ui/Button';
import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { TrendRow } from '@/components/ui/TrendTile';
import { seriesChange } from '@/components/charts/Sparkline';
import { Notice } from '@/components/ui/Misc';
import { Skeleton } from '@/components/ui/States';
import { PlatformCostComparison, SpentSplitLine, totalSpent } from '@/features/ads/PlatformCostComparison';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatNumber, formatPercent } from '@/lib/format';
import type { DashboardKpiSet, DashboardSummary } from '@/types/dashboard';
import type { PlatformFilter } from '@/types/platform';
import type { AccountOverview, TrendMetric, TrendPoint } from '@/types/domain';

const inr = (v: number) => `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: v < 1000 ? 2 : 0 }).format(v)}`;

type Source = keyof DashboardSummary['sources'];

/** Which sources feed each number on the chosen platform (a number is shown as "not connected" when they are all missing). */
function sourcesFor(kpi: keyof DashboardKpiSet, platform: PlatformFilter): Source[] {
  const ads: Source[] = ['facebookAds'];
  if (kpi === 'adSpendInr' || kpi === 'costPerLeadInr' || kpi === 'adLeads') return ads;
  if (platform === 'instagram') return kpi === 'leads' || kpi === 'qualifiedLeads' ? ['instagram', 'facebookAds'] : ['instagram'];
  if (platform === 'facebook') return kpi === 'followers' || kpi === 'engagementRate' ? ['facebookPage'] : ['facebookPage', 'facebookAds'];
  return ['instagram', 'facebookAds', 'facebookPage'];
}

const SOURCE_LABEL: Record<Source, string> = {
  instagram: msg('Instagram'),
  facebookAds: msg('Meta ads'),
  facebookPage: msg('Facebook Page'),
};

/**
 * Dashboard headline numbers from GET /dashboard/summary for All / Facebook / Instagram, in the two chosen looks:
 * trend tiles (sample 2) for numbers over time (reach, engagement, leads, followers, spend, cost per lead) and progress
 * panels (sample 1) for parts of a whole (each platform's and ad / strongly qualified leads' share of all leads, each
 * platform's share of spend). With All selected a Facebook vs Instagram cost comparison follows.
 * Numbers the server could not get (source not connected) say so instead of showing 0.
 */
export function PlatformKpis({ summary, platform, trends }: {
  summary: DashboardSummary;
  platform: PlatformFilter;
  /** Instagram account totals (kept for callers; the tiles read `trends`). */
  overview?: AccountOverview;
  /** The growth chart's day-by-day series: sparklines and the change vs last month on the trend tiles. */
  trends?: Record<TrendMetric, TrendPoint[]>;
}) {
  const t = useT();
  // The growth chart's day-by-day series (Instagram; the samples page uses the same data): a sparkline and the change
  // vs last month on the trend tiles. Facebook has no daily series, so its tiles show the number alone.
  const series = (m: TrendMetric) => {
    const points = platform !== 'facebook' ? trends?.[m] : undefined;
    if (!points?.length) return {};
    return {
      trend: points.map((p) => p.current),
      delta: seriesChange(points, m === 'engagement') ?? undefined,
      deltaLabel: platform === 'instagram' ? msg('vs last month') : msg('Instagram vs last month'),
    };
  };
  const navigate = useNavigate();
  const k = summary.kpis;
  // Ad cost always comes from the platform's own split (byPlatform), or the totals for All.
  const ad = platform === 'all' ? k : summary.byPlatform[platform];
  // The server's own count of stored lead-form leads (X-3); null = not available. Never estimated from spend ÷ CPL.
  const adLeads = ad.adLeads;
  // "Total spent" is always Facebook + Instagram combined; the selected platform's share is shown under it.
  const spent = totalSpent(summary.byPlatform.facebook.adSpendInr, summary.byPlatform.instagram.adSpendInr) ?? summary.kpis.adSpendInr ?? null;
  const missing = (Object.keys(summary.sources) as Source[]).filter(
    (s) => !summary.sources[s] && (platform === 'all' || (platform === 'instagram' ? s !== 'facebookPage' : s !== 'instagram')),
  );

  /** Value + "not connected" footnote for one number. */
  const show = (kpi: keyof DashboardKpiSet, value: number | null | undefined, format: (v: number) => string) => {
    if (value !== null && value !== undefined) return { value: format(value) };
    const off = sourcesFor(kpi, platform).filter((s) => !summary.sources[s]);
    return {
      value: '—',
      footnote: off.length
        ? t('{source} not connected', {
            source: off.map((s) => t(SOURCE_LABEL[s])).join(' / '),
          })
        : t('No data yet'),
    };
  };

  /** Value + caption of a progress tile: the caption says what the share is of, or why the number is missing. */
  const tile = (kpi: keyof DashboardKpiSet, value: number | null | undefined, format: (v: number) => string, caption: string) => {
    const shown = show(kpi, value, format);
    return { value: shown.value, caption: shown.footnote ?? caption };
  };
  const allLeadsCaption = t('Share of all leads');
  const leadsCaption = platform === 'all' ? allLeadsCaption : platform === 'facebook' ? t('Share of Facebook leads') : t('Share of Instagram leads');
  const spentCaption = t('Share of total spent');

  const leadsTo = platform === 'all' ? '/leads' : `/leads?platform=${platform}`;
  const reachHint = platform === 'all' ? msg('Facebook and Instagram added together. Someone who saw both counts twice.') : undefined;
  const followersLabel = platform === 'facebook' ? msg('Page followers') : platform === 'instagram' ? msg('Followers') : msg('Followers (both)');
  const tone = platform === 'facebook' ? 'facebook' : undefined;

  return (
    <div className="space-y-4">
      {missing.length > 0 && (
        <Notice
          tone="warning"
          title={t('Not connected: {sources}', {
            sources: missing.map((s) => t(SOURCE_LABEL[s])).join(', '),
          })}
        >
          <span className="flex flex-wrap items-center gap-2">
            {t('These numbers are left empty, not guessed. Connect them to see real numbers.')}
            <LinkButton to="/accounts" size="xs" icon="link">
              {t('Accounts')}
            </LinkButton>
          </span>
        </Notice>
      )}
      <TrendRow testId="platform-kpis">
        <KpiCard label={msg('People reached')} icon="groups" tone={tone ?? 'teal'} hint={reachHint} {...show('reach', k.reach, formatCompact)} {...series('reach')} />
        <KpiCard
          label={msg('Engagement')}
          icon="favorite"
          tone={tone ?? 'igPurple'}
          hint={msg('Likes, comments, shares and saves as a share of people reached.')}
          {...show('engagementRate', k.engagementRate, (v) => formatPercent(v))}
          {...series('engagement')}
        />
        <KpiCard
          label={platform === 'facebook' ? msg('Facebook leads') : platform === 'instagram' ? msg('Instagram leads') : msg('All leads')}
          icon="person_add"
          highlight
          onClick={() => navigate(leadsTo)}
          {...show('leads', k.leads, formatNumber)}
          {...series('leads')}
        />
        <KpiCard label={followersLabel} icon="group_add" tone={tone ?? 'igOrange'} {...show('followers', k.followers, formatCompact)} />
      </TrendRow>
      <ProgressPanel
        title={platform === 'all' ? msg('All leads') : platform === 'facebook' ? msg('Facebook leads') : msg('Instagram leads')}
        total={k.leads === null || k.leads === undefined ? '—' : formatNumber(k.leads)}
        count={platform === 'all' ? 4 : 2}
        testId={platform === 'all' ? 'platform-leads' : 'lead-shares'}
      >
        {platform === 'all' && (
          <>
            <ProgressTile
              label={msg('Facebook leads')}
              icon="thumb_up"
              color="sky"
              hint={msg('Leads from Facebook ad placements and the Facebook Page.')}
              onClick={() => navigate('/leads?platform=facebook')}
              share={shareOf(summary.byPlatform.facebook.leads, k.leads)}
              {...tile('leads', summary.byPlatform.facebook.leads, formatNumber, allLeadsCaption)}
            />
            <ProgressTile
              label={msg('Instagram leads')}
              icon="photo_camera"
              color="pink"
              hint={msg('Instagram comment and DM leads plus leads from Instagram ad placements.')}
              onClick={() => navigate('/leads?platform=instagram')}
              share={shareOf(summary.byPlatform.instagram.leads, k.leads)}
              {...tile('leads', summary.byPlatform.instagram.leads, formatNumber, allLeadsCaption)}
            />
          </>
        )}
        <ProgressTile label={msg('Ad leads')} icon="assignment" color="amber" onClick={() => navigate(leadsTo)} share={shareOf(adLeads, k.leads)} {...tile('adLeads', adLeads, formatNumber, leadsCaption)} />
        <ProgressTile
          label={msg('Strongly qualified')}
          icon="verified"
          color="mint"
          hint={msg('Leads that fit SBI, or said yes to ESAF.')}
          share={shareOf(k.qualifiedLeads, k.leads)}
          {...tile('qualifiedLeads', k.qualifiedLeads, formatNumber, leadsCaption)}
        />
      </ProgressPanel>
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4" data-testid="ads-kpis">
        <KpiCard
          label={msg('Total spent')}
          icon="payments"
          tone="gold"
          hint={msg('Facebook and Instagram ads together, whichever platform is selected.')}
          {...show('adSpendInr', spent, inr)}
          footnote={
            spent !== null ? (
              <SpentSplitLine
                facebook={summary.byPlatform.facebook.adSpendInr}
                instagram={summary.byPlatform.instagram.adSpendInr}
                highlight={platform === 'all' ? null : platform}
              />
            ) : (
              show('adSpendInr', null, inr).footnote
            )
          }
        />
        <KpiCard
          label={msg('Cost per ad lead')}
          icon="request_quote"
          tone="warning"
          hint={msg('Only ad leads count, because that is where the money is spent: total spent on ads divided by ad leads. Comment and DM leads are free.')}
          {...show('costPerLeadInr', ad.costPerLeadInr, inr)}
        />
        <ProgressPanel title={msg('Share of total spent')} icon="pie_chart" count={2} className="sm:col-span-2">
          <ProgressTile label={msg('Facebook spend')} icon="thumb_up" color="sky" share={shareOf(summary.byPlatform.facebook.adSpendInr, spent)} {...tile('adSpendInr', summary.byPlatform.facebook.adSpendInr, inr, spentCaption)} />
          <ProgressTile label={msg('Instagram spend')} icon="photo_camera" color="pink" share={shareOf(summary.byPlatform.instagram.adSpendInr, spent)} {...tile('adSpendInr', summary.byPlatform.instagram.adSpendInr, inr, spentCaption)} />
        </ProgressPanel>
      </div>
      {summary.notes && summary.notes.length > 0 && (
        <ul className="text-[0.75rem] text-text-tertiary space-y-0.5">
          {summary.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
      {platform === 'all' && summary.sources.facebookAds && (
        <PlatformCostComparison
          gradient
          split={{
            facebook: {
              spend: summary.byPlatform.facebook.adSpendInr,
              leads: summary.byPlatform.facebook.adLeads,
              cpl: summary.byPlatform.facebook.costPerLeadInr,
              websiteSignups: summary.byPlatform.facebook.websiteSignups,
              costPerSignup: summary.byPlatform.facebook.costPerSignupInr,
            },
            instagram: {
              spend: summary.byPlatform.instagram.adSpendInr,
              leads: summary.byPlatform.instagram.adLeads,
              cpl: summary.byPlatform.instagram.costPerLeadInr,
              websiteSignups: summary.byPlatform.instagram.websiteSignups,
              costPerSignup: summary.byPlatform.instagram.costPerSignupInr,
            },
            signupsPlatformUnknown: summary.signupsPlatformUnknown,
          }}
        />
      )}
    </div>
  );
}

export function PlatformKpisSkeleton({ rows = 1 }: { rows?: number }) {
  return (
    <div className="space-y-4">
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} className="h-28" />
          ))}
        </div>
      ))}
    </div>
  );
}
