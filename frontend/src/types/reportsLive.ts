import type { AdsPeriodGroup } from '@/types/adsData';
import type { DashLeads, DashPeriod, DashSource, OrganicSourceKpis } from '@/types/dashboard';

/** `GET /reports/live` (Batch 14): a performance report computed by the server from synced data at request time. */
export interface LiveReport {
  kind: 'performance_summary';
  /** ready: at least one source has synced data; no_data: nothing synced yet (no figures are shown). */
  status: 'ready' | 'no_data';
  period: DashPeriod;
  generatedAt: string;
  sources: DashSource[];
  organic: OrganicSourceKpis[];
  ads: { dayBasis: 'ad_account_timezone'; complete: boolean; groups: AdsPeriodGroup[] };
  leads: DashLeads;
  note: string;
}
