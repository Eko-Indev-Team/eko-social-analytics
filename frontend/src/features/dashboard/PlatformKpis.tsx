import { useNavigate } from 'react-router-dom';
import { LinkButton } from '@/components/ui/Button';
import { KpiCard } from '@/components/ui/KpiCard';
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
 * Dashboard headline numbers from GET /dashboard/summary for All / Facebook / Instagram.
 * A second row shows ad spend, ad leads and cost per lead for every choice (Meta ads run on both platforms); with All
 * selected a Facebook vs Instagram cost comparison follows.
 * Numbers the server could not get (source not connected) say so instead of showing 0.
 */
export function PlatformKpis({ summary, platform, overview, trends }: {
  summary: DashboardSummary;
  platform: PlatformFilter;
  /** Instagram account totals and their day-by-day series (the growth chart's data). With Instagram selected, reach and
   * engagement are those same totals, so their cards show the change vs last month and a sparkline. */
  overview?: AccountOverview;
  trends?: Record<TrendMetric, TrendPoint[]>;
}) {
  const t = useT();
  const igSeries = (m: TrendMetric, total: number | null | undefined, own: number | undefined) =>
    platform === 'instagram' && overview && trends?.[m]?.length && total !== null && total !== undefined && total === own
      ? { trend: trends[m].map((p) => p.current) }
      : {};
  const reachTrend = igSeries('reach', summary.kpis.reach, overview?.reach.value);
  const engagementTrend = igSeries('engagement', summary.kpis.engagementRate, overview?.engagementRate.value);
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

  const leadsTo = platform === 'all' ? '/leads' : `/leads?platform=${platform}`;
  const reachHint = platform === 'all' ? msg('Facebook and Instagram added together. Someone who saw both counts twice.') : undefined;
  const followersLabel = platform === 'facebook' ? msg('Page followers') : platform === 'instagram' ? msg('Followers') : msg('Followers (both)');
  const tone = platform === 'facebook' ? 'facebook' : undefined;
  const adTone = platform === 'instagram' ? 'igPink' : 'facebook';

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
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" data-testid="platform-kpis">
        <KpiCard variant="gradient" label={msg('People reached')} icon="groups" tone={tone ?? 'teal'} hint={reachHint} {...show('reach', k.reach, formatCompact)} {...reachTrend} delta={reachTrend.trend ? overview?.reach.delta : undefined} deltaLabel={reachTrend.trend ? msg('vs last month') : undefined} />
        <KpiCard
          variant="gradient"
          label={msg('Engagement')}
          icon="favorite"
          tone={tone ?? 'igPurple'}
          hint={msg('Likes, comments, shares and saves as a share of people reached.')}
          {...show('engagementRate', k.engagementRate, (v) => formatPercent(v))}
          {...engagementTrend}
          delta={engagementTrend.trend ? overview?.engagementRate.delta : undefined}
          deltaLabel={engagementTrend.trend ? msg('vs last month') : undefined}
        />
        <KpiCard
          variant="gradient"
          label={platform === 'facebook' ? msg('Facebook leads') : platform === 'instagram' ? msg('Instagram leads') : msg('All leads')}
          icon="person_add"
          highlight
          onClick={() => navigate(leadsTo)}
          {...show('leads', k.leads, formatNumber)}
        />
        <KpiCard variant="gradient" label={followersLabel} icon="group_add" tone={tone ?? 'igOrange'} {...show('followers', k.followers, formatCompact)} />
      </div>
      {platform === 'all' && (
        <div className="grid grid-cols-2 gap-4" data-testid="platform-leads">
          <KpiCard
          variant="gradient"
            label={msg('Facebook leads')}
            icon="person_add"
            tone="facebook"
            hint={msg('Leads from Facebook ad placements and the Facebook Page.')}
            onClick={() => navigate('/leads?platform=facebook')}
            {...show('leads', summary.byPlatform.facebook.leads, formatNumber)}
          />
          <KpiCard
          variant="gradient"
            label={msg('Instagram leads')}
            icon="person_add"
            tone="igPink"
            hint={msg('Instagram comment and DM leads plus leads from Instagram ad placements.')}
            onClick={() => navigate('/leads?platform=instagram')}
            {...show('leads', summary.byPlatform.instagram.leads, formatNumber)}
          />
        </div>
      )}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" data-testid="ads-kpis">
        <KpiCard
          variant="gradient"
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
        <KpiCard variant="gradient" label={msg('Ad leads')} icon="assignment" tone={adTone} onClick={() => navigate(leadsTo)} {...show('adLeads', adLeads, formatNumber)} />
        <KpiCard
          variant="gradient"
          label={msg('Cost per ad lead')}
          icon="request_quote"
          tone="warning"
          hint={msg('Only ad leads count, because that is where the money is spent: total spent on ads divided by ad leads. Comment and DM leads are free.')}
          {...show('costPerLeadInr', ad.costPerLeadInr, inr)}
        />
        <KpiCard
          variant="gradient"
          label={msg('Strongly qualified')}
          icon="verified"
          tone="success"
          hint={msg('Leads that fit SBI, or said yes to ESAF.')}
          {...show('qualifiedLeads', k.qualifiedLeads, formatNumber)}
        />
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
