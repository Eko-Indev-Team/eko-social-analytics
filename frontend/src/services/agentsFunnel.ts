import { fromSource, mutateSource } from '@/lib/api/source';

/**
 * Funnel ROI agent (Team A): `GET /agents/funnel_roi/summary` and `POST /agents/funnel_roi/outcomes/upload`.
 * Demo mode returns a clearly-labelled sample (the page shows "Sample data"); api mode only shows real numbers.
 */

export interface FunnelRow {
  name: string;
  leads: number;
  applications: number;
  onboarded: number;
  spend: number | null;
  costPerApplication: number | null;
  costPerOnboarded: number | null;
}

export interface FunnelKai {
  status: 'ok' | 'not_configured' | 'error' | 'not_run';
  detail?: string;
  asOf?: string | null;
  windowDays?: number;
  total?: { applications: number; submitted: number; qualified: number };
  metaSubmitted?: number;
  joinedCampaigns?: number;
  unjoinedCampaigns?: number;
  byCampaign?: { utmCampaign: string; nadiaCampaign: string | null; joined: boolean; submitted: number; costPerSubmitted: number | null }[];
  caveats?: string[];
}

export interface FunnelSummary {
  totals: {
    spend: number | null;
    leads: number;
    outcomeRows: number;
    matchedRows: number;
    unmatchedRows: number;
    applications: number;
    onboarded: number;
    costPerApplication: number | null;
    costPerOnboarded: number | null;
  };
  byCampaign: FunnelRow[];
  byPlatform: FunnelRow[];
  byDistrict: FunnelRow[];
  goal: { amount: number; basis: 'spend' | 'csp_value'; valuePerCsp: number | null; achieved: number | null; progressPct: number | null };
  kai: FunnelKai;
  upload: { uploadedAt: string | null; rows: number };
  lastRunAt: string | null;
}

export interface OutcomesUploadResult {
  rows: number;
  matched: number;
  unmatched: number;
  rejected: number;
  rejectedRows: { line: number; reason: string }[];
  unmatchedLines: number[];
  stored: number;
  mode: 'replace' | 'append';
  uploadedAt: string;
}

const row = (name: string, leads: number, applications: number, onboarded: number, spend: number | null): FunnelRow => ({
  name,
  leads,
  applications,
  onboarded,
  spend,
  costPerApplication: spend !== null && applications ? Math.round((spend / applications) * 100) / 100 : null,
  costPerOnboarded: spend !== null && onboarded ? Math.round((spend / onboarded) * 100) / 100 : null,
});

/** Sample data (demo mode only). */
const demoSummary: FunnelSummary = {
  totals: {
    spend: 186420.5,
    leads: 412,
    outcomeRows: 64,
    matchedRows: 51,
    unmatchedRows: 13,
    applications: 48,
    onboarded: 9,
    costPerApplication: 3883.76,
    costPerOnboarded: 20713.39,
  },
  byCampaign: [row('SBI CSP – Gorakhpur – Hindi reel', 168, 22, 5, 74210), row('SBI CSP – Patna – lead form', 141, 19, 3, 68400.5), row('ESAF – Bihar', 61, 7, 1, 43810)],
  byPlatform: [row('facebook', 251, 31, 6, 121800.25), row('instagram', 119, 14, 3, 64620.25), row('instagram_organic', 42, 3, 0, null)],
  byDistrict: [row('Gorakhpur', 0, 20, 5, null), row('Patna', 0, 17, 3, null), row('Gaya', 0, 11, 1, null)],
  goal: { amount: 10_000_000, basis: 'spend', valuePerCsp: null, achieved: 186420.5, progressPct: 1.86 },
  kai: {
    status: 'not_configured',
    detail: 'KIOSK_KAI_TOKEN is not set',
  },
  upload: { uploadedAt: new Date(Date.now() - 26 * 3_600_000).toISOString(), rows: 64 },
  lastRunAt: new Date(Date.now() - 2 * 3_600_000).toISOString(),
};

function demoUpload(csv: string, mode: 'replace' | 'append'): OutcomesUploadResult {
  const lines = csv.split(/\r?\n/).slice(1).filter((l) => l.trim());
  const rejected = lines.map((l, i) => ({ l, line: i + 2 })).filter(({ l }) => !/\d{10}|ml_|ig:|ad:/.test(l));
  const rows = lines.length - rejected.length;
  const matched = Math.round(rows * 0.8);
  return {
    rows,
    matched,
    unmatched: rows - matched,
    rejected: rejected.length,
    rejectedRows: rejected.slice(0, 50).map(({ line }) => ({ line, reason: 'no valid phone or lead id' })),
    unmatchedLines: [],
    stored: rows,
    mode,
    uploadedAt: new Date().toISOString(),
  };
}

export const funnelService = {
  summary: () => fromSource<FunnelSummary>(() => demoSummary, '/agents/funnel_roi/summary'),
  upload: (csv: string, mode: 'replace' | 'append' = 'replace') =>
    mutateSource<OutcomesUploadResult>(() => demoUpload(csv, mode), { method: 'post', path: '/agents/funnel_roi/outcomes/upload', body: { csv, mode } }),
};
