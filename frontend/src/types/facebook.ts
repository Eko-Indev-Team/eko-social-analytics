import type { CredentialHealth, PageSync } from './credentials';
import type { DashMetric, DashPeriod } from './dashboard';

/**
 * Facebook Page (organic): connect, growth, posts and comments. Mirrors the `/facebook/*` API in
 * docs/UNIFIED_PLATFORM_PLAN.md (Part B), camelCase like every other NADIA response.
 */

/** `action_required` = connected, but Meta has not granted every Page permission yet. */
export type FacebookPageStatus = 'connected' | 'action_required' | 'expired' | 'disconnected';

export interface FacebookPage {
  /** NADIA id (used in `/facebook/pages/{id}/…`). */
  id: string;
  /** The Page id on Facebook. */
  pageId: string;
  name: string;
  pictureUrl: string | null;
  category: string | null;
  followersCount: number | null;
  fanCount: number | null;
  status: FacebookPageStatus;
  grantedScopes: string[];
  /** Permissions NADIA asked for that Meta has not granted (optional in the response). */
  missingScopes?: string[];
  connectedByName?: string | null;
  connectedAt?: string | null;
  lastSyncedAt: string | null;
  lastErrorCode?: string | null;
  lastError: string | null;
  /** Public Page link, when the server sends it. */
  link?: string | null;
  /** Last scheduled check of the Page token (P1-20). */
  credentialHealth?: CredentialHealth | null;
  /** The Page's background sync job (SYNC-1). */
  sync?: PageSync | null;
}

export interface FacebookLeadForm {
  id: string;
  name: string;
  status?: string | null;
  /** Set for forms NADIA found after the Page was selected. */
  discoveredAt?: string | null;
  source?: 'sync' | 'webhook' | 'manual' | null;
  /** Meta stopped listing the form; NADIA keeps it and its leads. */
  missingSince?: string | null;
}

export type LeadFormsError = 'permission_missing' | 'page_token_unavailable' | 'token_expired' | 'meta_error' | 'pagination_incomplete';

export interface LeadFormsStatus {
  total: number;
  missing: number;
  lastRefreshedAt: string | null;
  lastAttemptedAt: string | null;
  lastError: LeadFormsError | string | null;
  partial: boolean;
  lastTrigger: string | null;
  /** Every stored lead of these forms (one per Meta lead id). */
  storedLeads: number;
  /** Of which assigned to no stored ad: not counted in any ad-lead figure. */
  unattributedLeads: number;
  /** Lead notifications waiting for their form to be confirmed. */
  pendingLeadEvents: number;
  /** ADS-LEADS-CAP: Meta's insights lead count for the ads using these forms. It lags; ad leads are not capped by it. */
  insightsLeads?: number;
  /** Stored leads whose own Meta lead object named the ad or campaign (never inferred). */
  verifiedAttributedLeads?: number;
  /** Distinct valid mobiles among the stored leads; only these can be de-duplicated. */
  uniquePeople?: number;
  /** Stored leads with no valid mobile: not de-duplicable. */
  leadsWithoutMobile?: number;
}

/** GET /facebook/status */
export type AdAccountEnvironment = 'production' | 'sandbox' | 'unlabelled';

export interface SelectedAdAccount {
  id: string;
  name: string;
  environment: AdAccountEnvironment;
  isDefault: boolean;
}

export interface FacebookBusiness {
  businessId: string;
  status: string;
  tokenType: string;
  expiresAt: string | null;
  dataAccessExpiresAt: string | null;
  scopes: string[];
  missingScopes: string[];
  pages: { id: string; name: string }[];
  adAccounts: { id: string; name: string }[];
  /** P1-24: the ad accounts selected for this workspace, the default first. `environment` is the Admin's label. */
  selectedAdAccounts?: SelectedAdAccount[];
  /** P1-24: Facebook Pages selected for this workspace. */
  selectedPages?: SelectedAdAccount[];
  forms: FacebookLeadForm[];
  /** ADS-OAUTH-3: the selected Page's lead forms and their leads, as counts. Null when no Page is selected. */
  formsStatus?: LeadFormsStatus | null;
  pageId: string | null;
  adAccountId: string | null;
  /** A Page and an ad account are selected and ads_read is granted. False for a Page-only connection. */
  adsAvailable?: boolean;
  /** Instagram account(s) linked to the selected Page that Kiosk ads may run as. */
  instagramIdentities?: { id: string; username: string | null }[];
  instagramActorId?: string | null;
  /** ADS-OAUTH-2: Pixels / Datasets of the selected ad account (as last read from Meta) and the one selected. */
  pixels?: { id: string; name: string }[];
  pixelId?: string | null;
  pixelVerifiedAt?: string | null;
  /** subscribed / resubscribe_required / unsubscribed / failed; null = never subscribed. */
  pageWebhookStatus?: string | null;
  /** Last scheduled check of the business credential (P1-20). */
  credentialHealth?: CredentialHealth | null;
}

export interface FacebookStatus {
  business?: FacebookBusiness | null;
  authTokenType?: 'user' | 'system_user';
  /** False when the server has no FACEBOOK_APP_ID / secret. */
  configured: boolean;
  pages: FacebookPage[];
  /** Optional extras; the screens fall back to the member's own permissions when they are missing. */
  canManage?: boolean;
  canPublish?: boolean;
  missingConfig?: string[];
  apiVersion?: string;
  requestedScopes?: string[];
}

/** GET /facebook/connect-url */
export interface FacebookConnectUrl {
  /** The official Facebook Login for Business URL. Some servers call it `url`. */
  authorizationUrl?: string;
  url?: string;
  expiresInSeconds?: number;
}

/** A value is null on days Meta returned nothing for it. */
export interface FacebookDailyPoint {
  date: string;
  followers: number | null;
  reach: number | null;
  engagements: number | null;
}

/** GET /facebook/pages/{id}/summary?days=30 */
/** Each Page KPI over `period`, with its status (the live dashboard's rules; docs/METRICS.md M-1/2/3/5/9/13). */
export interface FacebookSummaryMetrics {
  followers: DashMetric;
  newFollowers: DashMetric;
  unfollows: DashMetric;
  /** New − unfollows; only when every day of both is reported. */
  netFollowers: DashMetric;
  /** Always unavailable (`not_additive`): daily unique reach is never added up. */
  reach: DashMetric;
  /** Page media views: views, not impressions. */
  views: DashMetric;
  engagements: DashMetric;
  /** Always unavailable (`not_additive`): it would need a deduplicated period reach. */
  engagementRate: DashMetric;
  pageViews: DashMetric;
}

export interface FacebookSummary {
  /** Complete days ending yesterday, in the workspace timezone. */
  period: DashPeriod;
  metrics: FacebookSummaryMetrics;
  /** Legacy flat values (null unless reported or partial; reach, impressions and engagementRate are always null). */
  followers: number | null;
  followersDelta: number | null;
  reach: number | null;
  impressions: number | null;
  engagements: number | null;
  /** Percent (4.2 means 4.2%). */
  engagementRate: number | null;
  pageViews: number | null;
  daily: FacebookDailyPoint[];
  pageId?: string;
  days?: number;
  lastSyncedAt?: string | null;
}

export type FacebookPostStatus = 'published' | 'scheduled' | 'deleted';

export interface FacebookPost {
  /** NADIA id (`fbpo_…`). */
  id: string;
  pageId?: string;
  /** The post id on Facebook. */
  fbPostId: string | null;
  message: string | null;
  link?: string | null;
  permalink: string | null;
  createdTime: string | null;
  /** e.g. "status", "photo", "link", "video". */
  type: string | null;
  mediaUrl: string | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  reach: number | null;
  impressions: number | null;
  engagedUsers: number | null;
  status: FacebookPostStatus;
  scheduledPublishTime: string | null;
  lastSyncedAt?: string | null;
  /** B6: false = created outside NADIA (deleting it needs the Owner setting and typing DELETE). */
  createdInNadia?: boolean;
  /** text | photo | photos | video | link (posts made in NADIA). */
  mediaKind?: string | null;
  /** Set when the website-link comment could not be added (the post itself is fine). */
  firstCommentWarning?: string | null;
}

export interface FacebookPaged<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

export type FacebookPostFilter = 'all' | 'published' | 'scheduled';

/** POST /facebook/pages/{id}/posts */
export interface FacebookPostInput {
  /** Text, a link or a picture is required (any combination except link + picture). */
  message?: string;
  link?: string;
  imageAssetId?: string;
  /** 2–10 pictures from PUT /facebook/assets: one post with several photos. */
  photoAssetIds?: string[];
  /** MP4 from PUT /facebook/videos (with an optional JPEG thumbnail and title). */
  videoAssetId?: string;
  thumbnailAssetId?: string;
  title?: string;
  scheduledAt?: string;
  /** The website link as the post's first comment. */
  firstComment?: { enabled: boolean; text?: string | null };
}

/** Video uploaded for a post (its id goes into `videoAssetId`). */
export interface FacebookVideoAsset {
  id: string;
  byteSize: number;
  contentType: string;
}

/** Picture uploaded for a post (its id goes into `imageAssetId`). */
export interface FacebookAsset {
  id: string;
  byteSize?: number;
  width?: number | null;
  height?: number | null;
  previewUrl: string | null;
}

export interface FacebookComment {
  /** NADIA id (`fbcm_…`). */
  id: string;
  pageId?: string;
  /** NADIA id of the post. */
  postId: string | null;
  /** The comment id on Facebook. */
  fbCommentId: string | null;
  /** Text of the post the comment is on, and its link. */
  postMessage?: string | null;
  postPermalink?: string | null;
  parentId: string | null;
  authorName: string | null;
  /** Written by the Page itself. */
  fromPage?: boolean;
  message: string | null;
  createdTime: string | null;
  likeCount: number | null;
  isHidden: boolean;
  repliedByPage: boolean;
  ourReplyId?: string | null;
  /** The Page's reply text, when the server returns it. */
  ourReply?: string | null;
}

export type FacebookCommentFilter = 'unreplied' | 'all';

/** `POST /facebook/pages/{id}/sync`: `queued` means a job exists (queued or running), never that the sync finished. */
export interface FacebookSyncQueued {
  queued: boolean;
  pageId: string;
  jobId: string | null;
  status: string | null;
  deduplicated: boolean;
}
