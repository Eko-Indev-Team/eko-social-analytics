/** Dashboard-only entities (Eko India Campaign Overview). */
import type { PlatformFilter } from '@/types/platform';

export type ExecutiveBriefTone = 'working' | 'declining' | 'opportunity' | 'action';

/** A run of brief text; `strong` segments render bold (the export highlights the key figure). */
export interface BriefSegment {
  text: string;
  strong?: boolean;
}

export interface ExecutiveBriefItem {
  id: string;
  tone: ExecutiveBriefTone;
  /** Uppercase eyebrow, e.g. "What is working". */
  label: string;
  segments: BriefSegment[];
  /** Optional deep link to the supporting AI insight. */
  insightId?: string;
}

export interface ExecutiveBrief {
  generatedAt: string;
  /** Model confidence label shown with the AI-inferred badge. */
  confidence: 'high' | 'medium' | 'low';
  items: ExecutiveBriefItem[];
}

/* ---------------------------- Platform summary ----------------------------- */

/**
 * GET /dashboard/summary?platform=all|facebook|instagram (docs/UNIFIED_PLATFORM_PLAN.md, Part A).
 * A number is null when its source is not connected (never a 0-filled guess); `sources` says which are.
 */
export interface DashboardKpiSet {
  reach: number | null;
  impressions: number | null;
  /** Percent. */
  engagementRate: number | null;
  leads: number | null;
  /** Strongly qualified (SBI or ESAF). */
  qualifiedLeads: number | null;
  adSpendInr: number | null;
  costPerLeadInr: number | null;
  followers: number | null;
  /** Lead-form leads stored in NADIA for the synced ads (the Leads page's Ad form count); null when no ads are synced. */
  adLeads: number | null;
  /** Kiosk website sign-ups from Meta ads on this platform (All = every one); null when no ads are synced. Absent on older servers. */
  websiteSignups?: number | null;
  costPerSignupInr?: number | null;
}

export interface DashboardSummary {
  platform: 'all' | 'facebook' | 'instagram';
  kpis: DashboardKpiSet;
  byPlatform: { facebook: DashboardKpiSet; instagram: DashboardKpiSet };
  sources: { instagram: boolean; facebookAds: boolean; facebookPage: boolean };
  /** Meta-ad website sign-ups whose platform is not known (in All only); null when no ads are synced. */
  signupsPlatformUnknown?: number | null;
  /** Plain-language notes from the server (e.g. which period each source covers). */
  notes?: string[];
}

// ------------------------------------------------------------------------------------------------ live dashboard (Unit 11)
/** GET /dashboard/metrics, /growth, /best-posts (live workspaces; docs/METRICS.md §2a). */
export type DashMetricStatus = 'reported' | 'partial' | 'unavailable' | 'not_applicable';
export type DashReason =
  | 'not_connected' | 'not_synced' | 'period_not_supported' | 'not_additive' | 'insights_failed' | 'no_reach' | 'currency_unknown'
  | 'no_clicks' | 'no_impressions' | 'no_leads' | 'no_lead_ads' | 'not_collected' | 'breakdown_missing';
export type DashDays = 7 | 28 | 30 | 90;
export const DASH_DAYS: DashDays[] = [7, 28, 30, 90];

export interface DashMissingSource {
  platform: 'instagram' | 'facebook' | 'meta_ads';
  accountId: string;
  name: string | null;
  reason: DashReason;
}

export interface DashMetric {
  value: number | null;
  status: DashMetricStatus;
  stale: boolean;
  capturedAt: string | null;
  reason: DashReason | null;
  missing: DashMissingSource[];
}

export interface DashPeriod {
  days: number;
  dateFrom: string;
  dateTo: string;
  timezone: string;
}

export interface DashSource {
  platform: 'instagram' | 'facebook' | 'meta_ads';
  accountId: string;
  name: string | null;
  status: string;
  lastSyncedAt: string | null;
  stale: boolean;
}

export interface OrganicSourceKpis {
  platform: 'instagram' | 'facebook';
  accountId: string;
  name: string | null;
  followers: DashMetric;
  newFollowers: DashMetric;
  reach: DashMetric;
  views: DashMetric;
  interactions: DashMetric;
  engagementRate: DashMetric;
}

export interface AdsCurrencyKpis {
  currency: string | null;
  ads: number;
  spend: DashMetric;
  impressions: DashMetric;
  clicks: DashMetric;
  ctrAllClicks: DashMetric;
  cpcAllClicks: DashMetric;
  leadAdSpend: DashMetric;
  adLeads: DashMetric;
  costPerAdLead: DashMetric;
}

export interface DashLeads {
  total: DashMetric;
  totalIsUpperBound: boolean;
  instagramConversations: DashMetric;
  adLeadSubmissions: DashMetric;
  adLeadPeople: DashMetric;
  duplicateSubmissions: DashMetric;
  adLeadsFacebook: DashMetric;
  adLeadsInstagram: DashMetric;
  adLeadsPlatformUnknown: DashMetric;
  stronglyQualified: DashMetric;
}

export interface DashboardMetrics {
  platform: PlatformFilter;
  period: DashPeriod;
  sources: DashSource[];
  organic: OrganicSourceKpis[];
  ads: AdsCurrencyKpis[];
  adsPeriod: 'lifetime';
  leads: DashLeads;
}

export interface GrowthSeries {
  platform: 'instagram' | 'facebook';
  accountId: string;
  name: string | null;
  metric: 'reach' | 'followers' | 'views';
  points: Array<{ date: string; value: number | null }>;
}

export interface DashboardGrowth {
  period: DashPeriod;
  series: GrowthSeries[];
}

export type BestPostMetric = 'reach' | 'likes' | 'comments' | 'shares' | 'saves' | 'views';

export interface BestPost {
  id: string;
  platform: 'instagram' | 'facebook';
  accountName: string | null;
  caption: string | null;
  thumbnailUrl: string | null;
  permalink: string | null;
  postedAt: string | null;
  metricValue: number;
  capturedAt: string | null;
}

export interface DashboardBestPosts {
  period: DashPeriod;
  metric: BestPostMetric;
  platforms: Array<{ platform: 'instagram' | 'facebook'; items: BestPost[]; excluded: number; notApplicable: boolean }>;
}
