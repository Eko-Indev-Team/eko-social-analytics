/** ADS-DATA-1: GET /ads/data (one level with range metrics) and /ads/data/{level}/{id} (daily series). */

export type AdsDataLevel = 'campaign' | 'adset' | 'ad';
export type AdsDataFreshness = 'never' | 'complete' | 'partial' | 'failed' | 'stale';
export type AdsDataCoverage = 'full' | 'partial' | 'none';

export interface RangeMetrics {
  impressions: number;
  clicks: number;
  linkClicks: number;
  leads: number;
  spend: number;
  ctr: number | null;
  cpc: number | null;
  cpm: number | null;
  cpl: number | null;
  reach: number | null;
  /** reported: one day; not_additive: a longer range (unique people cannot be summed); unavailable: not sent. */
  reachStatus: 'reported' | 'not_additive' | 'unavailable';
  daysWithData: number;
}

export interface AdsDataAccount {
  accountId: string;
  currency?: string | null;
  state: AdsDataFreshness;
  coverage: AdsDataCoverage;
  insightsFrom?: string | null;
  insightsThrough?: string | null;
  attemptedAt?: string | null;
  completedAt?: string | null;
  counts?: Record<string, number>;
  problems?: { level: string; stage: string; error: string }[];
  metrics?: RangeMetrics | null;
}

export interface AdsDataEntity {
  level: AdsDataLevel;
  id: string;
  accountId: string;
  campaignId?: string | null;
  adsetId?: string | null;
  name?: string | null;
  status?: string | null;
  effectiveStatus?: string | null;
  objective?: string | null;
  details?: Record<string, string>;
  lastSeenAt: string;
  children: number;
  /** Missing = no stored day in the range (not the same as zero delivery). */
  metrics?: RangeMetrics | null;
}

export interface AdsDataList {
  since: string;
  until: string;
  accounts: AdsDataAccount[];
  items: AdsDataEntity[];
  total: number;
}

export interface AdsDataDay {
  day: string;
  impressions: number;
  clicks: number;
  linkClicks: number;
  leads: number;
  spend: number;
  ctr?: number | null;
  cpc?: number | null;
  cpm?: number | null;
  cpl?: number | null;
  reach?: number | null;
}

export interface AdsDataDetail {
  since: string;
  until: string;
  entity: AdsDataEntity;
  account: AdsDataAccount;
  days: AdsDataDay[];
}

export interface AdsDataQuery {
  level: AdsDataLevel;
  parentId?: string | null;
  since: string;
  until: string;
}

/** M-9: one currency's Ads totals over a range (amounts in different currencies are never added). */
export interface AdsPeriodGroup {
  currency: string | null;
  accountIds: string[];
  coverage: AdsDataCoverage;
  /** Null = no stored day in the range for any account of the group (not zero delivery). */
  metrics: RangeMetrics | null;
}

/** GET /ads/data/totals — Ads totals over one explicit date range (inclusive), from the stored daily rows. */
export interface AdsPeriodTotals {
  since: string;
  until: string;
  /** True for the default range: the last 30 complete days ending yesterday in the workspace timezone. */
  defaultRange: boolean;
  timezone: string;
  /** Days are Meta's calendar days in each ad account's own timezone. */
  dayBasis: 'ad_account_timezone';
  complete: boolean;
  groups: AdsPeriodGroup[];
  accounts: AdsDataAccount[];
}
