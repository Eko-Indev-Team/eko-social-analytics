import { ApiError, apiClient } from '@/lib/api/client';
import { config } from '@/lib/config';
import { fromSource, mutateSource, NotFoundError } from '@/lib/api/source';
import {
  DEMO_FACEBOOK_PAGE_ID,
  demoFacebookComments,
  demoFacebookDaily,
  demoFacebookPage,
  demoFacebookPageViews,
  demoFacebookPosts,
  demoFacebookStatus,
} from '@/data/facebook';
import type {
  FacebookAsset,
  FacebookComment,
  FacebookCommentFilter,
  FacebookConnectUrl,
  FacebookPaged,
  FacebookPage,
  FacebookPost,
  FacebookPostFilter,
  FacebookPostInput,
  FacebookStatus,
  FacebookSummary,
  FacebookSyncQueued,
  FacebookVideoAsset,
} from '@/types/facebook';
import type { DashMetric } from '@/types/dashboard';

/**
 * Facebook Page (organic). Demo mode uses the clearly-labelled sample Page in `data/facebook.ts` (an in-memory store,
 * so posting, replying and hiding persist for the session and nothing reaches Facebook). Api mode calls `/facebook/*`;
 * until Meta grants the Page permissions the server reports "not connected" and the screens say so; never sample
 * numbers.
 */

export const FACEBOOK_POSTS_PAGE_SIZE = 20;
export const FACEBOOK_COMMENTS_PAGE_SIZE = 25;
/** Facebook Pages API rules for scheduled posts: 10 minutes to 30 days ahead. */
export const FACEBOOK_SCHEDULE_MIN_MINUTES = 10;
export const FACEBOOK_SCHEDULE_MAX_DAYS = 30;
export const FACEBOOK_MESSAGE_MAX = 63_206;
export const FACEBOOK_IMAGE_MAX_BYTES = 8 * 1024 * 1024;
/** Upload endpoint for a post picture (raw bytes; the returned id goes into `imageAssetId`). */
export const FACEBOOK_ASSET_UPLOAD_PATH = '/facebook/assets';
/** Upload endpoint for a post video (raw MP4 bytes; the returned id goes into `videoAssetId`). */
export const FACEBOOK_VIDEO_UPLOAD_PATH = '/facebook/videos';
/** NADIA's default cap (FACEBOOK_VIDEO_MAX_MB); the server's setting is final. */
export const FACEBOOK_VIDEO_MAX_BYTES = 50 * 1024 * 1024;
/** A multi-photo post takes 2 to 10 pictures. */
export const FACEBOOK_PHOTOS_MAX = 10;

const posts: FacebookPost[] = structuredClone(demoFacebookPosts);
const comments: FacebookComment[] = structuredClone(demoFacebookComments);
let demoPage: FacebookPage | null = structuredClone(demoFacebookPage);
let nextId = 100;

const page = (id: string) => `/facebook/pages/${encodeURIComponent(id)}`;

/** The server may answer a list with a bare array or a paged object; the screens always get the paged shape. */
function asPaged<T>(raw: FacebookPaged<T> | T[] | undefined, pageNo: number, pageSize: number): FacebookPaged<T> {
  if (Array.isArray(raw)) return { items: raw, total: raw.length, page: pageNo, pageSize };
  return {
    items: raw?.items ?? [],
    total: raw?.total ?? raw?.items?.length ?? 0,
    page: raw?.page ?? pageNo,
    pageSize: raw?.pageSize ?? pageSize,
  };
}

function slice<T>(rows: T[], pageNo: number, pageSize: number): FacebookPaged<T> {
  const start = (pageNo - 1) * pageSize;
  return {
    items: rows.slice(start, start + pageSize),
    total: rows.length,
    page: pageNo,
    pageSize,
  };
}

function demoPageOrThrow(id: string) {
  if (!demoPage || id !== DEMO_FACEBOOK_PAGE_ID) throw new NotFoundError('Facebook Page', id);
  return demoPage;
}

const demoMetric = (value: number | null, partial = false): DashMetric =>
  value === null
    ? { value: null, status: 'unavailable', stale: false, capturedAt: null, reason: 'not_synced', missing: [] }
    : { value, status: partial ? 'partial' : 'reported', stale: false, capturedAt: null, reason: null, missing: [] };
const NOT_ADDITIVE: DashMetric = { value: null, status: 'unavailable', stale: false, capturedAt: null, reason: 'not_additive', missing: [] };

/** Sample figures with the same rules as the server: reach is never added up, so there is no period rate. */
function demoSummary(days: number): FacebookSummary {
  const daily = demoFacebookDaily.slice(-days);
  const engagements = daily.reduce((s, d) => s + (d.engagements ?? 0), 0);
  const first = daily[0]?.followers ?? null;
  const last = daily[daily.length - 1]?.followers ?? null;
  const delta = first !== null && last !== null ? last - first : null;
  const metrics = {
    followers: demoMetric(last),
    newFollowers: demoMetric(null),
    unfollows: demoMetric(null),
    netFollowers: demoMetric(delta),
    reach: NOT_ADDITIVE,
    views: demoMetric(null),
    engagements: demoMetric(engagements, daily.length < days),
    engagementRate: NOT_ADDITIVE,
    pageViews: demoMetric(demoFacebookPageViews),
  };
  const dateFrom = daily[0]?.date ?? '';
  const dateTo = daily[daily.length - 1]?.date ?? '';
  return {
    period: { days, dateFrom, dateTo, timezone: 'Asia/Kolkata' },
    metrics,
    followers: last,
    followersDelta: delta,
    reach: null,
    impressions: null,
    engagements,
    engagementRate: null,
    pageViews: demoFacebookPageViews,
    daily,
  };
}

const sortPosts = (a: FacebookPost, b: FacebookPost) =>
  (b.scheduledPublishTime ?? b.createdTime ?? '').localeCompare(a.scheduledPublishTime ?? a.createdTime ?? '');

function findComment(id: string) {
  const found = comments.find((c) => c.id === id);
  if (!found) throw new NotFoundError('Comment', id);
  return found;
}

/** The connect URL (`authorizationUrl` or `url`, whichever the server sends). */
export const connectUrlOf = (r: FacebookConnectUrl) => r.authorizationUrl ?? r.url ?? '';

export const facebookService = {
  /** `adAccountId` null = Page only (organic features; Ads stay unavailable). */
  selectBusinessAssets: (pageId: string, adAccountId: string | null) =>
    apiClient.put('/facebook/business/assets', adAccountId ? { pageId, adAccountId } : { pageId }),
  addBusinessPage: (pageId: string) => apiClient.put(`/facebook/business/pages/${encodeURIComponent(pageId)}`, {}),
  /** P1-24: selects (or relabels) one more ad account of the business for the workspace. Owner / Admin. */
  selectAdAccount: (adAccountId: string, environment: 'production' | 'sandbox') =>
    apiClient.put(`/facebook/business/ad-accounts/${encodeURIComponent(adAccountId)}`, { environment }),
  /** P1-24: stops using an additional ad account (the default account is changed with Save assets instead). */
  removeAdAccount: (adAccountId: string) => apiClient.delete(`/facebook/business/ad-accounts/${encodeURIComponent(adAccountId)}`),
  disconnectBusiness: (suffix = '') => apiClient.delete('/facebook/business' + suffix),
  validateBusiness: () => apiClient.post('/facebook/business/validate'),
  /** ADS-OAUTH-3: re-reads the selected Page's lead forms (Admin; read-only at Meta). */
  refreshLeadForms: () => apiClient.post('/facebook/business/forms/refresh'),
  subscribeBusinessPage: () => apiClient.post('/facebook/business/subscribe'),
  unsubscribeBusinessPage: () => apiClient.delete('/facebook/business/subscribe'),
  /** Re-reads, live, the Instagram account linked to the selected Page. */
  instagramIdentities: () => apiClient.get<{ id: string; username: string | null }[]>('/facebook/business/instagram-identities'),
  selectInstagramIdentity: (instagramActorId: string | null) =>
    apiClient.put('/facebook/business/instagram-identity', { instagramActorId }),
  /** ADS-OAUTH-2: re-reads (GET only) the Pixels the selected ad account can use. */
  pixels: () => apiClient.get<{ id: string; name: string }[]>('/facebook/business/pixels'),
  selectPixel: (pixelId: string | null) => apiClient.put('/facebook/business/pixel', { pixelId }),
  status: () => fromSource<FacebookStatus>(() => ({ ...demoFacebookStatus, pages: demoPage ? [demoPage] : [] }), '/facebook/status'),

  /** Api mode only: the Facebook Login for Business URL to send the browser to. */
  connectUrl: () =>
    fromSource<FacebookConnectUrl>(() => {
      throw new ApiError('Connecting a real Facebook Page needs API mode. This is sample data.', 409, 'demo_mode');
    }, '/facebook/connect-url'),

  disconnect: (id: string, suffix = '') =>
    mutateSource<void>(
      () => {
        demoPageOrThrow(id);
        demoPage = null;
      },
      { method: 'delete', path: page(id) + suffix },
    ),

  summary: (id: string, days = 30) =>
    fromSource<FacebookSummary>(
      () => {
        demoPageOrThrow(id);
        return demoSummary(days);
      },
      `${page(id)}/summary?days=${days}`,
    ),

  /**
   * P2-7: queue a background sync of the Page (202; an active job is returned, `deduplicated`). Progress is the Page's
   * `sync.active` / `sync.last`. Demo mode has nothing to sync.
   */
  syncPage: (id: string) =>
    mutateSource<FacebookSyncQueued>(
      () => {
        throw new ApiError('The sample Page has nothing to sync.', 409, 'demo_workspace');
      },
      { method: 'post', path: `${page(id)}/sync` },
    ),

  /** P2-7: refresh one post (fields, insights, comments) now; returns the refreshed post. */
  syncPost: (postId: string) =>
    mutateSource<FacebookPost>(
      () => {
        throw new ApiError('Sample posts have nothing to refresh.', 409, 'demo_workspace');
      },
      { method: 'post', path: `/facebook/posts/${encodeURIComponent(postId)}/sync` },
    ),

  posts: async (id: string, status: FacebookPostFilter = 'all', pageNo = 1): Promise<FacebookPaged<FacebookPost>> => {
    const qs = `${status === 'all' ? '' : `status=${status}&`}page=${pageNo}`;
    const raw = await fromSource<FacebookPaged<FacebookPost> | FacebookPost[]>(
      () => {
        demoPageOrThrow(id);
        const rows = posts.filter((p) => p.status !== 'deleted' && (status === 'all' || p.status === status)).sort(sortPosts);
        return slice(rows, pageNo, FACEBOOK_POSTS_PAGE_SIZE);
      },
      `${page(id)}/posts?${qs}`,
    );
    return asPaged(raw, pageNo, FACEBOOK_POSTS_PAGE_SIZE);
  },

  createPost: (id: string, body: FacebookPostInput) =>
    mutateSource<FacebookPost>(
      () => {
        demoPageOrThrow(id);
        const scheduled = !!body.scheduledAt;
        const post: FacebookPost = {
          id: `fbpost_new_${++nextId}`,
          fbPostId: scheduled ? null : `${demoFacebookPage.pageId}_${nextId}`,
          message: body.message ?? null,
          permalink: null,
          createdTime: scheduled ? null : new Date().toISOString(),
          type: body.videoAssetId ? 'video' : body.photoAssetIds?.length ? 'photos' : body.imageAssetId ? 'photo' : body.link ? 'link' : 'status',
          mediaUrl: null,
          likes: scheduled ? null : 0,
          comments: scheduled ? null : 0,
          shares: scheduled ? null : 0,
          reach: scheduled ? null : 0,
          impressions: scheduled ? null : 0,
          engagedUsers: scheduled ? null : 0,
          status: scheduled ? 'scheduled' : 'published',
          scheduledPublishTime: body.scheduledAt ? new Date(body.scheduledAt).toISOString() : null,
        };
        posts.unshift(post);
        return post;
      },
      { method: 'post', path: `${page(id)}/posts`, body },
    ),

  /** P1-21c: the new text is stored only after Facebook confirms the edit. */
  editPost: (postId: string, message: string) =>
    mutateSource<FacebookPost>(
      () => {
        const found = posts.find((p) => p.id === postId);
        if (!found) throw new NotFoundError('Post', postId);
        found.message = message.trim();
        return found;
      },
      { method: 'patch', path: `/facebook/posts/${encodeURIComponent(postId)}`, body: { message } },
    ),

  deletePost: (postId: string, confirm?: string) =>
    mutateSource<void>(
      () => {
        const found = posts.find((p) => p.id === postId);
        if (!found) throw new NotFoundError('Post', postId);
        found.status = 'deleted';
      },
      {
        method: 'delete',
        path: `/facebook/posts/${encodeURIComponent(postId)}${confirm ? `?confirm=${encodeURIComponent(confirm)}` : ''}`,
      },
    ),

  /** Raw picture upload for a post (JPEG or PNG). Demo mode keeps the picture in this browser only. */
  uploadImage: async (file: File): Promise<FacebookAsset> => {
    if (config.dataSource === 'api') return apiClient.putBinary<FacebookAsset>(FACEBOOK_ASSET_UPLOAD_PATH, file, file.type || 'image/jpeg');
    const previewUrl = typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null;
    return { id: `fbasset_demo_${++nextId}`, previewUrl };
  },

  /** MP4 upload (api mode); sample mode keeps a local id only. */
  uploadVideo: async (file: File): Promise<FacebookVideoAsset> => {
    if (config.dataSource === 'api') return apiClient.putBinary<FacebookVideoAsset>(FACEBOOK_VIDEO_UPLOAD_PATH, file, file.type || 'video/mp4');
    return { id: `fbva_demo${++nextId}`, byteSize: file.size, contentType: file.type || 'video/mp4' };
  },

  comments: async (id: string, status: FacebookCommentFilter = 'unreplied', pageNo = 1): Promise<FacebookPaged<FacebookComment>> => {
    const raw = await fromSource<FacebookPaged<FacebookComment> | FacebookComment[]>(
      () => {
        demoPageOrThrow(id);
        const rows = comments.filter((c) => status === 'all' || (!c.repliedByPage && !c.fromPage)).sort((a, b) => (b.createdTime ?? '').localeCompare(a.createdTime ?? ''));
        return slice(rows, pageNo, FACEBOOK_COMMENTS_PAGE_SIZE);
      },
      `${page(id)}/comments?status=${status}&page=${pageNo}`,
    );
    return asPaged(raw, pageNo, FACEBOOK_COMMENTS_PAGE_SIZE);
  },

  reply: (commentId: string, message: string) =>
    mutateSource<FacebookComment>(
      () => {
        const c = findComment(commentId);
        c.repliedByPage = true;
        c.ourReplyId = `r_${++nextId}`;
        c.ourReply = message;
        return c;
      },
      {
        method: 'post',
        path: `/facebook/comments/${encodeURIComponent(commentId)}/reply`,
        body: { message },
      },
    ),

  hide: (commentId: string, hidden: boolean) =>
    mutateSource<FacebookComment>(
      () => {
        const c = findComment(commentId);
        c.isHidden = hidden;
        return c;
      },
      {
        method: 'post',
        path: `/facebook/comments/${encodeURIComponent(commentId)}/hide`,
        body: { hidden },
      },
    ),

  deleteComment: (commentId: string) =>
    mutateSource<void>(
      () => {
        const i = comments.findIndex((c) => c.id === commentId);
        if (i < 0) throw new NotFoundError('Comment', commentId);
        comments.splice(i, 1);
      },
      {
        method: 'delete',
        path: `/facebook/comments/${encodeURIComponent(commentId)}`,
      },
    ),
};

/** Query-key prefix for everything Facebook (invalidate it after a connect / disconnect). */
export const FACEBOOK_QUERY_PREFIX = 'facebook:';
