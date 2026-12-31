import { msg, type Translate } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import type { Campaign, CampaignMetrics, CampaignObjective, CampaignStatus } from '@/types/domain';
import { usesInstagram, type Platform } from '@/types/platform';

export const OBJECTIVES: CampaignObjective[] = ['Lead Generation', 'Awareness', 'Engagement'];

/** Display labels for objectives (stored values stay in English). */
export const OBJECTIVE_LABEL: Record<CampaignObjective, string> = {
  'Lead Generation': msg('Get leads'),
  Awareness: msg('Awareness'),
  Engagement: msg('Engagement'),
};

export const STATUS_ORDER: CampaignStatus[] = ['active', 'scheduled', 'paused', 'completed', 'draft'];

/** Status chip dot colours (export: Campaign status filter chips). */
export const STATUS_DOT: Record<CampaignStatus, string> = {
  active: 'bg-status-active',
  scheduled: 'bg-tertiary',
  paused: 'bg-status-paused',
  completed: 'bg-status-completed',
  draft: 'bg-status-draft',
};

/** Selectable target regions for the wizard / edit form. */
export const REGION_OPTIONS = [
  'Uttar Pradesh',
  'Bihar',
  'Haryana',
  'Delhi',
  'Rajasthan',
  'Madhya Pradesh',
  'Maharashtra',
  'West Bengal',
  'Jharkhand',
  'Odisha',
  'Gujarat',
  'Punjab',
];

/** The saved value is the short range (the server keeps at most 20 characters); the label explains it. */
export const AGE_GROUP_OPTIONS = [
  { value: '25–34', label: msg('25–34 (Highest operator conversion)') },
  { value: '18–44', label: msg('18–44 (Broad distribution)') },
  { value: '18–24', label: msg('18–24 (Students / first job)') },
  { value: '35–44', label: msg('35–44 (Established retailers)') },
];

/** The label for a saved age group; a value from before the short ranges is shown as it is. */
export function ageGroupLabel(value: string): string {
  return AGE_GROUP_OPTIONS.find((o) => o.value === value)?.label ?? value;
}

/** Report detail export (rep-2024-884) covers the SBI CSP campaigns. */
export const SBI_CSP_REPORT_ID = 'rep-2024-884';
export const SBI_CSP_CAMPAIGN_IDS = ['sbi-csp-october', 'sbi-csp-mitra-recruitment'];

/** Percent change of current vs baseline, or undefined when either is missing / zero. */
export function pctDelta(current: number | undefined, baseline: number | undefined): number | undefined {
  if (current === undefined || baseline === undefined || baseline === 0) return undefined;
  return ((current - baseline) / baseline) * 100;
}

export function campaignDurationLabel(c: Pick<Campaign, 'startDate' | 'endDate'>, t: Translate): string {
  if (!c.startDate && !c.endDate) return '—';
  if (c.startDate && c.endDate) return `${formatDate(c.startDate, { year: false })} – ${formatDate(c.endDate)}`;
  return c.startDate ? t('From {date}', { date: formatDate(c.startDate) }) : t('Until {date}', { date: formatDate(c.endDate) });
}

export function creativesLabel(c: Campaign, t: Translate): string {
  return c.creativesNote ?? t('Posts: {count}', { count: c.creativesCount });
}

export const codeNumber = (c: Campaign) => Number(c.code.replace(/\D/g, '')) || 0;

export const metric = (c: Campaign, key: keyof CampaignMetrics) => c.metrics?.[key] ?? null;

/** Split comma/space separated hashtags and normalise to "#Tag". */
export function parseHashtags(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(/[\s,]+/)
        .map((t) => t.trim().replace(/^#+/, ''))
        .filter(Boolean)
        .map((t) => `#${t}`),
    ),
  );
}

/** Client-side CSV of the given campaigns (demo data only). */
export function downloadCampaignsCsv(rows: Campaign[], filename = 'nadia-campaigns-demo.csv') {
  const header = ['Code', 'Name', 'Platform', 'Objective', 'Status', 'Start', 'End', 'Views', 'Reach', 'Engagement %', 'Leads', 'Conversion %', 'Budget INR', 'Regions', 'Hashtags'];
  const esc = (v: string | number | null | undefined) => {
    const s = v === null || v === undefined ? '' : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = rows.map((c) =>
    [
      c.code,
      c.name,
      c.platform,
      c.objective,
      c.status,
      c.startDate,
      c.endDate,
      c.metrics?.views,
      c.metrics?.reach,
      c.metrics?.engagementRate,
      c.metrics?.leads,
      c.metrics?.conversionRate,
      c.budgetInr,
      c.targetRegions.join('; '),
      c.hashtags.join(' '),
    ]
      .map(esc)
      .join(','),
  );
  const csv = ['# Eko NADIA demo data - not retrieved from Instagram', header.join(','), ...lines].join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/* ------------------------------- Form validation ------------------------------ */

export interface CampaignFormValues {
  platform: Platform;
  name: string;
  objective: CampaignObjective;
  startDate: string;
  endDate: string;
  accountId: string;
  targetRegions: string[];
  hashtags: string;
  budget: string;
  leadGoal: string;
  primaryAgeGroup: string;
}

/** Error values are English source text (msg-marked); translate with t() when shown. */
export type CampaignFormErrors = Partial<Record<keyof CampaignFormValues, string>>;

export function emptyCampaignForm(accountId = '', platform: Platform = 'both'): CampaignFormValues {
  return { platform, name: '', objective: 'Lead Generation', startDate: '', endDate: '', accountId, targetRegions: [], hashtags: '', budget: '', leadGoal: '', primaryAgeGroup: AGE_GROUP_OPTIONS[0].value };
}

export function formFromCampaign(c: Campaign): CampaignFormValues {
  return {
    platform: c.platform,
    name: c.name,
    objective: c.objective,
    startDate: c.startDate ?? '',
    endDate: c.endDate ?? '',
    accountId: c.accountId ?? '',
    targetRegions: [...c.targetRegions],
    hashtags: c.hashtags.join(' '),
    budget: c.budgetInr !== undefined ? String(c.budgetInr) : '',
    leadGoal: c.leadGoal !== undefined ? String(c.leadGoal) : '',
    primaryAgeGroup: c.primaryAgeGroup ?? '',
  };
}

const isNonNegativeNumber = (v: string) => v.trim() === '' || (/^\d+(\.\d+)?$/.test(v.trim()) && Number(v) >= 0);

/**
 * Validates the basics; `requireDates` is set when scheduling (drafts may leave dates empty).
 * `requireAccount` only applies to Instagram and Both campaigns: a Facebook-only campaign has no Instagram account.
 */
export function validateCampaignForm(v: CampaignFormValues, opts: { requireDates?: boolean; requireAccount?: boolean } = {}): CampaignFormErrors {
  const e: CampaignFormErrors = {};
  if (!v.name.trim()) e.name = msg('Add a campaign name.');
  else if (v.name.trim().length > 80) e.name = msg('Keep the name under 80 characters.');
  if (opts.requireDates) {
    if (!v.startDate) e.startDate = msg('Add a start date to schedule.');
    if (!v.endDate) e.endDate = msg('Add an end date to schedule.');
  }
  if (v.startDate && v.endDate && v.endDate < v.startDate) e.endDate = msg('End date must be after the start date.');
  if (opts.requireAccount && usesInstagram(v.platform) && !v.accountId) e.accountId = msg('Pick a connected Instagram account.');
  if (!isNonNegativeNumber(v.budget)) e.budget = msg('Enter an amount in ₹ (numbers only).');
  if (!isNonNegativeNumber(v.leadGoal)) e.leadGoal = msg('Enter a whole number.');
  return e;
}

export const optionalNumber = (v: string) => (v.trim() === '' ? undefined : Number(v));
