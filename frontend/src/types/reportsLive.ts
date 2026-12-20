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

/** P2-3 saved live reports (`/reports/saved-live`): each generation is a run with figures the server computed and stored. */
export type ReportRunStatus = 'queued' | 'generating' | 'ready' | 'no_data' | 'failed';
export type LiveSchedule = 'none' | 'weekly' | 'monthly';

export interface ReportRun {
  id: string;
  trigger: 'manual' | 'schedule';
  periodKey: string | null;
  periodFrom: string;
  periodTo: string;
  status: ReportRunStatus;
  attempts: number;
  error: string | null;
  requestedBy: string | null;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  notifiedAt: string | null;
}

export interface ReportRunDetail extends ReportRun {
  /** Only for ready / no_data runs. */
  figures: LiveReport | null;
}

export interface SavedLiveReport {
  id: string;
  code: string;
  title: string;
  periodDays: number;
  schedule: LiveSchedule;
  recipients: string[];
  /** The latest run's state; `scheduled` = no run yet. */
  status: ReportRunStatus | 'scheduled';
  createdBy: string;
  createdAt: string;
  latestRun: ReportRun | null;
  runs: ReportRun[];
}

export interface SavedLiveReportInput {
  title: string;
  periodDays: 7 | 28 | 30 | 90;
  schedule: LiveSchedule;
  recipients: string[];
}
