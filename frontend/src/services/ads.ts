import { demoAdDetails, demoAdLeads, demoAds, demoAdsStatus } from '@/data/ads';
import { teamMembers } from '@/data/workspace';
import { ApiError } from '@/lib/api/client';
import { fromSource, mutateSource, NotFoundError } from '@/lib/api/source';
import { config } from '@/lib/config';
import { qualifyLead, QUALIFICATION_STATUSES } from '@/lib/qualification';
import type { PlatformCostSplit } from '@/types/platform';
import type { AdLead, AdLeadPatch, AdLeadQuery, AdsStatus, AdsSummary, AdsSyncResult, CreativeLabel, QualificationCounts } from '@/types/ads';

/** In-memory demo stores (demo mode only). */
const leadStore: AdLead[] = structuredClone(demoAdLeads);
const adStore = structuredClone(demoAds);
const labelStore = new Map<string, string | null>(adStore.filter((a) => a.creative.imageHash).map((a) => [a.creative.imageHash as string, a.creative.imageType]));
let statusStore: AdsStatus = structuredClone(demoAdsStatus);

function query(params: Record<string, string | undefined>): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) qs.set(k, v);
  const s = qs.toString();
  return s ? `?${s}` : '';
}

function matchesStatus(lead: AdLead, status: AdLeadQuery['status']): boolean {
  if (!status || status === 'all') return true;
  if (status === 'qualified') return lead.qualified;
  if (status === 'pincode') return lead.pincodeQualified === true;
  return lead.qualificationStatus === status;
}

function demoLeads({ adId, status, q }: AdLeadQuery): AdLead[] {
  const needle = q?.trim().toLowerCase() ?? '';
  return leadStore.filter(
    (l) =>
      (!adId || l.adId === adId) &&
      matchesStatus(l, status) &&
      (!needle ||
        [l.name, l.phone, l.adName, l.campaignName, l.submittedPincode].some((v) => v?.toLowerCase().includes(needle))),
  );
}

/** Demo mode: the same rules as the API (version check, active non-Viewer assignee; ESAF does not bump the version). */
function demoUpdateLead(id: string, patch: AdLeadPatch): AdLead {
  const lead = leadStore.find((l) => l.id === id);
  if (!lead) throw new NotFoundError('Ad lead', id);
  if (patch.expectedVersion !== undefined && patch.expectedVersion !== lead.workflowVersion)
    throw new ApiError('This lead was changed by someone else. Reload it to see the latest version.', 409, 'conflict', {
      error: { details: { currentVersion: lead.workflowVersion } },
    });
  let changed = false; // follow-up fields only: an ESAF answer does not change the version (same as the API)
  if (patch.esafResponse !== undefined && patch.esafResponse !== lead.esafResponse) {
    lead.esafResponse = patch.esafResponse;
    lead.esafResponseSource = patch.esafResponse ? 'staff' : null;
    const { status, reasons } = qualifyLead(lead.pincodeMatch, lead.educationOk, lead.canInvest, lead.esafResponse);
    lead.qualificationStatus = status;
    lead.sbiReasons = reasons;
    lead.qualified = status === 'sbi_strong' || status === 'esaf_strong';
    const row = adStore.find((a) => a.id === lead.adId);
    if (row) row.leadCounts.qualified = leadStore.filter((l) => l.adId === row.id && l.qualified).length;
  }
  if (patch.status !== undefined && patch.status !== lead.status) {
    lead.status = patch.status;
    lead.statusChangedAt = new Date().toISOString();
    changed = true;
  }
  if (patch.notes !== undefined) {
    const notes = patch.notes?.trim() || null;
    if (notes !== lead.notes) {
      lead.notes = notes;
      changed = true;
    }
  }
  if (patch.assigneeMemberId !== undefined && patch.assigneeMemberId !== lead.assigneeMemberId) {
    const member = patch.assigneeMemberId ? teamMembers.find((m) => m.id === patch.assigneeMemberId) : null;
    if (patch.assigneeMemberId && (!member || member.status !== 'active' || member.access === 'Viewer'))
      throw new ApiError('Leads can only be assigned to an active Owner, Admin or Editor of this workspace.', 422, 'unprocessable');
    lead.assigneeMemberId = member?.id ?? null;
    lead.assigneeName = member?.name ?? null;
    lead.assigneeActive = member ? true : null;
    changed = true;
  }
  if (changed) lead.workflowVersion += 1;
  return structuredClone(lead);
}

/** Demo mode only: the in-memory ad leads (the unified Leads page reads them). */
export const demoAdLeadStore = (): AdLead[] => leadStore;

/** Demo mode only: the Ads dashboard summary (the dashboard platform summary reads it). */
export const demoAdsSummary = (): AdsSummary => demoSummary();

export function countByStatus(leads: AdLead[]): QualificationCounts {
  const counts = Object.fromEntries(QUALIFICATION_STATUSES.map((s) => [s, 0])) as QualificationCounts;
  for (const l of leads) counts[l.qualificationStatus] += 1;
  return counts;
}

const DEMO_SIGNUPS = 64;
const DEMO_SIGNUPS_UNKNOWN = 6;

/**
 * Demo Facebook vs Instagram split: spend, impressions, reach and clicks follow each platform's share of the lead-form
 * leads (most on Facebook), and the two parts add up exactly to the totals.
 */
function demoPlatformSplit(spend: number): PlatformCostSplit {
  const sum = (pick: (a: (typeof adStore)[number]) => number) => adStore.reduce((acc, a) => acc + pick(a), 0);
  const ig = leadStore.filter((l) => l.platform === 'instagram').length;
  const fb = leadStore.length - ig;
  const fbShare = leadStore.length ? fb / leadStore.length : 0.5;
  const part = (total: number) => {
    const f = Math.round(total * fbShare);
    return [f, Math.round(total) - f] as const;
  };
  const [fSpend, iSpend] = part(spend);
  const [fImp, iImp] = part(sum((a) => a.metrics.impressions ?? 0));
  const [fReach, iReach] = part(sum((a) => a.metrics.reach ?? 0));
  const [fClicks, iClicks] = part(sum((a) => a.metrics.clicks ?? 0));
  // Website sign-ups: the demo's DEMO_SIGNUPS, DEMO_SIGNUPS_UNKNOWN of them from older links without a platform.
  const [fSignups, iSignups] = part(DEMO_SIGNUPS - DEMO_SIGNUPS_UNKNOWN);
  const one = (s: number, imp: number, reach: number, clicks: number, leads: number, signups: number) => ({
    spend: s,
    impressions: imp,
    reach,
    clicks,
    ctr: imp ? Math.round((clicks / imp) * 10000) / 100 : null,
    leads,
    cpl: leads ? Math.round((s / leads) * 100) / 100 : null,
    websiteSignups: signups,
    costPerSignup: signups ? Math.round((s / signups) * 100) / 100 : null,
  });
  return {
    facebook: one(fSpend, fImp, fReach, fClicks, fb, fSignups),
    instagram: one(iSpend, iImp, iReach, iClicks, ig, iSignups),
    signupsPlatformUnknown: DEMO_SIGNUPS_UNKNOWN,
  };
}

function demoSummary(): AdsSummary {
  const sum = (pick: (a: (typeof adStore)[number]) => number) => adStore.reduce((acc, a) => acc + pick(a), 0);
  const spend = sum((a) => a.metrics.spend ?? 0);
  const leads = leadStore.length;
  const qualified = leadStore.filter((l) => l.qualified).length;
  return {
    spend,
    impressions: sum((a) => a.metrics.impressions ?? 0),
    reach: adStore.length === 1 ? adStore[0].metrics.reach ?? null : null,
    reachStatus: adStore.length === 1 ? 'reported' : adStore.length ? 'not_additive' : 'unavailable',
    clicks: sum((a) => a.metrics.clicks ?? 0),
    linkClicks: sum((a) => a.metrics.linkClicks ?? 0),
    landingPageViews: sum((a) => a.metrics.landingPageViews ?? 0),
    leads,
    pincodeQualifiedLeads: leadStore.filter((l) => l.pincodeQualified === true).length,
    qualifiedLeads: qualified,
    websiteSignups: DEMO_SIGNUPS,
    strongSignups: 19,
    adCount: adStore.length,
    activeAdCount: adStore.filter((a) => a.status === 'ACTIVE').length,
    completedAdCount: adStore.filter((a) => a.status === 'COMPLETED').length,
    qualificationCounts: countByStatus(leadStore),
    costPerLead: leads ? spend / leads : null,
    byPlatform: demoPlatformSplit(spend),
    costPerQualifiedLead: qualified ? spend / qualified : null,
    currency: 'INR',
  };
}

/** Turns an API-relative picture path (`/api/v1/ads/{id}/image`) into a URL the browser can load. */
export function resolveAdImageUrl(imageUrl: string | null | undefined): string | null {
  if (!imageUrl) return null;
  if (/^https?:\/\//.test(imageUrl) || imageUrl.startsWith('data:')) return imageUrl;
  if (config.dataSource !== 'api') return imageUrl;
  try {
    return new URL(imageUrl, config.apiBaseUrl).toString();
  } catch {
    return imageUrl;
  }
}

export interface AdsExportParams {
  adId?: string;
  filter?: string;
  from?: string;
  to?: string;
}

/** Path of an Excel download (relative to the API base URL). */
export function adsExportPath({ adId, filter, from, to }: AdsExportParams = {}): string {
  return adId ? `/ads/${adId}/export.xlsx` : `/ads/export.xlsx${query({ from, to, filter })}`;
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function demoCsv(leads: AdLead[]): string {
  const header = ['Lead ID', 'Created', 'Ad', 'Campaign', 'Name', 'Phone', 'Pincode', 'Qualification', 'Why not SBI', 'Education', 'Can invest', 'ESAF response'];
  const cell = (v: unknown) => {
    const s = v === null || v === undefined ? '' : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const yn = (v: boolean | null) => (v === null ? '' : v ? 'Yes' : 'No');
  const lines = leads.map((l) =>
    [l.id, l.createdTime, l.adName, l.campaignName, l.name, l.phone, l.submittedPincode, l.qualificationStatus, l.sbiReasons.join('; '), l.educationLevel, yn(l.canInvest), l.esafResponse]
      .map(cell)
      .join(','),
  );
  return [header.join(','), ...lines].join('\n');
}

export const adsService = {
  status: () => fromSource(() => statusStore, '/ads/status'),
  summary: () => fromSource(demoSummary, '/ads/summary'),
  list: () => fromSource(() => adStore, '/ads'),
  detail: (adId: string) =>
    fromSource(() => {
      const found = demoAdDetails[adId];
      if (!found) throw new NotFoundError('Ad', adId);
      const row = adStore.find((a) => a.id === adId);
      return row ? { ...found, creative: row.creative, leadCounts: row.leadCounts } : found;
    }, `/ads/${adId}`),
  leads: (params: AdLeadQuery = {}) =>
    fromSource(() => demoLeads(params), `/ads/leads${query({ adId: params.adId, status: params.status && params.status !== 'all' ? params.status : undefined, q: params.q?.trim() })}`),
  adLeads: (adId: string) => fromSource(() => demoLeads({ adId }), `/ads/${adId}/leads`),

  /**
   * Saves an ad lead's ESAF answer and / or its follow-up status, notes and assignee (PATCH /ads/leads/{id}; write
   * permission). Send only what changed, with `expectedVersion`: a stale save fails with 409 instead of overwriting.
   * The ESAF answer recomputes the qualification status (by the API, or locally in demo mode).
   */
  updateLead: (id: string, patch: AdLeadPatch) =>
    mutateSource(() => demoUpdateLead(id, patch), { method: 'patch', path: `/ads/leads/${id}`, body: patch }),

  sync: (kind: 'meta' | 'signups' = 'meta') =>
    mutateSource<AdsSyncResult>(
      () => {
        statusStore = { ...statusStore, lastSyncedAt: new Date().toISOString(), lastSyncStatus: 'succeeded' };
        return { jobId: `adsr_demo${Date.now().toString(16)}`, status: 'succeeded', kind, deduplicated: false };
      },
      { method: 'post', path: '/ads/sync', body: { kind } },
    ),

  creativeLabels: () =>
    fromSource<CreativeLabel[]>(
      () =>
        [...labelStore.entries()].map(([imageHash, imageType]) => ({
          imageHash,
          imageType,
          adIds: adStore.filter((a) => a.creative.imageHash === imageHash).map((a) => a.id),
          imageUrl: null,
        })),
      '/ads/creative-labels',
    ),

  setCreativeLabel: (imageHash: string, imageType: string | null) =>
    mutateSource<CreativeLabel>(
      () => {
        const value = imageType?.trim() || null;
        labelStore.set(imageHash, value);
        const adIds: string[] = [];
        for (const a of adStore)
          if (a.creative.imageHash === imageHash) {
            a.creative.imageType = value;
            adIds.push(a.id);
          }
        return { imageHash, imageType: value, adIds, imageUrl: null };
      },
      { method: 'put', path: `/ads/creative-labels/${encodeURIComponent(imageHash)}`, body: { imageType: imageType?.trim() || null } },
    ),

  /**
   * Downloads leads as a spreadsheet. API mode: the backend's Excel file (needs `ads:leads`).
   * Demo mode: a CSV of the sample leads made in the browser.
   */
  async downloadLeads(params: AdsExportParams = {}): Promise<{ filename: string }> {
    if (config.dataSource !== 'api') {
      const leads = demoLeads({ adId: params.adId, status: (params.filter || 'all') as AdLeadQuery['status'] });
      const filename = params.adId ? `ad-${params.adId}-leads-demo.csv` : 'ad-leads-demo.csv';
      saveBlob(new Blob([demoCsv(leads)], { type: 'text/csv' }), filename);
      return { filename };
    }
    let res: Response;
    try {
      res = await fetch(`${config.apiBaseUrl}${adsExportPath(params)}`, { credentials: 'include' });
    } catch {
      throw new ApiError(`Cannot reach the NADIA API at ${config.apiBaseUrl}. Is the backend running?`, 0, 'network_error');
    }
    if (!res.ok) {
      let message = `Download failed (${res.status})`;
      let code: string | undefined;
      try {
        const body = (await res.json()) as { error?: { code?: string; message?: string } };
        message = body.error?.message ?? message;
        code = body.error?.code;
      } catch {
        /* not JSON */
      }
      throw new ApiError(message, res.status, code);
    }
    const disposition = res.headers.get('Content-Disposition') ?? '';
    const filename = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? (params.adId ? `ad-${params.adId}-leads.xlsx` : 'ad-leads.xlsx');
    saveBlob(await res.blob(), filename);
    return { filename };
  },
};
