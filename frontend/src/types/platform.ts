/**
 * Shared platform vocabulary (docs/UNIFIED_PLATFORM_PLAN.md "Shared vocabulary").
 * Campaigns and studio drafts run on Facebook, Instagram or both; a single lead or comment comes from one of the two
 * (or `null` when Meta did not say).
 */
export type Platform = 'facebook' | 'instagram' | 'both';
export type LeadPlatform = 'facebook' | 'instagram';
/** Filter / switch value used by lists and the dashboard (`?platform=`). */
export type PlatformFilter = 'all' | LeadPlatform;

export const PLATFORMS: Platform[] = ['facebook', 'instagram', 'both'];
export const PLATFORM_FILTERS: PlatformFilter[] = ['all', 'facebook', 'instagram'];

export const isPlatform = (v: unknown): v is Platform => v === 'facebook' || v === 'instagram' || v === 'both';
export const isPlatformFilter = (v: unknown): v is PlatformFilter => v === 'all' || v === 'facebook' || v === 'instagram';

/** Same rule as the API: a "both" campaign matches the Facebook and the Instagram filter. */
export function matchesPlatform(platform: Platform | LeadPlatform | null | undefined, filter: PlatformFilter): boolean {
  if (filter === 'all') return true;
  return platform === filter || platform === 'both';
}

/** True when the campaign / draft needs an Instagram account (Instagram or Both). */
export const usesInstagram = (p: Platform) => p === 'instagram' || p === 'both';
export const usesFacebook = (p: Platform) => p === 'facebook' || p === 'both';

/**
 * Ad cost on one platform (Meta insights broken down by `publisher_platform`; leads from the lead's platform).
 * Same shape as the API (`S = { spend, impressions, reach, clicks, ctr, leads, cpl }`): `cpl` = that platform's spend ÷
 * its ad leads, null when there are no leads; `ctr` is null without impressions. Values are null when unknown.
 */
export interface PlatformCost {
  spend: number | null;
  impressions?: number | null;
  reach?: number | null;
  clicks?: number | null;
  ctr?: number | null;
  leads: number | null;
  cpl: number | null;
  /** Kiosk website sign-ups from Meta ads on this platform (by the link's utm_term / placement); absent on older servers. */
  websiteSignups?: number | null;
  /** Spend ÷ website sign-ups; null when there are none. */
  costPerSignup?: number | null;
}

/** Facebook vs Instagram split of ad cost (Ads summary, each ad, each campaign). */
export interface PlatformCostSplit {
  facebook: PlatformCost;
  instagram: PlatformCost;
  /** Meta-ad website sign-ups whose platform is not known (older links): in no platform. */
  signupsPlatformUnknown?: number | null;
}
