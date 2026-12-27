/** Unit 10 (P1-2): synced content and comments of a live workspace (backend app/schemas/synced.py, docs/METRICS.md). */
import type { LiveCommentAi } from './instagram';

/** `reported`: Meta returned it. `unavailable`: Meta did not return it or no sync fetched it yet (never 0).
 *  `not_applicable`: the platform has no such metric for this item. */
export type SyncedMetricStatus = 'reported' | 'unavailable' | 'not_applicable';
export type SyncedPlatform = 'instagram' | 'facebook';
export type ContentFormat = 'reel' | 'image' | 'video' | 'carousel' | 'story' | 'post' | 'other';

export interface SyncedMetric {
  value: number | null;
  status: SyncedMetricStatus;
  capturedAt: string | null;
}

export type SyncedMetricKey = 'likes' | 'comments' | 'shares' | 'saves' | 'reach' | 'views' | 'impressions' | 'totalInteractions';
export type SyncedContentMetrics = Record<SyncedMetricKey, SyncedMetric>;

export interface SyncSource {
  platform: SyncedPlatform;
  id: string;
  name: string;
  status: string;
  lastSyncedAt: string | null;
}

export interface SyncedContentItem {
  id: string;
  platform: SyncedPlatform;
  accountId: string;
  accountName: string;
  format: ContentFormat;
  mediaType: string | null;
  caption: string | null;
  permalink: string | null;
  thumbnailUrl: string | null;
  postedAt: string | null;
  metrics: SyncedContentMetrics;
  source: 'synced';
  syncedAt: string | null;
}

export interface SyncedCounts {
  all: number;
  instagram: number;
  facebook: number;
}

interface SyncedPage<T> {
  items: T[];
  total: number;
  counts: SyncedCounts;
  page: number;
  pageSize: number;
  sources: SyncSource[];
  lastSyncedAt: string | null;
}

export type SyncedContentPage = SyncedPage<SyncedContentItem>;

export interface MetricObservation {
  metric: string;
  value: number | null;
  status: 'reported' | 'unavailable';
  capturedAt: string;
}

export interface SyncedContentDetail {
  item: SyncedContentItem;
  history: MetricObservation[];
  historyAvailable: boolean;
  storedComments: number;
  sources: SyncSource[];
}

export interface SyncedComment {
  id: string;
  platform: SyncedPlatform;
  accountId: string;
  accountName: string;
  text: string | null;
  author: string | null;
  fromAccount: boolean;
  isReply: boolean;
  likeCount: number | null;
  hidden: boolean | null;
  commentedAt: string | null;
  post: { id: string; caption: string | null; permalink: string | null; postedAt: string | null } | null;
  source: 'synced';
  syncedAt: string | null;
  /** Newest AI label (Instagram only; Facebook comments are not labelled). */
  ai?: LiveCommentAi | null;
}

export type SyncedCommentsPage = SyncedPage<SyncedComment>;

export type ContentSort = 'postedAt' | 'likes' | 'comments' | 'shares' | 'reach';

export interface SyncedContentQuery {
  platform?: 'all' | SyncedPlatform;
  q?: string;
  format?: Exclude<ContentFormat, 'other'>;
  sort?: ContentSort;
  direction?: 'asc' | 'desc';
  page?: number;
  pageSize?: number;
}

export interface SyncedCommentsQuery {
  platform?: 'all' | SyncedPlatform;
  postId?: string;
  hidden?: boolean;
  thread?: 'all' | 'top' | 'replies';
  q?: string;
  page?: number;
  pageSize?: number;
}
