import type { PlatformCostSplit } from './platform';
/** Ads module (Meta / Facebook + Instagram paid ads). Mirrors backend `app/schemas/ads.py` (camelCase). */
import type { EsafResponse, QualificationStatus, SbiReason } from '@/lib/qualification';

export type { EsafResponse, QualificationStatus, SbiReason };

export type QualificationCounts = Record<QualificationStatus, number>;

export type AdsErrorCode = 'TOKEN_EXPIRED' | 'meta_error' | 'empty_pull' | 'not_configured' | 'signups_error' | 'worker_lost' | 'internal_error';

/** ADS-OAUTH-1: this workspace's Ads connection (backend `AdsConnectionOut`). */
export interface AdsConnection {
  configured: boolean;
  via: 'workspace' | 'server' | null;
  status: 'connected' | 'needs_attention' | 'not_connected';
  accountId: string | null;
  reason: string | null;
}

/** GET /ads/status */
export interface AdsStatus {
  configured: boolean;
  /** Absent only in sample data written before ADS-OAUTH-1. */
  connection?: AdsConnection;
  signupsConfigured: boolean;
  studioPublishConfigured: boolean;
  lastSyncedAt: string | null;
  lastSyncStatus: string | null;
  lastErrorCode: AdsErrorCode | string | null;
  lastErrorMessage: string | null;
  tokenExpired: boolean;
  currentJob: { id: string; status: string; kind: string } | null;
  adCount: number;
  leadCount: number;
  canSync: boolean;
  canSeeLeads: boolean;
}

/** POST /ads/sync → 202 */
export interface AdsSyncResult {
  jobId: string;
  status: string;
  kind: string;
  deduplicated: boolean;
}

/** GET /ads/summary */
export interface AdsSummary {
  spend: number;
  impressions: number;
  /** M-16: null unless Meta reported it for the only ad (unique people are never added across ads). */
  reach: number | null;
  reachStatus?: 'reported' | 'not_additive' | 'unavailable';
  clicks: number;
  linkClicks: number;
  landingPageViews: number;
  leads: number;
  pincodeQualifiedLeads: number;
  qualifiedLeads: number;
  websiteSignups: number;
  strongSignups: number;
  adCount: number;
  activeAdCount: number;
  completedAdCount: number;
  qualificationCounts: QualificationCounts;
  costPerLead: number | null;
  costPerQualifiedLead: number | null;
  currency: string;
  /** Facebook vs Instagram split of spend, leads and cost per lead (absent on older servers). */
  byPlatform?: PlatformCostSplit;
  /** M-18: false when some ads' insights could not be read; those ads are left out of the totals (absent on older servers). */
  insightsComplete?: boolean;
  insightsMissing?: MissingInsights[];
}

export type AdChannel = 'lead_form' | 'website' | 'other';

export interface AdCreative {
  type: string;
  primaryText: string;
  headline: string;
  description: string;
  cta: string;
  imageHash: string | null;
  /** `/api/v1/ads/{id}/image` when a stored picture exists (API mode), a local path in demo mode, else null. */
  imageUrl: string | null;
  imageType: string | null;
}

/** M-18: whether the last sync could read this ad's insights from Meta ("not_recorded": synced before it was recorded). */
export type InsightsStatus = 'ok' | 'no_data' | 'failed' | 'not_recorded';

/** Lifetime numbers at the last sync. M-18: all null when the insights read failed; ratios null without a base. */
export interface AdMetrics {
  impressions: number | null;
  reach: number | null;
  clicks: number | null;
  ctr: number | null;
  cpc: number | null;
  cpm: number | null;
  spend: number | null;
  linkClicks: number | null;
  landingPageViews: number | null;
  leads: number | null;
  insightsStatus?: InsightsStatus;
}

/** An ad left out of the totals because its insights could not be read (M-18). */
export interface MissingInsights {
  adId: string;
  adName: string | null;
  status: 'failed';
}

export interface AdTargeting {
  locations: string[];
  pincodeCount: number;
  interestsBehaviors: string | null;
  ageRange: string | null;
  genders: string | null;
  placements: string[];
  advantageAudience: boolean | null;
  restoredFromDb: boolean;
  pincodeCheckOk: boolean;
}

/** GET /ads → AdRow[] */
export interface AdRow {
  id: string;
  campaignId: string;
  campaignName: string | null;
  adName: string | null;
  accountName: string | null;
  status: string | null;
  objective: string | null;
  channel: AdChannel;
  createdTime: string | null;
  firstImpressionDate: string | null;
  firstImpressionHour: string | null;
  creative: AdCreative;
  metrics: AdMetrics;
  leadCounts: { total: number; pincodeQualified: number; qualified: number };
  targeting: AdTargeting;
}

export interface AdBreakdownRow {
  age?: string | null;
  gender?: string | null;
  publisherPlatform?: string | null;
  platformPosition?: string | null;
  region?: string | null;
  impressions: number;
  reach: number;
  clicks: number;
  spend: number;
  leads: number;
}

/** GET /ads/{adId} */
export interface AdDetail extends Omit<AdRow, 'targeting'> {
  targeting: AdTargeting & { pincodes: string[]; categories: Record<string, string[]>; suggestedAgeRange?: unknown };
  breakdowns: { ageGender: AdBreakdownRow[]; platform: AdBreakdownRow[]; region: AdBreakdownRow[] };
  leadFormId: string | null;
}

/** GET /ads/leads, GET /ads/{adId}/leads. `name`/`answers` are null and `phone` masked without `ads:leads`. */
export interface AdLead {
  id: string;
  /** Where the form was filled: Meta's lead `platform` field (fb / ig), or null when Meta did not say. */
  platform?: 'facebook' | 'instagram' | null;
  adId: string | null;
  adName: string | null;
  campaignName: string | null;
  createdTime: string | null;
  name: string | null;
  phone: string | null;
  submittedPincode: string | null;
  pincodeQualified: boolean | null;
  passesScreening: boolean;
  qualified: boolean;
  qualificationStatus: QualificationStatus;
  sbiReasons: SbiReason[];
  pincodeMatch: boolean | null;
  educationLevel: string | null;
  educationOk: boolean | null;
  canInvest: boolean | null;
  esafResponse: EsafResponse;
  esafResponseSource: 'form' | 'staff' | null;
  answers: Array<{ question: string; answer: string }> | null;
  /** Follow-up status (Unit 9, P1-17): the same five steps as an Instagram lead. Never changed by a Meta sync. */
  status: LeadWorkflowStatus;
  statusChangedAt: string | null;
  /** Staff notes: personal information, so null without `ads:leads` (Viewers). */
  notes: string | null;
  assigneeMemberId: string | null;
  assigneeName: string | null;
  /** false when the assigned member is suspended or no longer active; null when nobody is assigned. */
  assigneeActive: boolean | null;
  /** Increases with every saved change; sent back as `expectedVersion` so two people cannot overwrite each other. */
  workflowVersion: number;
  /** Meta campaign / ad set ids. Null means not known: never guessed from names. */
  metaCampaignId: string | null;
  metaAdsetId: string | null;
  /** Where the campaign id came from: Meta's lead record ('lead') or the synced ad the lead came through ('ad'). */
  campaignAttribution: 'lead' | 'ad' | null;
}

export const LEAD_WORKFLOW_STATUSES = ['new', 'contacted', 'qualified', 'converted', 'lost'] as const;
export type LeadWorkflowStatus = (typeof LEAD_WORKFLOW_STATUSES)[number];

/** PATCH /ads/leads/{id}: only the fields that changed; `expectedVersion` makes a stale save fail with 409. */
export interface AdLeadPatch {
  esafResponse?: EsafResponse;
  status?: LeadWorkflowStatus;
  notes?: string | null;
  assigneeMemberId?: string | null;
  expectedVersion?: number;
}

export type AdLeadStatusFilter = 'all' | 'pincode' | 'qualified' | QualificationStatus;

export interface AdLeadQuery {
  adId?: string;
  status?: AdLeadStatusFilter;
  q?: string;
}

/** GET /ads/creative-labels */
export interface CreativeLabel {
  imageHash: string;
  imageType: string | null;
  adIds: string[];
  imageUrl: string | null;
}
