import { ApiError } from '@/lib/api/client';
import { fromSource, mutateSource } from '@/lib/api/source';
import { demoFacebookPage, demoFacebookPosts } from '@/data/facebook';
import type {
  CalendarItem,
  CalendarItemAction,
  CalendarItemUpdate,
  CalendarResponse,
  FirstCommentInput,
  RepeatRule,
  Series,
  SeriesCancelResult,
} from '@/types/postCalendar';
import type { FacebookPostInput } from '@/types/facebook';
import type { PublicationCreateInput } from '@/types/instagramPublishing';

/** NADIA's limits for a repeating post (the server checks the same). */
export const REPEAT_MIN = 2;
export const REPEAT_MAX = 90;
/** The default first comment; `{link}` becomes the tracked Kiosk link (utm_source = facebook | instagram, organic). */
export const DEFAULT_FIRST_COMMENT = 'Want to run your own Eko Kiosk and serve people in your area? Apply here: {link}';
export const FIRST_COMMENT_MAX = 1000;
/** Widest range the calendar asks for at once (the server allows 100 days). */
export const CALENDAR_MAX_DAYS = 100;

const DAY = 86_400_000;

/** Sample mode: a small, clearly-labelled sample calendar built around today (nothing reaches Meta). */
function seedDemo(): CalendarItem[] {
  const now = Date.now();
  const at = (days: number, hour: number) => {
    const d = new Date(now + days * DAY);
    d.setHours(hour, 0, 0, 0);
    return d.toISOString();
  };
  const base = {
    thumbnailUrl: null,
    targetName: demoFacebookPage.name,
    targetPicture: null,
    targetId: demoFacebookPage.id,
    permalink: null,
    createdByName: 'Mansi',
    byAgent: false,
    seriesId: null,
    occurrence: null,
    lockedReason: null,
    waitingForWindow: false,
    firstComment: null,
    errorMessage: null,
    metrics: null,
    organicSignups: null,
  } satisfies Partial<CalendarItem>;
  const published: CalendarItem[] = demoFacebookPosts
    .filter((p) => p.status === 'published' && p.createdTime)
    .slice(0, 4)
    .map((p, i) => ({
      ...base,
      ref: p.id,
      platform: 'facebook',
      status: 'published',
      at: p.createdTime,
      text: p.message,
      mediaKind: p.type,
      createdInNadia: i % 2 === 0,
      editable: i % 2 === 0,
      reschedulable: false,
      cancellable: false,
      lockedReason: i % 2 === 0 ? 'Published posts can be re-worded, not moved.' : 'Made outside NADIA: open it on Facebook to change it.',
      metrics: { likes: p.likes, comments: p.comments, shares: p.shares, reach: p.reach },
      firstComment: i % 2 === 0 ? { status: 'posted', message: 'Apply here: https://kiosk.eko.in/?utm_source=facebook…', errorMessage: null, postedAt: p.createdTime } : null,
      organicSignups: i % 2 === 0 ? 3 - i : null,
    }));
  const series: CalendarItem[] = Array.from({ length: 10 }, (_, i) => ({
    ...base,
    ref: `psi_demo_${i + 1}`,
    platform: 'instagram',
    status: 'scheduled',
    at: at(i + 1, 10),
    text: 'Daily tip: your village needs a banking point. Become an Eko Kiosk operator. #EkoKiosk',
    mediaKind: 'image',
    targetName: 'eko_india',
    createdInNadia: true,
    seriesId: 'pss_demo',
    occurrence: i + 1,
    editable: true,
    reschedulable: true,
    cancellable: true,
    firstComment: { status: 'pending', message: DEFAULT_FIRST_COMMENT, errorMessage: null, postedAt: null },
  }));
  const scheduled: CalendarItem[] = [
    { ...base, ref: 'fbpo_demo_s1', platform: 'facebook', status: 'scheduled', at: at(2, 18), text: 'ESAF Banking Agent: register today and start serving your area.', mediaKind: 'photos', createdInNadia: true, editable: true, reschedulable: true, cancellable: true },
    { ...base, ref: 'fbpo_demo_s2', platform: 'facebook', status: 'scheduled', at: at(4, 12), text: 'A day at an Eko Kiosk (video)', mediaKind: 'video', createdInNadia: true, byAgent: true, editable: false, reschedulable: false, cancellable: true, lockedReason: 'Meta does not let NADIA move a scheduled video. Cancel it and schedule it again.' },
    { ...base, ref: 'fbpo_demo_f1', platform: 'facebook', status: 'failed', at: at(-1, 9), text: 'New year offer post', mediaKind: 'photo', createdInNadia: true, editable: false, reschedulable: false, cancellable: false, errorMessage: 'Facebook did not accept the picture.' },
  ];
  return [...published, ...scheduled, ...series];
}

let demo: CalendarItem[] | null = null;
const store = () => (demo ??= seedDemo());
const find = (ref: string) => {
  const found = store().find((i) => i.ref === ref);
  if (!found) throw new ApiError('That post is no longer on the calendar.', 404, 'not_found');
  return found;
};
const notInDemo = (): never => {
  throw new ApiError('Repeating posts need a real Facebook Page or Instagram account (API mode).', 409, 'publishing_unavailable');
};

const query = (from: Date, to: Date, platform: string | null) =>
  `/publishing/calendar?from=${encodeURIComponent(from.toISOString())}&to=${encodeURIComponent(to.toISOString())}${platform ? `&platform=${platform}` : ''}`;

export type SeriesCreateInput =
  | { platform: 'facebook'; pageId: string; facebook: FacebookPostInput & { scheduledAt: string }; repeat: RepeatRule; firstComment?: FirstCommentInput }
  | { platform: 'instagram'; instagram: PublicationCreateInput & { scheduledAt: string }; repeat: RepeatRule; firstComment?: FirstCommentInput };

export const postCalendarService = {
  calendar: (from: Date, to: Date, platform: 'facebook' | 'instagram' | null = null) =>
    fromSource<CalendarResponse>(() => {
      const items = store()
        .filter((i) => (!platform || i.platform === platform) && i.at && new Date(i.at) >= from && new Date(i.at) < to)
        .sort((a, b) => (a.at ?? '').localeCompare(b.at ?? ''));
      return { items, truncated: false, canPublishFacebook: true, canPublishInstagram: true };
    }, query(from, to, platform)),

  createSeries: (body: SeriesCreateInput) => mutateSource<Series>(notInDemo, { method: 'post', path: '/publishing/series', body }),

  cancelSeries: (seriesId: string) =>
    mutateSource<SeriesCancelResult>(
      () => {
        const future = store().filter((i) => i.seriesId === seriesId && i.status === 'scheduled');
        demo = store().filter((i) => !future.includes(i));
        return { id: seriesId, status: 'cancelled', cancelled: future.length, kept: 0 };
      },
      { method: 'post', path: `/publishing/series/${encodeURIComponent(seriesId)}/cancel` },
    ),

  updateItem: (ref: string, body: CalendarItemUpdate) =>
    mutateSource<CalendarItemAction>(
      () => {
        const item = find(ref);
        if (body.scheduledAt) {
          if (!item.reschedulable) throw new ApiError(item.lockedReason ?? 'This post cannot be moved.', 409, 'conflict');
          item.at = new Date(body.scheduledAt).toISOString();
        }
        if (body.message !== undefined) item.text = body.message;
        return { ref, status: item.status, scheduledAt: item.at, message: item.text };
      },
      { method: 'patch', path: `/publishing/calendar/items/${encodeURIComponent(ref)}`, body },
    ),

  cancelItem: (ref: string) =>
    mutateSource<CalendarItemAction>(
      () => {
        const item = find(ref);
        if (!item.cancellable) throw new ApiError('This post cannot be cancelled.', 409, 'conflict');
        demo = store().filter((i) => i !== item);
        return { ref, status: 'cancelled' };
      },
      { method: 'post', path: `/publishing/calendar/items/${encodeURIComponent(ref)}/cancel` },
    ),

  /** Test hook: start the sample calendar again. */
  resetDemo: () => {
    demo = null;
  },
};
