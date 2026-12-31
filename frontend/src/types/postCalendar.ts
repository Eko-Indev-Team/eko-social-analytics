/** Content calendar (GET /publishing/calendar) and repeating posts (/publishing/series). Counts only, never PII. */

export type CalendarPlatform = 'facebook' | 'instagram';
export type CalendarStatus = 'scheduled' | 'published' | 'failed';

export interface CalendarFirstComment {
  /** pending | posted | skipped | failed */
  status: string;
  message: string;
  errorMessage: string | null;
  postedAt: string | null;
}

export interface CalendarMetrics {
  likes: number | null;
  comments: number | null;
  shares: number | null;
  reach: number | null;
}

export interface CalendarItem {
  /** fbpo_ (Facebook post) | igp_ (NADIA Instagram post) | igm_ (Instagram post made elsewhere) | psi_ (repeat date waiting for Meta's window). */
  ref: string;
  platform: CalendarPlatform;
  status: CalendarStatus;
  at: string | null;
  text: string | null;
  thumbnailUrl: string | null;
  /** text | photo | photos | video | link | image | carousel | reel | story */
  mediaKind: string | null;
  targetName: string | null;
  targetPicture: string | null;
  targetId: string | null;
  permalink: string | null;
  createdInNadia: boolean;
  createdByName: string | null;
  /** Made by the content_scheduler agent. */
  byAgent: boolean;
  seriesId: string | null;
  occurrence: number | null;
  editable: boolean;
  reschedulable: boolean;
  cancellable: boolean;
  /** Why the post cannot be moved or edited (Meta's rule or the member's role). */
  lockedReason: string | null;
  /** A repeat date beyond Meta's scheduling window: NADIA hands it to Meta later. */
  waitingForWindow: boolean;
  firstComment: CalendarFirstComment | null;
  errorMessage: string | null;
  metrics: CalendarMetrics | null;
  /** Kiosk sign-ups from this post's first-comment link (utm_content = this post, organic placement). */
  organicSignups: number | null;
}

export interface CalendarResponse {
  items: CalendarItem[];
  truncated: boolean;
  canPublishFacebook: boolean;
  canPublishInstagram: boolean;
}

export type RepeatFrequency = 'daily' | 'weekdays' | 'weekly';

export interface RepeatRule {
  frequency: RepeatFrequency;
  /** 0 = Monday … 6 = Sunday (weekly only). */
  weekdays?: number[];
  /** Last date (YYYY-MM-DD), or */
  until?: string | null;
  /** … the number of posts (2–90). */
  count?: number | null;
}

export interface FirstCommentInput {
  enabled: boolean;
  /** `{link}` is replaced by the tracked Kiosk link (added at the end when missing). Empty = NADIA's default text. */
  text?: string | null;
}

export interface SeriesItem {
  id: string;
  occurrence: number;
  scheduledAt: string;
  status: string;
  postRef: string | null;
  errorCode: string | null;
  errorMessage: string | null;
}

export interface Series {
  id: string;
  platform: CalendarPlatform;
  targetId: string;
  kind: string;
  status: string;
  rule: RepeatRule;
  firstComment: FirstCommentInput;
  createdAt: string | null;
  items: SeriesItem[];
  firstCommentWarning?: string | null;
}

export interface SeriesCancelResult {
  id: string;
  status: string;
  cancelled: number;
  kept: number;
}

export interface CalendarItemUpdate {
  message?: string;
  scheduledAt?: string;
}

export interface CalendarItemAction {
  ref: string;
  status: string;
  scheduledAt?: string | null;
  message?: string | null;
}
