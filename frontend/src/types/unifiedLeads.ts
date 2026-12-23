import type { QualificationStatus } from '@/lib/qualification';
import type { LeadStatus } from './domain';
import type { LeadPlatform, PlatformFilter } from './platform';

/**
 * GET /leads/unified (docs/UNIFIED_PLATFORM_PLAN.md, Part A): Instagram leads (comments, DMs, bio link) and Meta
 * lead-form leads from the ads, in one list. `id` is `ig:<lead id>` or `ad:<ad lead id>`; `kind` says which store
 * the lead lives in, so the right detail view opens. PII is masked without `ads:leads`, as on the old pages.
 */
export type UnifiedLeadKind = 'instagram' | 'ad' | 'kiosk';

/** Leads page tabs: the platforms plus the Kiosk Application Form applicants (`kiosk:<signup id>`, no platform). */
export type LeadsTab = PlatformFilter | 'kiosk';
export const isLeadsTab = (v: unknown): v is LeadsTab => v === 'kiosk' || v === 'all' || v === 'facebook' || v === 'instagram';

/**
 * Which ad platform brought the lead (backend services/lead_attribution.py). Facebook / Instagram tabs = the ad platform;
 * Kiosk form tab = where they applied, so a Kiosk applicant from a Meta ad is in both.
 * certainty: exact = Meta said it ({{site_source_name}} or the lead form's platform); tagged = typed into the ad link;
 * unrecorded = a Meta ad, platform not recorded (counted under Facebook: the ads run from the Bank Sakhi Facebook Page);
 * organic = NADIA's own Instagram lead; none = not a Meta ad.
 */
export interface LeadAttribution {
  metaAd: boolean;
  countedUnder: LeadPlatform | null;
  placement: 'facebook' | 'instagram' | 'messenger' | 'audience_network' | 'threads' | null;
  certainty: 'exact' | 'tagged' | 'unrecorded' | 'organic' | 'none';
  chip: string;
  evidence: string;
  channel?: string | null;
  campaign?: string | null;
  ad?: string | null;
}

/** Reconciles the tabs: facebook = facebook*, instagram = instagram*, kiosk = kioskMeta + kioskOther. */
export interface LeadAttributionCounts {
  facebookExact: number;
  facebookTagged: number;
  facebookUnrecorded: number;
  instagramExact: number;
  instagramTagged: number;
  instagramOrganic: number;
  kioskMeta: number;
  kioskOther: number;
}

export interface UnifiedLead {
  id: string;
  kind: UnifiedLeadKind;
  platform: LeadPlatform | null;
  name: string | null;
  phoneMasked: string | null;
  location: string | null;
  pincode: string | null;
  /** e.g. "Instagram comment", "Facebook lead form". */
  sourceLabel: string;
  campaignId: string | null;
  campaignName: string | null;
  adName: string | null;
  createdAt: string | null;
  /** Pipeline status (Instagram leads); ad leads may not have one. */
  status: LeadStatus | string | null;
  qualificationStatus: QualificationStatus | null;
  /** Optional so older payloads still render. */
  attribution?: LeadAttribution;
  /** Not in the contract yet; used for the inline ESAF pitch when the server sends it. */
  esafResponse?: 'yes' | 'no' | null;
  educationOk?: boolean | null;
}

/**
 * Where a lead came from, after its platform: a Meta ad form, the website (link in bio), an Instagram comment or a DM.
 * Derived from `kind` and `sourceLabel` (the API has no origin field); anything else is 'other'.
 */
export type LeadOrigin = 'ad_form' | 'website' | 'comment' | 'dm' | 'other';
export const LEAD_ORIGINS: Exclude<LeadOrigin, 'other'>[] = ['ad_form', 'website', 'comment', 'dm'];

export function leadOrigin(lead: Pick<UnifiedLead, 'kind' | 'sourceLabel'>): LeadOrigin {
  if (lead.kind === 'ad') return 'ad_form';
  if (lead.kind === 'kiosk') return 'website';
  const s = lead.sourceLabel.toLowerCase();
  if (s.includes('comment')) return 'comment';
  if (/\bdm\b|direct message|\bmessages?\b/.test(s)) return 'dm';
  if (s.includes('website') || s.includes('bio link') || s.includes('link in bio') || s.includes('signup')) return 'website';
  if (s.includes('lead form') || s.includes('ad form')) return 'ad_form';
  return 'other';
}

export interface UnifiedLeadsQuery {
  platform?: LeadsTab;
  q?: string;
  status?: string;
  qualification?: QualificationStatus | 'unchecked';
  /** Not in the Part A contract: sent as `origin=` for the server to use when it supports it; filtered here too. */
  origin?: Exclude<LeadOrigin, 'other'>;
  page?: number;
  pageSize?: number;
}

export interface UnifiedLeadsPage {
  items: UnifiedLead[];
  total: number;
  counts: { all: number; facebook: number; instagram: number; kiosk?: number };
  attributionCounts?: LeadAttributionCounts;
  /** The server can read the Kiosk Application Form (its sign-in is set); without it no kiosk applicants arrive. */
  kioskConfigured?: boolean;
}

/** `ig:lead-1` → { kind: 'instagram', rawId: 'lead-1' }. Ids without a prefix are Instagram leads (old `?lead=` links). */
export function splitUnifiedId(id: string): {
  kind: UnifiedLeadKind;
  rawId: string;
} {
  if (id.startsWith('ad:')) return { kind: 'ad', rawId: id.slice(3) };
  if (id.startsWith('kiosk:')) return { kind: 'kiosk', rawId: id.slice(6) };
  if (id.startsWith('ig:')) return { kind: 'instagram', rawId: id.slice(3) };
  return { kind: 'instagram', rawId: id };
}
