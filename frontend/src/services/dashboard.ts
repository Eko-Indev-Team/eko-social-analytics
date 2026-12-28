import { accountOverview } from '@/data/overview';
import { executiveBrief } from '@/data/dashboard';
import { apiClient } from '@/lib/api/client';
import { fromSource } from '@/lib/api/source';
import { demoAdLeadStore, demoAdsSummary } from '@/services/ads';
import { demoInstagramLeadStore } from '@/services/leads';
import type { BestPostMetric, DashboardBestPosts, DashboardGrowth, DashboardKpiSet, DashboardMetrics, DashboardSummary, DashDays } from '@/types/dashboard';
import type { PlatformFilter } from '@/types/platform';

/** Sample Facebook Page numbers (demo mode only; api mode reads the Page tables, or reports them as not connected). */
const DEMO_FACEBOOK_PAGE = { followers: 12_400, reach: 18_600, impressions: 41_200, engagementRate: 3.1 };

const isStrong = (s: string | null | undefined) => s === 'sbi_strong' || s === 'esaf_strong';
const round2 = (v: number) => Math.round(v * 100) / 100;

/** Demo dashboard summary per platform, built from the same sample stores the other screens use, so numbers agree. */
export function demoDashboardSummary(platform: PlatformFilter): DashboardSummary {
  const ads = demoAdsSummary();
  const adLeads = demoAdLeadStore();
  const fbAd = adLeads.filter((l) => l.platform !== 'instagram');
  const igAd = adLeads.filter((l) => l.platform === 'instagram');
  // Same per-platform split as the Ads screens (spend parts add up to the Ads total).
  const split = ads.byPlatform!;
  const fbShare = adLeads.length ? fbAd.length / adLeads.length : 0;
  const fbSpend = split.facebook.spend ?? 0;
  const igSpend = split.instagram.spend ?? 0;
  const igOrganicStrong = demoInstagramLeadStore().filter((l) => isStrong(l.qualificationStatus)).length;

  const facebook: DashboardKpiSet = {
    reach: (split.facebook.reach ?? Math.round((ads.reach ?? 0) * fbShare)) + DEMO_FACEBOOK_PAGE.reach,
    impressions: (split.facebook.impressions ?? Math.round(ads.impressions * fbShare)) + DEMO_FACEBOOK_PAGE.impressions,
    engagementRate: DEMO_FACEBOOK_PAGE.engagementRate,
    leads: fbAd.length,
    qualifiedLeads: fbAd.filter((l) => isStrong(l.qualificationStatus)).length,
    adSpendInr: fbSpend,
    costPerLeadInr: fbAd.length ? round2(fbSpend / fbAd.length) : null,
    followers: DEMO_FACEBOOK_PAGE.followers,
    adLeads: fbAd.length,
    websiteSignups: split.facebook.websiteSignups ?? null,
    costPerSignupInr: split.facebook.costPerSignup ?? null,
  };
  const instagram: DashboardKpiSet = {
    reach: accountOverview.reach.value,
    impressions: accountOverview.views.value,
    engagementRate: accountOverview.engagementRate.value,
    leads: accountOverview.leads.value + igAd.length,
    qualifiedLeads: igOrganicStrong + igAd.filter((l) => isStrong(l.qualificationStatus)).length,
    adSpendInr: igSpend,
    costPerLeadInr: igAd.length ? round2(igSpend / igAd.length) : null,
    followers: accountOverview.followers,
    adLeads: igAd.length,
    websiteSignups: split.instagram.websiteSignups ?? null,
    costPerSignupInr: split.instagram.costPerSignup ?? null,
  };
  const sum = (k: keyof DashboardKpiSet) => (facebook[k] ?? 0) + (instagram[k] ?? 0);
  const all: DashboardKpiSet = {
    // People can see both, so summed reach can count someone twice (said in the UI hint).
    reach: sum('reach'),
    impressions: sum('impressions'),
    engagementRate: round2(((facebook.engagementRate ?? 0) * (facebook.reach ?? 0) + (instagram.engagementRate ?? 0) * (instagram.reach ?? 0)) / sum('reach')),
    leads: sum('leads'),
    qualifiedLeads: sum('qualifiedLeads'),
    adSpendInr: sum('adSpendInr'),
    costPerLeadInr: adLeads.length ? round2(sum('adSpendInr') / adLeads.length) : null,
    followers: sum('followers'),
    adLeads: adLeads.length,
    // All = every Meta-ad sign-up, platform known or not (same as the API).
    websiteSignups: sum('websiteSignups') + (split.signupsPlatformUnknown ?? 0),
    costPerSignupInr: null,
  };
  all.costPerSignupInr = all.websiteSignups ? round2(sum('adSpendInr') / all.websiteSignups) : null;
  return {
    platform,
    kpis: platform === 'facebook' ? facebook : platform === 'instagram' ? instagram : all,
    byPlatform: { facebook, instagram },
    sources: { instagram: true, facebookAds: true, facebookPage: true },
    signupsPlatformUnknown: split.signupsPlatformUnknown ?? null,
  };
}

/** Dashboard-specific data. KPIs, trends, campaigns, content and audience come from their shared services. */
export const dashboardService = {
  executiveBrief: () => fromSource(() => executiveBrief, '/dashboard/executive-brief'),
  /** Headline numbers for All / Facebook / Instagram. Missing sources come back as null numbers plus `sources` flags. */
  summary: (platform: PlatformFilter = 'all') => fromSource<DashboardSummary>(() => demoDashboardSummary(platform), `/dashboard/summary?platform=${platform}`),
  /** Live workspaces only (Unit 11): numbers with their status per source; never called in the demo build or a demo workspace. */
  metrics: (platform: PlatformFilter, days: DashDays) => apiClient.get<DashboardMetrics>(`/dashboard/metrics?platform=${platform}&days=${days}`),
  growth: (days: DashDays) => apiClient.get<DashboardGrowth>(`/dashboard/growth?days=${days}`),
  bestPosts: (days: DashDays, metric: BestPostMetric) => apiClient.get<DashboardBestPosts>(`/dashboard/best-posts?days=${days}&metric=${metric}`),
};
