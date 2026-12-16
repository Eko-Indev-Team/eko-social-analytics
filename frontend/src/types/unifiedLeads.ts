import type { QualificationStatus } from '@/lib/qualification';
import type { LeadStatus } from './domain';
import type { LeadPlatform, PlatformFilter } from './platform';

/**
 * GET /leads/unified (docs/UNIFIED_PLATFORM_PLAN.md, Part A): Instagram leads (comments, DMs, bio link) and Meta
 * lead-form leads from the ads, in one list. `id` is `ig:<lead id>` or `ad:<ad lead id>`; `kind` says which store
 * the lead lives in, so the right detail view opens. PII is masked without `ads:leads`, as on the old pages.
 */
export type UnifiedLeadKind = 'instagram' | 'ad';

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
  /** Follow-up status: the Instagram pipeline status, or an ad lead's workflow status (Unit 9). */
  status: LeadStatus | string | null;
  qualificationStatus: QualificationStatus | null;
  esafResponse?: 'yes' | 'no' | null;
  /** true / false, or null when the lead's education is not known (never a guessed false). */
  educationOk?: boolean | null;
  /** Where the lead came from, decided by the server (Unit 9, P1-18); the `origin=` filter uses the same value. */
  origin?: LeadOrigin;
  /** Only ad leads can be assigned to a team member. */
  assignable?: boolean;
  assigneeMemberId?: string | null;
  assigneeName?: string | null;
  workflowVersion?: number | null;
  metaCampaignId?: string | null;
  metaAdsetId?: string | null;
  campaignAttribution?: 'lead' | 'ad' | null;
}

/**
 * Where a lead came from, after its platform: a Meta ad form, the website (link in bio), an Instagram comment or a DM.
 * The server sends it as `origin` (GET /leads/unified); `leadOrigin` falls back to `kind` and `sourceLabel` only for an
 * item without one. Anything else is 'other'.
 */
export type LeadOrigin = 'ad_form' | 'website' | 'comment' | 'dm' | 'other';
export const LEAD_ORIGINS: Exclude<LeadOrigin, 'other'>[] = ['ad_form', 'website', 'comment', 'dm'];

export function leadOrigin(lead: Pick<UnifiedLead, 'kind' | 'sourceLabel' | 'origin'>): LeadOrigin {
  if (lead.origin) return lead.origin;
  if (lead.kind === 'ad') return 'ad_form';
  const s = lead.sourceLabel.toLowerCase();
  if (s.includes('comment')) return 'comment';
  if (/\bdm\b|direct message|\bmessages?\b/.test(s)) return 'dm';
  if (s.includes('website') || s.includes('bio link') || s.includes('link in bio') || s.includes('signup')) return 'website';
  if (s.includes('lead form') || s.includes('ad form')) return 'ad_form';
  return 'other';
}

export interface UnifiedLeadsQuery {
  platform?: PlatformFilter;
  q?: string;
  status?: string;
  qualification?: QualificationStatus | 'unchecked';
  /** Sent as `origin=`: the server filters before its counts and paging (Unit 9, P1-18). */
  origin?: LeadOrigin;
  page?: number;
  pageSize?: number;
}

export interface UnifiedLeadsPage {
  items: UnifiedLead[];
  total: number;
  counts: { all: number; facebook: number; instagram: number };
}

/** `ig:lead-1` → { kind: 'instagram', rawId: 'lead-1' }. Ids without a prefix are Instagram leads (old `?lead=` links). */
export function splitUnifiedId(id: string): {
  kind: UnifiedLeadKind;
  rawId: string;
} {
  if (id.startsWith('ad:')) return { kind: 'ad', rawId: id.slice(3) };
  if (id.startsWith('ig:')) return { kind: 'instagram', rawId: id.slice(3) };
  return { kind: 'instagram', rawId: id };
}
