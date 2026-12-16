/** Dashboard-only entities (Eko India Campaign Overview). */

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
}

export interface DashboardSummary {
  platform: 'all' | 'facebook' | 'instagram';
  kpis: DashboardKpiSet;
  byPlatform: { facebook: DashboardKpiSet; instagram: DashboardKpiSet };
  sources: { instagram: boolean; facebookAds: boolean; facebookPage: boolean };
  /** Plain-language notes from the server (e.g. which period each source covers). */
  notes?: string[];
}
