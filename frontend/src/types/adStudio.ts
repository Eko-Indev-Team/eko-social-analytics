/**
 * Ad Studio (/ads/studio/...). Mirrors backend/app/schemas/ads_studio.py.
 * Meta request bodies (`payload`, `metaTargeting`) keep Meta's own snake_case keys.
 * The New campaign flow (/campaigns/new) builds these drafts; see docs/UNIFIED_PLATFORM_PLAN.md.
 */
import type { Platform } from './platform';

export type StudioAngle = 'general_opportunity' | 'women_first' | 'shop_owner';
export type StudioObjective = 'leads' | 'sales' | 'traffic' | 'awareness' | 'engagement';
export type CopySource = 'locked_caption' | 'ai' | 'locked_caption_fallback' | 'custom';
/** unresolved: Meta never confirmed a write (it may or may not have been applied); never resent automatically. */
export type DraftStatus = 'draft' | 'built' | 'active' | 'failed' | 'unresolved';
export type DraftMode = 'dry_run' | 'live';
export type StudioGender = 'all' | 'male' | 'female';
export type StudioPlacements = 'advantage' | 'manual';
export type StudioLanguage = 'hindi' | 'english';
/** Where people land after tapping the ad: a website, or a Meta lead form (Instant Form) inside Facebook / Instagram. */
export type StudioDestination = 'website' | 'lead_form';

/**
 * One lead-form question. Standard fields are prefilled by Meta from the person's profile; custom questions are
 * multiple choice (`options`) or short answer (no options). `key` lets the server map answers onto the
 * qualification fields (pincode, education, can invest, ESAF answer).
 */
export type LeadFormQuestionType = 'full_name' | 'phone' | 'zip' | 'custom';

export interface LeadFormQuestion {
  key: string;
  type: LeadFormQuestionType;
  label: string;
  options?: string[];
}

/** The Instant Form sent with a lead-form draft. */
export interface LeadFormSpec {
  intro: string;
  questions: LeadFormQuestion[];
  privacyPolicyUrl: string;
  thankYouText: string;
}

export interface CopyGuardrails {
  ok: boolean;
  violations: string[];
  removedPhrases: string[];
  ctaReplaced: boolean;
}

export interface AdCopy {
  headlineLine1: string;
  headlineLine2: string;
  subheading: string;
  primaryText: string;
  description: string;
  bullets: string[];
  ctaText: string;
  cta: string;
  headline: string;
  angle: string;
  source: CopySource;
  captionIndex: number | null;
  aiModel: string | null;
  note: string | null;
  guardrails: CopyGuardrails;
  /** Video / carousel ads (absent on old drafts = single image). */
  format?: AdFormat;
  cards?: CarouselCard[];
  multiShareOptimized?: boolean;
  endCard?: boolean;
}

/** Single image, single video (with thumbnail) or carousel (2–10 cards). */
export type AdFormat = 'image' | 'video' | 'carousel';

export interface CarouselCard {
  /** Stable id (4–12 lowercase letters / digits): files stay with their card when cards are reordered. */
  key: string;
  headline: string;
  description: string;
  link: string | null;
  hasVideo?: boolean;
}

/** One uploaded video / thumbnail / carousel picture of a draft. Slots: video, thumbnail, card-<key>, card-<key>-video. */
export interface StudioMedia {
  id: string;
  position: number;
  slot: string;
  kind: 'image' | 'video';
  contentType: string;
  sizeBytes: number;
  receivedBytes: number;
  status: 'uploading' | 'ready';
  durationMs: number | null;
  url: string | null;
  chunkBytes: number;
}

export interface AdFormatInput {
  position: number;
  format: AdFormat;
  cards?: { key: string; headline: string; description?: string; link?: string | null }[];
  multiShareOptimized?: boolean;
  endCard?: boolean;
}

/** "Preview on Meta": Meta's own previews of a draft before publishing (its media uploaded to the ad account first). */
export interface MetaPreviewResult {
  previews: AdPreview[];
  uploaded: string[];
  reused: string[];
  note: string;
}

export interface StudioVillage {
  code: string;
  village: string | null;
  tehsil: string | null;
  district: string;
  state: string | null;
  pincode: string | null;
  pincodeMatchLevel: 'village' | 'tehsil' | 'district' | null;
}

export interface StudioAnchor {
  district: string;
  tehsil: string | null;
  anchor: string | null;
  state: string | null;
  lat: number;
  lon: number;
  radiusKm: number;
  matchPrecision: string | null;
  source: string;
}

export interface StudioTargeting {
  districts: string[];
  removed: string[];
  anchors: StudioAnchor[];
  villages: StudioVillage[];
  pincodes: string[];
  unresolvedDistricts: string[];
  /** State targeting: the chosen states, those sent whole (Meta regions) and those narrowed to picked districts. */
  states?: string[];
  regionStates?: string[];
  narrowedStates?: Record<string, string[]>;
  ageMin: number;
  ageMax: number;
  gender: StudioGender | string;
  dailyBudget: number;
  scheduleDays: number;
  placements: StudioPlacements | string;
  metaTargeting: Record<string, unknown>;
  notes: string[];
  detailedTargeting?: DetailedTargeting[];
}

export interface MetaIds {
  campaignId: string | null;
  adSetId: string | null;
  imageHash: string | null;
  creativeId: string | null;
  adId: string | null;
}

export interface DraftSummary {
  id: string;
  /** Facebook / Instagram / Both (older drafts default to Both). */
  platform: Platform;
  /** The NADIA campaign this draft belongs to, when it was made in New campaign. */
  campaignId: string | null;
  status: DraftStatus;
  mode: DraftMode;
  createdAt: string;
  updatedAt: string;
  createdByName: string | null;
  headline: string;
  angle: string;
  objective: string;
  copySource: CopySource;
  districts: string[];
  pincodeCount: number;
  dailyBudget: number;
  hasImage: boolean;
  imageUrl: string | null;
  metaIds: MetaIds;
  error: string | null;
}

export interface DraftBrief {
  product: string;
  description: string;
  objective: StudioObjective | string;
  tone: string;
  visual_style: string;
  language: StudioLanguage | string;
  angle: StudioAngle | string;
  destination?: StudioDestination;
}

export interface DraftPayload {
  /** Absent when the ads are added to an existing ad set (`existing_ad_set`): no campaign or ad set is created. */
  campaign?: Record<string, unknown>;
  ad_set?: Record<string, unknown>;
  existing_ad_set?: { campaign_id: string; ad_set_id: string };
  /** Ads 2–4 (same ad set, same link and URL parameters). */
  ads?: { position: number; image: string; ad_creative: Record<string, unknown>; ad: Record<string, unknown> }[];
  ad_creative: Record<string, unknown>;
  ad: Record<string, unknown>;
  ad_image?: { upload: string | null };
  review: {
    unresolved_districts: string[];
    /** State targeting: whole states go to Meta as regions (keys looked up on publish); narrowed states use their districts. */
    states?: { chosen: string[]; whole_states: string[]; narrowed_to_districts: Record<string, string[]>; note?: string | null };
    placements: string;
    schedule_days: number;
    schedule_note: string;
    call_whatsapp_number: string | null;
    /** Batch 6 (P1-7, P1-8): the run window and budget as sent; `max_total_spend` null = open-ended (daily, no end). */
    start_time?: string | null;
    end_time?: string | null;
    budget_type?: StudioBudgetType;
    lifetime_budget?: number | null;
    daily_equivalent?: number | null;
    max_total_spend?: number | null;
    bid_strategy?: StudioBidStrategy;
    /** Batch 17 (P1-8): where the budget is sent: the ad set, or the campaign (campaign budget optimisation). */
    budget_level?: StudioBudgetLevel;
    /** Unit 5: the server's restriction check for the declared special ad category (authoritative). */
    special_ad_category_violations?: { rule: string; message: string }[];
  };
}

export interface Draft extends DraftSummary {
  brief: DraftBrief;
  copy: AdCopy;
  targeting: StudioTargeting;
  destination: { type: StudioDestination | string; url: string; number: string | null };
  /** Present on lead-form drafts. */
  leadForm?: LeadFormSpec | null;
  guardrails: { maxDailySpend: number | null; targetCpa: number | null };
  imageSource: 'upload' | 'pollinations' | null;
  payload: DraftPayload;
  canPublish: boolean;
  canActivate: boolean;
  publishedAt: string | null;
  activatedAt: string | null;
  /** "@username", "server" (the server's Meta token), or null for a dry run. */
  publishedWith: string | null;
  notes: string[];
  /** Unit 5: the latest journalled Meta operation; null when none was ever sent. */
  operation?: AdsOperation | null;
  /** Meta's statuses as last read (never assumed); null when unknown. */
  providerState?: ProviderState | null;
  specialAdCategory?: SpecialAdCategory;
  compatibility?: Compatibility;
  canPause?: boolean;
  canResume?: boolean;
  canDeclareCategory?: boolean;
  canResolve?: boolean;
  /** The demonstration workspace: nothing is ever sent to Meta from it. */
  workspaceDemo?: boolean;
  /** P1-13: the edits the server offers now (empty = none), why none, and what is never offered. */
  editOptions?: EditOptions | null;
  /** P1-13: a PAUSED deep copy on Meta may be requested now; `copyBlocked` says why not. */
  canCopy?: boolean;
  copyBlocked?: string | null;
  /** P1-24: the ad account this draft publishes to; null = the workspace default. */
  adAccountId?: string | null;
  /** Several ads, one budget: ads 2–4 of this draft (ad 1 is `copy`); all go into the same ad set. */
  extraAds?: ExtraAd[];
  /** How many ads this draft holds (1–4) and the most it may hold. */
  adCount?: number;
  maxAds?: number;
  /** Set when the ads are added to an existing ad set (its budget is shared and never changed). */
  existingTarget?: ExistingTarget | null;
  /** Video / carousel media of every ad, what is still missing before publish, and whether "Preview on Meta" may be pressed. */
  media?: StudioMedia[];
  mediaMissing?: string[];
  canPreviewOnMeta?: boolean;
}

export type ExternalAdsControl = 'off' | 'pause_only' | 'full';

/** One extra ad (2–4) of a multi-ad draft. */
export interface ExtraAd {
  position: 2 | 3 | 4;
  headline: string;
  headlineLine1: string;
  headlineLine2: string;
  primaryText: string;
  description: string;
  ctaText: string;
  cta: string;
  hasImage: boolean;
  imageUrl: string | null;
  creativeId?: string | null;
  adId?: string | null;
  format?: AdFormat;
  cards?: CarouselCard[];
  multiShareOptimized?: boolean;
  endCard?: boolean;
}

/** The existing ad set a draft adds ads to, as read live from Meta when the draft was made (budgets in rupees). */
export interface ExistingTarget {
  campaignId: string;
  campaignName: string | null;
  adSetId: string;
  adSetName: string | null;
  optimizationGoal: string | null;
  destinationType: string | null;
  promotedObject: Record<string, unknown>;
  specialAdCategories: string[];
  budgetLevel: 'ad_set' | 'campaign' | null;
  budgetKind: 'daily' | 'lifetime' | null;
  budgetAmount: number | null;
  sharedDailyBudget: number | null;
  activeAds: number;
  newAds: number;
  adsAfter: number;
  recommendedMax: number;
  overRecommended: boolean;
  campaignOwner: 'nadia' | 'external';
  externalAdsControl: ExternalAdsControl;
  createAllowed: boolean;
  readAt: string | null;
}

export interface ExistingAdSetItem {
  id: string;
  name: string;
  status: string | null;
  effectiveStatus: string | null;
  optimizationGoal: string | null;
  dailyBudget: number | null;
  lifetimeBudget: number | null;
  activeAds: number;
}

export interface ExistingCampaign {
  id: string;
  name: string;
  status: string | null;
  effectiveStatus: string | null;
  objective: string | null;
  accountId: string;
  currency: string | null;
  dailyBudget: number | null;
  lifetimeBudget: number | null;
  owner: 'nadia' | 'external';
  createAllowed: boolean;
  adSets: ExistingAdSetItem[];
}

/** Synced campaigns and ad sets new ads can be added to (from the last sync; no Meta call). */
export interface ExistingTargets {
  campaigns: ExistingCampaign[];
  externalAdsControl: ExternalAdsControl;
  maxAds: number;
  recommendedMax: number;
}

/** One ad set read live from Meta (read-only). */
export interface ExistingAdSet {
  campaignId: string;
  campaignName: string | null;
  campaignObjective: string | null;
  campaignStatus: string | null;
  adSetId: string;
  adSetName: string | null;
  adSetStatus: string | null;
  optimizationGoal: string | null;
  billingEvent: string | null;
  bidStrategy: string | null;
  destinationType: string | null;
  promotedObject: Record<string, unknown>;
  specialAdCategories: string[];
  budgetLevel: 'ad_set' | 'campaign' | null;
  budgetKind: 'daily' | 'lifetime' | null;
  budgetAmount: number | null;
  sharedDailyBudget: number | null;
  activeAds: number;
  recommendedMax: number;
  platform: Platform;
  supported: boolean;
  reason: string | null;
  campaignOwner: 'nadia' | 'external';
  externalAdsControl: ExternalAdsControl;
  createAllowed: boolean;
  readAt: string;
}

/** The words of one ad (create or replace ads 2–4, or the ads added to an existing ad set). */
export interface AdCopyInput {
  headlineLine1: string;
  headlineLine2?: string;
  primaryText: string;
  description?: string;
  ctaText: string;
  source?: CopySource;
}

export interface ExistingDraftInput {
  campaignId: string;
  adSetId: string;
  ads: AdCopyInput[];
  url?: string | null;
  product?: string | null;
}

/** Operation states (journal). `unknown` / `reconciliation_required`: Meta did not confirm; never resent. */
export type AdsOperationState = 'pending' | 'in_progress' | 'confirmed' | 'rejected' | 'unknown' | 'reconciliation_required' | 'manually_resolved';

export interface AdsOperationEvidence {
  at: string;
  source: string;
  result: string;
  detail?: unknown;
}

export interface AdsOperation {
  id: string;
  draftId: string | null;
  operation: 'publish' | 'activate' | 'pause' | 'resume' | 'budget' | 'rename' | string;
  state: AdsOperationState;
  initiatedBy: string;
  initiatedByName: string | null;
  errorClass: string | null;
  errorMessage: string | null;
  providerIds: Record<string, string>;
  evidence: AdsOperationEvidence[];
  reconcileAttempts: number;
  lastReconciledAt: string | null;
  nextReconcileAt: string | null;
  attemptStartedAt: string | null;
  resolution: { kind: 'human'; outcome: string; statement: string; by: string; at: string } | null;
  /** provider = Meta confirmed (answer or read-back); human = recorded by a person. */
  evidenceKind: 'provider' | 'human' | null;
  allowedOutcomes: string[];
}

export interface ProviderObjectState {
  id: string;
  status: string | null;
  effective_status: string | null;
  read_at?: string;
  read_error?: boolean;
}

export interface ProviderState {
  objects: Partial<Record<'campaign' | 'ad_set' | 'ad', ProviderObjectState>>;
  source: 'read_back' | 'reconciliation' | 'person' | string;
  read_at: string;
}

export interface SpecialAdCategory {
  status: 'declared' | 'undeclared';
  categories?: string[];
  declared_by?: string;
  declared_at?: string;
  statement?: string;
  note?: string;
}

export interface Compatibility {
  objective: string;
  destination: string;
  status: 'supported' | 'unsupported' | 'not_implemented';
  reason: string | null;
}

export type EligibilityCheckStatus = 'ok' | 'blocked' | 'unknown' | 'not_applicable';

export interface Eligibility {
  action: string;
  eligible: boolean;
  checks: { key: string; status: EligibilityCheckStatus; message: string; required: boolean }[];
  account: { accountStatusLabel: string | null; currency: string | null; disableReason: string | null; readAt: string } | null;
  evaluatedAt: string;
  blocking: string[];
}

/** GET /ads/studio/account-balance: the Meta ad account's amount due (rupees) with NADIA's GST estimate.
 *  `available: false` ⇒ every amount is null with a reason (never 0); non-INR ⇒ no GST figures; `sample` ⇒ demo figures. */
export interface AdAccountBalance {
  available: boolean;
  reason: 'not_connected' | 'no_ad_account' | 'meta_unavailable' | 'balance_missing' | null;
  message: string | null;
  sample: boolean;
  source: 'meta' | 'sample' | null;
  outstandingBalance: number | null;
  gstPercent: number | null;
  gstAmount: number | null;
  outstandingWithGst: number | null;
  amountSpent: number | null;
  currency: string | null;
  isPrepay: boolean | null;
  adAccountId: string | null;
  asOf: string;
  note: string;
}

export interface SpendingPolicy {
  maxDailyBudget: number | null;
  currency: string;
  configured: boolean;
  note: string | null;
  updatedAt: string | null;
  updatedBy: string | null;
  message: string | null;
}

export interface InsightAdvice {
  action: 'pause' | 'increase_budget' | 'flag_fatigue' | 'hold' | string;
  reason: string;
  tone: 'good' | 'warn' | string;
  text: string;
}

/** Wave 0 B3: whether NADIA may change campaigns created outside NADIA (Ads Manager). Only the Owner changes it. */
export interface ExternalControl {
  externalAdsControl: 'off' | 'pause_only' | 'full';
  canChange: boolean;
}

export interface DraftInsights {
  draftId: string;
  mode: DraftMode;
  available: boolean;
  source: 'live' | 'none';
  metrics: {
    reach: number;
    impressions: number;
    frequency: number;
    clicks: number;
    ctr: number;
    cpc: number;
    cpm: number;
    spend: number;
    leads: number;
    cpa: number | null;
  } | null;
  advice: InsightAdvice[];
  guardrails: { maxDailySpend: number | null; targetCpa: number | null };
  fetchedAt: string | null;
  note: string;
  /** M-19: 'unavailable' = Meta sent no row (never shown as zeros, no advice). */
  metricsStatus?: 'ok' | 'unavailable' | 'none';
  metricsWindow?: 'maximum' | null;
  capturedAt?: string | null;
  /** M-27: today's spend in the ad account's timezone against the max daily spend. */
  dailyCheck?: {
    status: 'within' | 'over' | 'unavailable' | 'not_set';
    window: 'today';
    timezone: string | null;
    date: string | null;
    spend: number | null;
    reason: string | null;
  } | null;
}

export interface StudioOptionItem {
  id: string;
  label: string;
  description: string | null;
}

export interface StudioDistrict {
  name: string;
  state: string | null;
  anchorCount: number;
  villageCount: number;
  sources: string[];
  excluded: boolean;
  excludedReason: string | null;
}

export interface LockedCaption {
  index: number;
  text: string;
  hook: string;
  body: string;
  ctaText: string;
  cta: string;
}

export interface StudioOptions {
  /** Unit 5: supported objective / destination combinations (the server decides; P0-9). */
  compatibility?: Compatibility[];
  specialAdCategories?: string[];
  specialAdCategoryNote?: string;
  /** Restrictions Meta enforces for restricted special ad categories (served by the backend, which stays authoritative). */
  specialAdCategoryRules?: SpecialCategoryRules;
  spendingPolicy?: SpendingPolicy;
  workspaceDemo?: boolean;
  /** P1-24: the workspace's selected ad accounts (default first); a draft may name one. */
  adAccounts?: { id: string; name: string; environment: 'production' | 'sandbox' | 'unlabelled'; isDefault: boolean }[];
  angles: StudioOptionItem[];
  ctas: { text: string; metaType: string }[];
  bannedPhrases: string[];
  lockedCaptions: LockedCaption[];
  objectives: StudioOptionItem[];
  genders: string[];
  placements: string[];
  languages: string[];
  districts: StudioDistrict[];
  referenceDataLoaded: boolean;
  defaults: {
    brief: Partial<DraftBrief>;
    targeting: { ageMin: number; ageMax: number; gender: StudioGender; dailyBudget: number; scheduleDays: number; placements: StudioPlacements };
    destinationUrl: string;
    targetCpa: number;
  };
  capabilities: {
    aiCopy: boolean;
    aiProvider: string | null;
    imageGeneration: boolean;
    imageProvider: string;
    imageUpload: boolean;
    maxImageBytes: number;
    acceptedImageTypes: string[];
    maxVideoBytes?: number;
    acceptedVideoTypes?: string[];
    videoChunkBytes?: number;
    livePublish: boolean;
    livePublishMissing: string[];
    /** The Facebook Page ads are sent from (META_ADS_PAGE_ID), when the server reports it. */
    facebookPage?: { id: string; name: string | null } | null;
    /** ADS-OAUTH-4: the Instagram account the workspace's ads run as (linked to the selected Page). */
    instagramIdentity?: { id: string; username: string | null } | null;
    /** ADS-OAUTH-4: the ad account this workspace publishes to (`act_…`); null when publishing is not authorized. */
    adAccountId?: string | null;
    /** META_ADS_LEAD_FORM_PRIVACY_URL is set: a lead form may leave its own privacy link empty. */
    leadFormPrivacyUrlConfigured?: boolean;
    /** Lead forms can be published (needs the Page). */
    leadFormPublish?: boolean;
    /** Instagram accounts connected with Meta login that have ads_management: ads can be published with their token (Instagram placements only). */
    instagramPublishAccounts: { id: string; username: string }[];
    canEdit: boolean;
    canPublish: boolean;
  };
  notes: string[];
}

/** Request bodies (camelCase). */
export interface BriefInput {
  product?: string;
  description?: string;
  objective?: StudioObjective;
  tone?: string;
  visualStyle?: string;
  language?: StudioLanguage;
  angle?: StudioAngle;
  destination?: StudioDestination;
}

export interface CopyRequest {
  mode: 'locked' | 'generate';
  captionIndex?: number;
  brief: BriefInput;
}

export type StudioBudgetType = 'daily' | 'lifetime';
export type StudioBudgetLevel = 'ad_set' | 'campaign';
export type StudioBidStrategy = 'LOWEST_COST_WITHOUT_CAP' | 'LOWEST_COST_WITH_BID_CAP' | 'COST_CAP';
export const FACEBOOK_POSITIONS = ['feed', 'story', 'facebook_reels', 'marketplace', 'video_feeds', 'search', 'right_hand_column', 'instream_video'] as const;
export const INSTAGRAM_POSITIONS = ['stream', 'story', 'reels', 'explore', 'explore_home', 'profile_feed'] as const;

/** Batch 6 delivery settings (validated again by the server). Times are ISO 8601 with an offset. */
export interface DeliveryInput {
  facebookPositions?: string[] | null;
  instagramPositions?: string[] | null;
  startTime?: string | null;
  endTime?: string | null;
  budgetType?: StudioBudgetType;
  lifetimeBudget?: number | null;
  budgetLevel?: StudioBudgetLevel;
  bidStrategy?: StudioBidStrategy;
  bidAmount?: number | null;
  /** P1-10: interests/behaviours from Meta's search (flexible_spec ids). */
  detailedTargeting?: DetailedTargeting[];
}

export interface DetailedTargeting {
  kind: 'interests' | 'behaviors';
  id: string;
  name: string;
}

export interface InterestSearch {
  q: string;
  kind: DetailedTargeting['kind'];
  results: (DetailedTargeting & { path: string[]; audienceLower: number | null; audienceUpper: number | null })[];
  available: boolean;
  reason: string | null;
  note: string;
}

/** P1-10: Meta's delivery estimate, or unavailable (never a guessed number). */
export interface AudienceEstimate {
  lower: number | null;
  upper: number | null;
  ready: boolean | null;
  available: boolean;
  reason: string | null;
  note: string;
}

export interface TargetingInput extends DeliveryInput {
  /** Whole Indian states / UTs (official names); sent to Meta as geo_locations.regions. */
  states?: string[];
  districts: string[];
  villageCodes: string[];
  ageMin: number;
  ageMax: number;
  gender: StudioGender;
  dailyBudget: number;
  scheduleDays: number;
  placements: StudioPlacements;
}

export interface DraftCreateInput {
  brief: BriefInput;
  copy: Omit<AdCopy, 'headline' | 'cta' | 'angle' | 'note' | 'guardrails'> & { headline?: string | null };
  targeting: TargetingInput;
  destination: { url: string; number: string | null };
  targetCpa: number | null;
  /** Facebook / Instagram / Both (publish honours it). */
  platform?: Platform;
  /** The campaign made in the same New campaign flow. */
  campaignId?: string | null;
  /** Required when `brief.destination` is `lead_form`. */
  leadForm?: LeadFormSpec | null;
  /** P1-24: one of the workspace's selected ad accounts; omitted = the default account. */
  adAccountId?: string | null;
}

export interface SpecialCategoryRules {
  restricted: string[];
  notSupported: string[];
  ageMin: number;
  ageMax: number;
  gender: 'all';
  postalCodes: boolean;
  minRadiusKm: number;
  docs: string;
  verifiedLive: boolean;
}

/** P1-13 (AC-P1-13c): server-computed; the client never offers an edit that is not listed here. */
export interface EditOptions {
  adSet: Array<'targeting' | 'bid_amount' | 'end_time'>;
  ad: Array<'name'>;
  reason: string | null;
  notOffered: Record<string, string>;
}

export type LiveEdit =
  | { object: 'ad_set'; field: 'targeting'; value: { ageMin: number; ageMax: number; gender: string } }
  | { object: 'ad_set'; field: 'bid_amount'; value: number }
  | { object: 'ad_set'; field: 'end_time'; value: string }
  | { object: 'ad'; field: 'name'; value: string };

/** P1-12: Meta's preview of a published ad (`src` = Meta's iframe URL), or NADIA's mock-up ("Not a Meta preview"). */
export interface AdPreview {
  platform: 'facebook' | 'instagram';
  format: 'feed' | 'story' | 'reels';
  adFormat: string;
  source: 'meta' | 'mockup' | 'unavailable';
  label: string;
  src: string | null;
  sandbox: string;
  origins: string[];
  reason: string | null;
  note: string;
}
