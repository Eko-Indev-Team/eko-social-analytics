import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Field, SegmentedControl, Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback, Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { FacebookIcon, InstagramIcon } from '@/components/ui/Platform';
import { useToast } from '@/components/ui/Toast';
import { apiAssetUrl } from '@/features/ads-reports/reportFormat';
import { FirstCommentControl, firstCommentBody, RepeatControl } from '@/features/calendar/RepeatFields';
import { emptyRepeat, repeatProblems, toRule, type RepeatDraft } from '@/features/calendar/repeat';
import { ComplianceNotice, useComplianceCheck } from '@/features/compliance/ComplianceFindings';
import { FB_BLUE, refreshOnPageStateError } from '@/features/facebook/facebookMeta';
import { countHashtags, localToIsoWithOffset } from '@/features/instagram/PublishComposer';
import { invalidateQueries } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import {
  FACEBOOK_IMAGE_MAX_BYTES,
  FACEBOOK_MESSAGE_MAX,
  FACEBOOK_PHOTOS_MAX,
  FACEBOOK_SCHEDULE_MAX_DAYS,
  FACEBOOK_SCHEDULE_MIN_MINUTES,
  FACEBOOK_VIDEO_MAX_BYTES,
  facebookService,
} from '@/services/facebook';
import { instagramPublishingService } from '@/services/instagramPublishing';
import { DEFAULT_FIRST_COMMENT, postCalendarService } from '@/services/postCalendar';
import type { FacebookPage, FacebookPostInput, FacebookStatus, FacebookVideoAsset } from '@/types/facebook';
import type { PublicationCreateInput, PublishingStatus } from '@/types/instagramPublishing';
import type { FirstCommentInput } from '@/types/postCalendar';

export type SharedPlatform = 'facebook' | 'instagram';

/** Instagram's brand pink, used as the accent next to Facebook blue. */
export const IG_PINK = '#d62976';
const IG_GRADIENT = 'linear-gradient(135deg, #feda75 0%, #fa7e1e 25%, #d62976 55%, #962fbf 80%, #4f5bd5 100%)';
const FB_GRADIENT = `linear-gradient(135deg, ${FB_BLUE} 0%, #0b3d91 100%)`;

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';
const pad = (n: number) => String(n).padStart(2, '0');
const toLocalInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
const URL_RE = /^https?:\/\/[^\s/$.?#][^\s]*\.[^\s]+$/i;
const HTTPS_RE = /^https:\/\/\S+\.\S+/i;
const MENTION = /(?<![\p{L}\p{N}_])@[\p{L}\p{N}_.]+/gu;
const VIDEO_TYPES = ['video/mp4', 'video/quicktime'];

interface Picture {
  id: string;
  previewUrl: string | null;
}

/** Why a platform cannot be used right now (English source text, translated at render), or null when it can. */
interface PlatformState {
  /** False = the member may not publish there: the platform is not offered at all. */
  allowed: boolean;
  blocker: string | null;
  fix?: { to: string; label: string };
}

/** Facebook: allowed with facebook:publish; usable when a Page is connected. */
export function facebookState(can: boolean, status: FacebookStatus | null | undefined, loadError: boolean): PlatformState {
  if (!can || status?.canPublish === false) return { allowed: false, blocker: null };
  if (loadError) return { allowed: true, blocker: msg('Could not check Facebook right now. Try again in a minute.') };
  if (!status) return { allowed: true, blocker: msg('Checking Facebook…') };
  if (!status.configured) return { allowed: true, blocker: msg('Facebook is not set up on this server yet. Ask an Owner to set it up.') };
  const live = status.pages.filter((p) => p.status !== 'disconnected');
  if (!live.length) return { allowed: true, blocker: msg('No Facebook Page is connected yet.'), fix: { to: '/facebook', label: msg('Connect a Page') } };
  if (!live.some((p) => p.status === 'connected'))
    return { allowed: true, blocker: msg('Your Facebook Page needs to be connected again.'), fix: { to: '/facebook', label: msg('Open Facebook Page') } };
  return { allowed: true, blocker: null };
}

/** Instagram: allowed with instagram:publish; usable when an account that can publish is connected. */
export function instagramState(can: boolean, status: PublishingStatus | null | undefined, loadError: boolean): PlatformState {
  if (!can) return { allowed: false, blocker: null };
  if (isDemoMode) return { allowed: true, blocker: msg('Sample mode has no real Instagram account, so Instagram posts cannot be made here.') };
  if (loadError) return { allowed: true, blocker: msg('Could not check Instagram right now. Try again in a minute.') };
  if (!status) return { allowed: true, blocker: msg('Checking Instagram…') };
  if (!status.canPublish) return { allowed: false, blocker: null };
  if (!status.enabled) return { allowed: true, blocker: msg('Instagram is not set up on this server yet. Ask an Owner to set it up.') };
  if (!status.accounts.length) return { allowed: true, blocker: msg('No Instagram account is connected yet.'), fix: { to: '/accounts', label: msg('Go to accounts') } };
  if (!status.accounts.some((a) => a.canPublish))
    return { allowed: true, blocker: msg('Your Instagram account cannot post right now. Open Accounts to see why.'), fix: { to: '/accounts', label: msg('Go to accounts') } };
  return { allowed: true, blocker: null };
}

interface Outcome {
  platform: SharedPlatform;
  ok: boolean;
  /** English source text, translated at render. */
  title: string;
  /** Server text (already in the reader's language or English). */
  detail?: string | null;
}

/**
 * One composer for Facebook and Instagram: write once, tick one or both platforms, add pictures or a video once, then
 * publish now or schedule (with Repeat). It calls the same endpoints as the two single-platform composers and shows
 * each platform's result separately, so one platform failing never hides behind the other working.
 */
export function SharedPostComposer({
  facebook,
  facebookError = false,
  instagram,
  instagramError = false,
}: {
  facebook?: FacebookStatus | null;
  facebookError?: boolean;
  instagram?: PublishingStatus | null;
  instagramError?: boolean;
}) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const ids = useId();
  const photoInput = useRef<HTMLInputElement>(null);
  const videoInput = useRef<HTMLInputElement>(null);

  const fb = facebookState(can('facebook:publish'), facebook, facebookError);
  const ig = instagramState(can('instagram:publish'), instagram, instagramError);
  const fbPages: FacebookPage[] = useMemo(() => (facebook?.pages ?? []).filter((p) => p.status === 'connected'), [facebook]);
  const igAccounts = useMemo(() => (instagram?.accounts ?? []).filter((a) => a.canPublish), [instagram]);
  const L = instagram?.limits;
  const igCaptionMax = L?.captionMax ?? 2200;
  const igHashtagsMax = L?.hashtagsMax ?? 30;
  const igMentionsMax = L?.mentionsMax ?? 20;
  const igCarouselMax = L?.carouselMax ?? 10;
  const igScheduleDays = L?.scheduleMaxDays ?? 75;

  const usable = (p: SharedPlatform) => (p === 'facebook' ? fb.allowed && !fb.blocker : ig.allowed && !ig.blocker);
  const [picked, setPicked] = useState<SharedPlatform[]>([]);
  const [touchedPick, setTouchedPick] = useState(false);
  // Until the person changes the ticks, every platform that can post is ticked (they load at different times).
  useEffect(() => {
    if (!touchedPick) setPicked((['facebook', 'instagram'] as SharedPlatform[]).filter(usable));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fb.blocker, fb.allowed, ig.blocker, ig.allowed, touchedPick]);
  const onFb = picked.includes('facebook');
  const onIg = picked.includes('instagram');
  const toggle = (p: SharedPlatform) => {
    setTouchedPick(true);
    setPicked((prev) => (prev.includes(p) ? prev.filter((x) => x !== p) : [...prev, p]));
    setErrors([]);
  };

  const [pageId, setPageId] = useState('');
  const [accountId, setAccountId] = useState('');
  useEffect(() => {
    if (!fbPages.some((p) => p.id === pageId)) setPageId(fbPages[0]?.id ?? '');
  }, [fbPages, pageId]);
  useEffect(() => {
    if (!igAccounts.some((a) => a.id === accountId)) setAccountId(igAccounts[0]?.id ?? '');
  }, [igAccounts, accountId]);
  const page = fbPages.find((p) => p.id === pageId);
  const account = igAccounts.find((a) => a.id === accountId);

  const [text, setText] = useState('');
  const compliance = useComplianceCheck(text, 'post'); // checked once for both platforms
  const [link, setLink] = useState('');
  const [media, setMedia] = useState<'photos' | 'video'>('photos');
  const [pictures, setPictures] = useState<Picture[]>([]);
  const [video, setVideo] = useState<(FacebookVideoAsset & { name: string; localUrl: string | null }) | null>(null);
  const [igVideoUrl, setIgVideoUrl] = useState('');
  const [when, setWhen] = useState<'now' | 'schedule'>('now');
  const [scheduledLocal, setScheduledLocal] = useState('');
  const [repeat, setRepeat] = useState<RepeatDraft>(emptyRepeat);
  const [firstComment, setFirstComment] = useState<FirstCommentInput>({ enabled: true, text: DEFAULT_FIRST_COMMENT });
  const [errors, setErrors] = useState<string[]>([]);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [sending, setSending] = useState(false);
  const [outcomes, setOutcomes] = useState<Outcome[]>([]);

  const photosMax = Math.min(FACEBOOK_PHOTOS_MAX, igCarouselMax);
  const canRepeat = !(media === 'video' && onFb);
  const repeating = when === 'schedule' && canRepeat && repeat.frequency !== 'off';
  const minMinutes = onFb ? FACEBOOK_SCHEDULE_MIN_MINUTES : 2;
  const maxDays = Math.min(onFb ? FACEBOOK_SCHEDULE_MAX_DAYS : Infinity, onIg ? igScheduleDays : Infinity, Math.max(FACEBOOK_SCHEDULE_MAX_DAYS, igScheduleDays));
  const showLink = onFb && !onIg;
  const hashtags = countHashtags(text);
  const accent = onIg && !onFb ? IG_PINK : FB_BLUE;

  // ------------------------------------------------------------------ uploads (once, whatever platforms are ticked)
  const onPhoto = async (file: File | undefined) => {
    if (photoInput.current) photoInput.current.value = '';
    if (!file) return;
    setUploadError(null);
    if (file.type !== 'image/jpeg') return setUploadError(t('Upload a JPEG picture.'));
    if (file.size > FACEBOOK_IMAGE_MAX_BYTES) return setUploadError(t('The picture is too large (max {mb} MB).', { mb: Math.round(FACEBOOK_IMAGE_MAX_BYTES / 1048576) }));
    setUploading(true);
    try {
      // Facebook and Instagram keep uploaded pictures in the same store, so one upload serves both posts.
      const uploaded = can('facebook:publish') ? await facebookService.uploadImage(file) : await instagramPublishingService.uploadAsset(file);
      setPictures((prev) => [...prev, { id: uploaded.id, previewUrl: uploaded.previewUrl ?? null }].slice(0, photosMax));
    } catch (e) {
      setUploadError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  };

  const onVideo = async (file: File | undefined) => {
    if (videoInput.current) videoInput.current.value = '';
    if (!file) return;
    setUploadError(null);
    if (!VIDEO_TYPES.includes(file.type)) return setUploadError(t('Upload an MP4 or MOV video.'));
    if (file.size > FACEBOOK_VIDEO_MAX_BYTES) return setUploadError(t('The video is too large (max {mb} MB).', { mb: Math.round(FACEBOOK_VIDEO_MAX_BYTES / 1048576) }));
    setUploading(true);
    try {
      const uploaded = await facebookService.uploadVideo(file);
      const localUrl = typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null;
      setVideo({ ...uploaded, name: file.name, localUrl });
    } catch (e) {
      setUploadError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  };

  // ------------------------------------------------------------------ checks
  const hasFbMedia = media === 'photos' ? pictures.length > 0 : !!video;
  const hasIgMedia = media === 'photos' ? pictures.length > 0 : !!igVideoUrl.trim();

  const validate = (): string[] => {
    const out: string[] = [];
    if (!picked.length) out.push(t('Choose Facebook, Instagram or both.'));
    if (onFb) {
      if (!page) out.push(t('Choose a Facebook Page.'));
      if (!text.trim() && !(showLink && link.trim()) && !hasFbMedia) out.push(t('Facebook: write some text, or add a link or a picture.'));
      if (text.length > FACEBOOK_MESSAGE_MAX) out.push(t('Facebook: the text is too long (max {max} characters).', { max: FACEBOOK_MESSAGE_MAX.toLocaleString('en-US') }));
      if (showLink && link.trim() && !URL_RE.test(link.trim())) out.push(t('The link must be a full web address starting with https://'));
      if (showLink && link.trim() && hasFbMedia) out.push(t('Add a link or a picture, not both. Facebook shows only one of them.'));
      if (media === 'video' && !video) out.push(t('Facebook: upload the video file.'));
    }
    if (onIg) {
      if (!account) out.push(t('Choose an Instagram account.'));
      if (!hasIgMedia) out.push(t('Instagram needs at least one picture or video. Add one, or untick Instagram.'));
      if (media === 'video' && igVideoUrl.trim() && !HTTPS_RE.test(igVideoUrl.trim())) out.push(t('The Instagram video link must be a public https:// address.'));
      if (media === 'photos' && pictures.length > 0 && instagram && !instagram.uploadsAvailable)
        out.push(t('Instagram cannot use uploaded pictures on this server yet. Untick Instagram, or post it from the Instagram Publish screen with a picture link.'));
      if (text.length > igCaptionMax) out.push(t('Instagram: the text is too long (max {max} characters).', { max: igCaptionMax.toLocaleString('en-US') }));
      if (hashtags > igHashtagsMax) out.push(t('Instagram: use at most {max} hashtags.', { max: igHashtagsMax }));
      if ((text.match(MENTION) ?? []).length > igMentionsMax) out.push(t('Instagram: use at most {max} @mentions.', { max: igMentionsMax }));
    }
    if (when === 'schedule') {
      const at = scheduledLocal ? new Date(scheduledLocal).getTime() : NaN;
      if (Number.isNaN(at)) out.push(t('Choose a date and time.'));
      else if (at < Date.now() + minMinutes * 60_000) out.push(t('Choose a time at least {min} minutes from now.', { min: minMinutes }));
      else if (at > Date.now() + maxDays * 86_400_000) out.push(t('Posts can be scheduled at most {days} days ahead.', { days: maxDays }));
      if (!Number.isNaN(at) && canRepeat) out.push(...repeatProblems(repeat, new Date(at)).map((p) => t(p)));
    }
    return out;
  };

  // ------------------------------------------------------------------ request bodies (the same shapes the single composers send)
  const scheduledAt = when === 'schedule' ? localToIsoWithOffset(scheduledLocal) : undefined;
  const comment = firstCommentBody(firstComment);

  const facebookBody = (): FacebookPostInput => ({
    ...(text.trim() ? { message: text.trim() } : {}),
    ...(showLink && link.trim() ? { link: link.trim() } : {}),
    ...(media === 'photos' && pictures.length === 1 ? { imageAssetId: pictures[0].id } : {}),
    ...(media === 'photos' && pictures.length > 1 ? { photoAssetIds: pictures.map((p) => p.id) } : {}),
    ...(media === 'video' && video ? { videoAssetId: video.id } : {}),
    ...(scheduledAt ? { scheduledAt } : {}),
    firstComment: comment,
  });

  const instagramBody = (): PublicationCreateInput => ({
    accountId,
    kind: media === 'video' ? 'reel' : pictures.length > 1 ? 'carousel' : 'image',
    caption: text.trim() || null,
    items: media === 'video' ? [{ type: 'video', url: igVideoUrl.trim() }] : pictures.map((p) => ({ type: 'image' as const, assetId: p.id })),
    scheduledAt: scheduledAt ?? null,
    ...(media === 'video' ? { shareToFeed: true } : {}),
    firstComment: comment,
  });

  const postFacebook = async (): Promise<Outcome> => {
    const body = facebookBody();
    if (repeating) {
      const { firstComment: fc, ...rest } = body;
      const series = await postCalendarService.createSeries({ platform: 'facebook', pageId, facebook: { ...rest, scheduledAt: rest.scheduledAt! }, repeat: toRule(repeat)!, firstComment: fc });
      return { platform: 'facebook', ok: true, title: msg('Repeating post scheduled'), detail: series.firstCommentWarning };
    }
    const post = await facebookService.createPost(pageId, body);
    return { platform: 'facebook', ok: true, title: post.status === 'scheduled' ? msg('Post scheduled') : msg('Post published on Facebook'), detail: post.firstCommentWarning };
  };

  const postInstagram = async (): Promise<Outcome> => {
    const body = instagramBody();
    if (repeating) {
      const { firstComment: fc, ...rest } = body;
      const series = await postCalendarService.createSeries({ platform: 'instagram', instagram: { ...rest, scheduledAt: rest.scheduledAt! }, repeat: toRule(repeat)!, firstComment: fc });
      return { platform: 'instagram', ok: true, title: msg('Repeating post scheduled'), detail: series.firstCommentWarning };
    }
    const pub = await instagramPublishingService.create(body);
    return { platform: 'instagram', ok: true, title: pub.status === 'scheduled' ? msg('Post scheduled') : msg('Post sent to Instagram'), detail: pub.firstCommentWarning };
  };

  const reset = () => {
    setText('');
    setLink('');
    setPictures([]);
    setVideo(null);
    setIgVideoUrl('');
    setWhen('now');
    setScheduledLocal('');
    setRepeat(emptyRepeat());
    setErrors([]);
  };

  const send = async () => {
    setConfirm(false);
    setSending(true);
    setOutcomes([]);
    const targets = [...picked];
    const settled = await Promise.allSettled(targets.map((p) => (p === 'facebook' ? postFacebook() : postInstagram())));
    const results: Outcome[] = settled.map((r, i) => {
      if (r.status === 'fulfilled') return r.value;
      if (targets[i] === 'facebook') refreshOnPageStateError(r.reason);
      return { platform: targets[i], ok: false, title: msg('Not posted'), detail: r.reason instanceof Error ? r.reason.message : String(r.reason) };
    });
    ['facebook:posts', 'facebook:summary', 'calendar', 'ig:publish:list', 'ig:publish:limit', 'activity'].forEach(invalidateQueries);
    setOutcomes(results);
    setSending(false);
    const worked = results.filter((r) => r.ok).map((r) => r.platform);
    if (worked.length === results.length) {
      reset();
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: results.length > 1 ? t('Done on Facebook and Instagram') : t(results[0].title),
        description: isDemoMode ? t('Saved in the sample data only. Nothing was posted to Facebook.') : undefined,
      });
    } else if (worked.length) {
      // Keep everything for the retry, but untick what already went out so it is not posted twice.
      setTouchedPick(true);
      setPicked((prev) => prev.filter((p) => !worked.includes(p)));
    }
  };

  const submit = () => {
    setOutcomes([]);
    const found = validate();
    setErrors(found);
    if (found.length) return;
    if (when === 'now') setConfirm(true);
    else void send();
  };

  const now = new Date();
  const minLocal = toLocalInput(new Date(now.getTime() + (minMinutes + 1) * 60_000));
  const maxLocal = toLocalInput(new Date(now.getTime() + Math.min(maxDays, 365) * 86_400_000));
  const firstAt = when === 'schedule' && scheduledLocal ? new Date(scheduledLocal) : null;
  const previewSrc = (p: Picture) => (p.previewUrl ? (p.previewUrl.startsWith('blob:') ? p.previewUrl : apiAssetUrl(p.previewUrl) ?? undefined) : undefined);
  const offered = (['facebook', 'instagram'] as SharedPlatform[]).filter((p) => (p === 'facebook' ? fb.allowed : ig.allowed));
  const failed = outcomes.filter((o) => !o.ok);
  const worked = outcomes.filter((o) => o.ok);

  if (!offered.length)
    return (
      <Notice tone="warning" title={t('You cannot post right now')}>
        {t('Only an Editor, Admin or Owner can post on Facebook or Instagram. Ask an Owner for access.')}
      </Notice>
    );

  const platformName = (p: SharedPlatform) => (p === 'facebook' ? t('Facebook') : t('Instagram'));
  const pictureLabel = media === 'photos' ? (pictures.length === 0 ? t('No picture yet') : pictures.length === 1 ? t('1 picture') : t('{n} pictures', { n: pictures.length })) : video ? t('Video added') : t('No video yet');

  return (
    <div className="grid gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
      <div className="space-y-5 min-w-0">
        {/* Step 1: where */}
        <Card className="p-5 space-y-4">
          <StepTitle n={1} title={t('Where do you want to post?')} subtitle={t('Tick one or both. You can tick both to post the same thing in one go.')} />
          <div className="grid gap-3 sm:grid-cols-2" role="group" aria-label={t('Platforms')}>
            {offered.map((p) => {
              const state = p === 'facebook' ? fb : ig;
              const on = picked.includes(p);
              const disabled = !!state.blocker;
              const sub =
                p === 'facebook'
                  ? page?.name ?? (fbPages[0]?.name ?? t('Facebook Page'))
                  : account ? `@${account.username}` : t('Instagram account');
              return (
                <div key={p} className="space-y-1.5">
                  <button
                    type="button"
                    role="checkbox"
                    aria-checked={on}
                    aria-label={t('Post on {platform}', { platform: platformName(p) })}
                    disabled={disabled}
                    onClick={() => toggle(p)}
                    data-testid={`platform-${p}`}
                    className={cn(
                      'group relative w-full overflow-hidden rounded-2xl border-2 p-4 text-left transition-all duration-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-border-focused',
                      on ? 'border-transparent shadow-lg -translate-y-0.5' : 'border-border-strong bg-surface-card-subtle hover:-translate-y-0.5 hover:shadow-md',
                      disabled && 'opacity-60 cursor-not-allowed hover:translate-y-0 hover:shadow-none',
                    )}
                    style={on ? { background: p === 'facebook' ? FB_GRADIENT : IG_GRADIENT } : undefined}
                  >
                    <span aria-hidden className={cn('pointer-events-none absolute -right-8 -top-10 h-28 w-28 rounded-full blur-2xl transition-opacity', on ? 'bg-white/25 opacity-100' : 'opacity-0')} />
                    <span className="relative flex items-center gap-3">
                      <span className={cn('flex h-11 w-11 items-center justify-center rounded-xl shadow-sm', on ? 'bg-white/20' : 'bg-surface-card')}>
                        {p === 'facebook' ? <FacebookIcon className="h-7 w-7" /> : <InstagramIcon className="h-7 w-7" />}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className={cn('block font-heading text-[1.0625rem] font-bold', on ? 'text-white' : 'text-text-primary')}>{platformName(p)}</span>
                        <span className={cn('block truncate text-body-sm', on ? 'text-white/85' : 'text-text-secondary')}>{disabled ? t('Not ready') : sub}</span>
                      </span>
                      <span
                        aria-hidden
                        className={cn('flex h-7 w-7 items-center justify-center rounded-full border-2 transition-all', on ? 'border-white bg-white scale-110' : 'border-border-strong')}
                      >
                        {on && (
                          <span className="inline-flex" style={{ color: p === 'facebook' ? FB_BLUE : IG_PINK }}>
                            <Icon name="check" className="text-[1.1rem]" />
                          </span>
                        )}
                      </span>
                    </span>
                  </button>
                  {state.blocker && (
                    <p className="text-[0.75rem] text-warning flex items-start gap-1.5" data-testid={`platform-${p}-blocker`}>
                      <Icon name="info" className="text-[0.9rem] mt-px shrink-0" />
                      <span>
                        {t(state.blocker)}{' '}
                        {state.fix && (
                          <Link to={state.fix.to} className="font-semibold underline">
                            {t(state.fix.label)}
                          </Link>
                        )}
                      </span>
                    </p>
                  )}
                </div>
              );
            })}
          </div>
          {(onFb && fbPages.length > 1) || (onIg && igAccounts.length > 1) ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {onFb && fbPages.length > 1 && (
                <Field label={t('Facebook Page')} htmlFor={`${ids}-page`}>
                  <Select id={`${ids}-page`} value={pageId} onChange={(e) => setPageId(e.target.value)} className="w-full">
                    {fbPages.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
              {onIg && igAccounts.length > 1 && (
                <Field label={t('Instagram account')} htmlFor={`${ids}-acc`}>
                  <Select id={`${ids}-acc`} value={accountId} onChange={(e) => setAccountId(e.target.value)} className="w-full">
                    {igAccounts.map((a) => (
                      <option key={a.id} value={a.id}>
                        @{a.username}
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
            </div>
          ) : null}
        </Card>

        {/* Step 2: what */}
        <Card className="p-5 space-y-4">
          <StepTitle n={2} title={t('Write your post')} subtitle={t('The same text goes to every platform you ticked.')} />
          <Field
            label={t('Post text')}
            htmlFor={`${ids}-text`}
            hint={
              <span className="flex flex-wrap gap-1.5 justify-end">
                {onFb && (
                  <LimitChip tone={FB_BLUE} over={text.length > FACEBOOK_MESSAGE_MAX}>
                    <FacebookIcon className="h-3 w-3" /> {t('{n} characters', { n: text.length.toLocaleString('en-US') })}
                  </LimitChip>
                )}
                {onIg && (
                  <LimitChip tone={IG_PINK} over={text.length > igCaptionMax || hashtags > igHashtagsMax}>
                    <InstagramIcon className="h-3 w-3" /> {t('{n} / {max} characters', { n: text.length, max: igCaptionMax })} · {t('{n} / {max} hashtags', { n: hashtags, max: igHashtagsMax })}
                  </LimitChip>
                )}
              </span>
            }
          >
            <textarea
              id={`${ids}-text`}
              rows={7}
              className={textareaCls}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={t('What do you want to tell people? Hindi and English both work.')}
            />
            <ComplianceNotice result={compliance} className="mt-2" />
          </Field>

          {showLink && (
            <Field label={t('Link (optional, Facebook only)')} htmlFor={`${ids}-link`}>
              <TextInput id={`${ids}-link`} type="url" inputMode="url" placeholder="https://…" value={link} onChange={(e) => setLink(e.target.value)} />
            </Field>
          )}
          {onIg && (
            <p className="text-[0.75rem] text-text-tertiary flex items-start gap-1.5">
              <span className="inline-flex shrink-0" style={{ color: IG_PINK }}>
                <Icon name="info" className="text-[0.9rem] mt-px" />
              </span>
              {t('Instagram posts cannot have a link. Use "Add website link as first comment" below instead.')}
            </p>
          )}

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <span className="text-label-sm text-text-primary font-semibold">
                {t('Pictures or video')} {onIg ? <span className="text-error">*</span> : <span className="text-text-tertiary font-normal">{t('(optional)')}</span>}
              </span>
              <SegmentedControl
                size="xs"
                ariaLabel={t('Media')}
                value={media}
                onChange={(m) => {
                  setMedia(m);
                  setUploadError(null);
                }}
                options={[
                  { value: 'photos', label: t('Pictures') },
                  { value: 'video', label: t('Video') },
                ]}
              />
            </div>
            {onIg && <p className="text-[0.6875rem] text-text-tertiary">{t('Instagram needs at least one picture or video.')}</p>}

            {media === 'photos' && (
              <div className="space-y-2">
                <input ref={photoInput} type="file" accept="image/jpeg" className="sr-only" aria-label={t('Choose a picture')} onChange={(e) => void onPhoto(e.target.files?.[0])} />
                <div className="flex flex-wrap gap-2">
                  {pictures.map((p, i) => (
                    <div key={p.id} className="relative h-20 w-20 overflow-hidden rounded-xl bg-slate-950 shadow-md group">
                      {previewSrc(p) ? (
                        <ImageWithFallback src={previewSrc(p)} alt={t('Picture {n}', { n: i + 1 })} className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-110" />
                      ) : (
                        <span className="flex h-full w-full items-center justify-center text-text-tertiary">
                          <Icon name="image" />
                        </span>
                      )}
                      <button
                        type="button"
                        aria-label={t('Remove picture {n}', { n: i + 1 })}
                        onClick={() => setPictures((prev) => prev.filter((x) => x.id !== p.id))}
                        className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-black/60 text-white opacity-80 hover:opacity-100"
                      >
                        <Icon name="close" className="text-[0.75rem]" />
                      </button>
                    </div>
                  ))}
                  {pictures.length < photosMax && (
                    <button
                      type="button"
                      onClick={() => photoInput.current?.click()}
                      disabled={uploading}
                      className="flex h-20 w-20 flex-col items-center justify-center gap-1 rounded-xl border-2 border-dashed border-border-strong text-text-secondary transition-all hover:-translate-y-0.5 hover:border-border-focused hover:text-text-primary disabled:opacity-60"
                    >
                      <Icon name={uploading ? 'progress_activity' : 'add_photo_alternate'} className={cn('text-[1.5rem]', uploading && 'animate-spin')} />
                      <span className="text-[0.6875rem] font-semibold">{uploading ? t('Uploading…') : pictures.length ? t('Add more') : t('Upload picture')}</span>
                    </button>
                  )}
                </div>
                <p className="text-[0.6875rem] text-text-tertiary">
                  {t('JPEG, up to {mb} MB each. Up to {max} pictures: Facebook makes one post with several photos, Instagram makes a carousel.', {
                    mb: Math.round(FACEBOOK_IMAGE_MAX_BYTES / 1048576),
                    max: photosMax,
                  })}
                </p>
              </div>
            )}

            {media === 'video' && (
              <div className="space-y-3">
                {onFb && (
                  <div className="space-y-1.5">
                    <input ref={videoInput} type="file" accept="video/mp4,video/quicktime" className="sr-only" aria-label={t('Choose a video')} onChange={(e) => void onVideo(e.target.files?.[0])} />
                    {video ? (
                      <div className="flex items-center gap-3 rounded-xl border border-border-strong bg-surface-card-subtle p-2">
                        <span className="flex h-12 w-12 items-center justify-center rounded-lg text-white shadow-sm" style={{ background: FB_GRADIENT }}>
                          <Icon name="play_circle" className="text-[1.5rem]" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-body-sm text-text-primary">{video.name}</span>
                          <span className="block text-[0.6875rem] text-text-tertiary">{t('{mb} MB video added', { mb: (video.byteSize / 1048576).toFixed(1) })}</span>
                        </span>
                        <Button size="icon" variant="ghost" icon="close" aria-label={t('Remove video')} onClick={() => setVideo(null)} />
                      </div>
                    ) : (
                      <Button size="sm" icon="movie" loading={uploading} onClick={() => videoInput.current?.click()}>
                        {t('Upload video')}
                      </Button>
                    )}
                    <p className="text-[0.6875rem] text-text-tertiary flex items-center gap-1">
                      <FacebookIcon className="h-3 w-3" />
                      {t('For Facebook. MP4 or MOV, up to {mb} MB.', { mb: Math.round(FACEBOOK_VIDEO_MAX_BYTES / 1048576) })}
                    </p>
                  </div>
                )}
                {onIg && (
                  <Field
                    label={t('Video link for Instagram')}
                    htmlFor={`${ids}-igvideo`}
                    hint={t('Instagram downloads the video from a public https:// link (MP4). It becomes a reel.')}
                  >
                    <TextInput id={`${ids}-igvideo`} type="url" inputMode="url" placeholder={t('https://… link to a video (MP4)')} value={igVideoUrl} onChange={(e) => setIgVideoUrl(e.target.value)} />
                  </Field>
                )}
                {!onFb && !onIg && <p className="text-[0.75rem] text-text-tertiary">{t('Tick Facebook or Instagram first.')}</p>}
              </div>
            )}
            {uploadError && (
              <p role="alert" className="text-[0.75rem] text-error">
                {uploadError}
              </p>
            )}
          </div>
        </Card>

        {/* Step 3: when */}
        <Card className="p-5 space-y-4">
          <StepTitle n={3} title={t('When should it go out?')} subtitle={t('Publish right away, or pick a date and time.')} />
          <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label={t('When')}>
            {(['now', 'schedule'] as const).map((w) => (
              <label
                key={w}
                className={cn(
                  'flex cursor-pointer items-center gap-3 rounded-xl border-2 p-3 transition-all',
                  when === w ? 'shadow-md -translate-y-0.5' : 'border-border-strong hover:border-border-focused',
                )}
                style={when === w ? { borderColor: accent, background: `color-mix(in srgb, ${accent} 8%, var(--app-surface))` } : undefined}
              >
                <input type="radio" name={`${ids}-when`} className="sr-only" checked={when === w} onChange={() => setWhen(w)} />
                <span className="flex h-9 w-9 items-center justify-center rounded-full text-white shadow-sm" style={{ background: when === w ? accent : 'var(--app-border-strong)' }}>
                  <Icon name={w === 'now' ? 'bolt' : 'event'} className="text-[1.1rem]" />
                </span>
                <span>
                  <span className="block text-body-sm font-semibold text-text-primary">{w === 'now' ? t('Publish now') : t('Schedule')}</span>
                  <span className="block text-[0.6875rem] text-text-tertiary">{w === 'now' ? t('Goes live as soon as you confirm.') : t('Pick the day and time.')}</span>
                </span>
              </label>
            ))}
          </div>
          {when === 'schedule' && (
            <div className="space-y-3 animate-fade-in">
              <div className="flex flex-wrap items-center gap-3">
                <TextInput type="datetime-local" aria-label={t('Date and time')} className="w-auto" min={minLocal} max={maxLocal} value={scheduledLocal} onChange={(e) => setScheduledLocal(e.target.value)} />
                <span className="text-[0.6875rem] text-text-tertiary">
                  {t('Your local time. From {min} minutes to {days} days ahead.', { min: minMinutes, days: maxDays })}
                </span>
              </div>
              {canRepeat ? (
                <RepeatControl value={repeat} onChange={setRepeat} first={firstAt && !Number.isNaN(firstAt.getTime()) ? firstAt : null} windowDays={maxDays} accent={accent} />
              ) : (
                <p className="text-[0.75rem] text-text-tertiary">{t('A Facebook video cannot repeat. It is scheduled once.')}</p>
              )}
            </div>
          )}
          {picked.length > 0 && <FirstCommentControl value={firstComment} onChange={setFirstComment} platform={onIg ? 'instagram' : 'facebook'} accent={accent} />}
        </Card>

        {/* Results: one line per platform, so a failure is never hidden behind a success. */}
        {outcomes.length > 0 && (
          <Card className="p-5 space-y-3" data-testid="post-results" role="status">
            <p className="font-heading text-[1.0625rem] font-semibold text-text-primary">
              {failed.length === 0 ? t('All done') : worked.length === 0 ? t('Nothing was posted') : t('Posted on one platform only')}
            </p>
            <ul className="space-y-2">
              {outcomes.map((o) => (
                <li
                  key={o.platform}
                  data-testid={`result-${o.platform}`}
                  className={cn('flex items-start gap-3 rounded-xl border p-3', o.ok ? 'border-status-active/40 bg-status-active/10' : 'border-error/40 bg-error/10')}
                >
                  {o.platform === 'facebook' ? <FacebookIcon className="h-6 w-6 mt-0.5" /> : <InstagramIcon className="h-6 w-6 mt-0.5" />}
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5 text-body-sm font-semibold text-text-primary">
                      <Icon name={o.ok ? 'check_circle' : 'error'} className={cn('text-[1rem]', o.ok ? 'text-status-active' : 'text-error')} />
                      {platformName(o.platform)}: {t(o.title)}
                    </span>
                    {o.detail && <span className={cn('block text-[0.75rem] mt-0.5', o.ok ? 'text-warning' : 'text-error')}>{o.detail}</span>}
                  </span>
                </li>
              ))}
            </ul>
            {failed.length > 0 && worked.length > 0 && (
              <p className="text-[0.75rem] text-text-secondary">
                {t('Your text and media are still here. {platform} is unticked because it already worked. Fix the problem and press the button again to post only where it failed.', {
                  platform: worked.map((w) => platformName(w.platform)).join(', '),
                })}
              </p>
            )}
          </Card>
        )}

        {errors.length > 0 && (
          <ul role="alert" className="space-y-1 rounded-xl border border-error/40 bg-error/10 p-3 text-[0.75rem] text-error">
            {errors.map((e) => (
              <li key={e} className="flex items-start gap-1.5">
                <Icon name="error" className="text-[0.9rem] mt-px shrink-0" />
                {e}
              </li>
            ))}
          </ul>
        )}

        <div className="flex flex-wrap items-center justify-end gap-3">
          <span className="text-[0.75rem] text-text-tertiary">
            {picked.length ? t('Goes to: {list}', { list: picked.map(platformName).join(' + ') }) : t('Tick at least one platform.')}
          </span>
          <Button variant="primary" icon={when === 'now' ? 'send' : 'schedule'} loading={sending} disabled={uploading} onClick={submit}>
            {when === 'now'
              ? picked.length > 1
                ? t('Publish on both')
                : t('Publish')
              : repeating
                ? t('Schedule repeating post')
                : picked.length > 1
                  ? t('Schedule on both')
                  : t('Schedule post')}
          </Button>
        </div>
      </div>

      {/* Live preview */}
      <div className="min-w-0">
        <div className="space-y-4 xl:sticky xl:top-4">
          <div className="flex items-center gap-2">
            <Icon name="visibility" className="text-text-secondary" />
            <span className="font-heading text-[1.0625rem] font-semibold text-text-primary">{t('Live preview')}</span>
            <span className="text-[0.6875rem] text-text-tertiary">{pictureLabel}</span>
          </div>
          {!picked.length && (
            <Card className="p-8 text-center text-body-sm text-text-tertiary">
              <Icon name="touch_app" className="text-[2rem] mb-2 block mx-auto" />
              {t('Tick Facebook or Instagram to see how your post will look.')}
            </Card>
          )}
          {onFb && (
            <FacebookPreview
              name={page?.name ?? t('Facebook Page')}
              picture={page?.pictureUrl ?? null}
              text={text}
              link={showLink ? link.trim() : ''}
              images={media === 'photos' ? pictures.map(previewSrc) : []}
              video={media === 'video' ? video?.localUrl ?? (video ? '' : null) : null}
              scheduled={firstAt}
            />
          )}
          {onIg && (
            <InstagramPreview
              username={account?.username ?? t('Instagram account')}
              picture={account?.profilePictureUrl ?? null}
              text={text}
              images={media === 'photos' ? pictures.map(previewSrc) : []}
              video={media === 'video' && igVideoUrl.trim() ? igVideoUrl.trim() : null}
              scheduled={firstAt}
            />
          )}
        </div>
      </div>

      <Modal
        open={confirm}
        onClose={() => setConfirm(false)}
        icon="send"
        title={t('Publish this post now?')}
        footer={
          <>
            <Button onClick={() => setConfirm(false)}>{t('Cancel')}</Button>
            <Button variant="primary" loading={sending} onClick={() => void send()} data-autofocus>
              {t('Yes, publish')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">
          {isDemoMode ? t('This is sample data: the post is only added to the sample list.') : t('This will post publicly on:')}
        </p>
        {!isDemoMode && (
          <ul className="mt-2 space-y-1.5">
            {onFb && (
              <li className="flex items-center gap-2 text-body-sm text-text-primary">
                <FacebookIcon className="h-5 w-5" /> {page?.name}
              </li>
            )}
            {onIg && (
              <li className="flex items-center gap-2 text-body-sm text-text-primary">
                <InstagramIcon className="h-5 w-5" /> @{account?.username}
              </li>
            )}
          </ul>
        )}
      </Modal>
    </div>
  );
}

function StepTitle({ n, title, subtitle }: { n: number; title: string; subtitle: string }) {
  return (
    <div className="flex items-start gap-3">
      <span
        aria-hidden
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full font-heading text-body-sm font-bold text-white shadow-md"
        style={{ background: `linear-gradient(135deg, ${FB_BLUE}, #962fbf 60%, ${IG_PINK})` }}
      >
        {n}
      </span>
      <div className="min-w-0">
        <h2 className="font-heading text-[1.0625rem] leading-6 font-semibold text-text-primary">{title}</h2>
        <p className="text-body-sm text-text-secondary">{subtitle}</p>
      </div>
    </div>
  );
}

function LimitChip({ tone, over, children }: { tone: string; over: boolean; children: ReactNode }) {
  return (
    <span
      className={cn('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold tabular-nums', over ? 'bg-error/15 text-error' : 'text-text-secondary')}
      style={over ? undefined : { background: `color-mix(in srgb, ${tone} 12%, transparent)` }}
    >
      {children}
    </span>
  );
}

const whenLabel = (d: Date | null) => (d && !Number.isNaN(d.getTime()) ? d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : null);

function Avatar({ src, fallback, ring }: { src: string | null; fallback: ReactNode; ring?: string }) {
  return (
    <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-full p-[2px]" style={{ background: ring ?? 'transparent' }}>
      <span className="flex h-full w-full items-center justify-center overflow-hidden rounded-full bg-surface-card">
        {src ? <ImageWithFallback src={src} alt="" className="h-full w-full object-cover" /> : fallback}
      </span>
    </span>
  );
}

/** A Facebook-style post card: Page name, text, link or pictures, and the like / comment / share bar. */
function FacebookPreview({
  name,
  picture,
  text,
  link,
  images,
  video,
  scheduled,
}: {
  name: string;
  picture: string | null;
  text: string;
  link: string;
  images: (string | undefined)[];
  video: string | null;
  scheduled: Date | null;
}) {
  const t = useT();
  const at = whenLabel(scheduled);
  return (
    <Card className="overflow-hidden" data-testid="preview-facebook">
      <div className="h-1" style={{ background: FB_GRADIENT }} />
      <div className="p-4 space-y-3">
        <div className="flex items-center gap-2.5">
          <Avatar src={picture} fallback={<FacebookIcon className="h-6 w-6" />} />
          <div className="min-w-0">
            <p className="truncate text-body-sm font-semibold text-text-primary">{name}</p>
            <p className="text-[0.6875rem] text-text-tertiary flex items-center gap-1">
              {at ? t('Scheduled for {when}', { when: at }) : t('Just now')} · <Icon name="public" className="text-[0.75rem]" />
            </p>
          </div>
          <FacebookIcon className="ml-auto h-5 w-5" />
        </div>
        {text.trim() ? (
          <p className="whitespace-pre-wrap break-words text-body-sm text-text-primary line-clamp-6">{text}</p>
        ) : (
          <p className="text-body-sm italic text-text-tertiary">{t('Your text shows here.')}</p>
        )}
      </div>
      {images.length > 0 && <MediaGrid images={images} />}
      {video !== null && (
        <div className="relative flex aspect-video items-center justify-center bg-black">
          {video ? <video src={video} className="h-full w-full object-contain" muted /> : null}
          <Icon name="play_circle" className="absolute text-[3rem] text-white/90" />
        </div>
      )}
      {link && images.length === 0 && (
        <div className="mx-4 mb-3 rounded-lg border border-border-strong bg-surface-card-subtle p-3">
          <p className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary">{(() => { try { return new URL(link).hostname; } catch { return link; } })()}</p>
          <p className="truncate text-body-sm font-semibold text-text-primary">{link}</p>
        </div>
      )}
      <div className="grid grid-cols-3 border-t border-border-strong text-[0.75rem] font-semibold text-text-secondary">
        {[
          ['thumb_up', t('Like')],
          ['chat_bubble', t('Comment')],
          ['share', t('Share')],
        ].map(([icon, label]) => (
          <span key={icon} className="flex items-center justify-center gap-1.5 py-2">
            <Icon name={icon} className="text-[1rem]" />
            {label}
          </span>
        ))}
      </div>
    </Card>
  );
}

function MediaGrid({ images }: { images: (string | undefined)[] }) {
  const shown = images.slice(0, 4);
  const extra = images.length - shown.length;
  return (
    <div className={cn('grid gap-0.5 bg-black', shown.length === 1 ? 'grid-cols-1' : 'grid-cols-2')}>
      {shown.map((src, i) => (
        <div key={i} className={cn('relative bg-slate-950', shown.length === 1 ? 'aspect-[4/3]' : 'aspect-square', shown.length === 3 && i === 0 && 'col-span-2 aspect-[2/1]')}>
          {src ? <ImageWithFallback src={src} alt="" className="h-full w-full object-cover" /> : <Icon name="image" className="absolute inset-0 m-auto h-fit w-fit text-text-tertiary" />}
          {extra > 0 && i === shown.length - 1 && (
            <span className="absolute inset-0 flex items-center justify-center bg-black/55 font-heading text-[1.5rem] font-bold text-white">+{extra}</span>
          )}
        </div>
      ))}
    </div>
  );
}

/** An Instagram-style post card: square media with carousel dots, the action row and the caption. */
function InstagramPreview({
  username,
  picture,
  text,
  images,
  video,
  scheduled,
}: {
  username: string;
  picture: string | null;
  text: string;
  images: (string | undefined)[];
  video: string | null;
  scheduled: Date | null;
}) {
  const t = useT();
  const at = whenLabel(scheduled);
  return (
    <Card className="overflow-hidden" data-testid="preview-instagram">
      <div className="h-1" style={{ background: IG_GRADIENT }} />
      <div className="flex items-center gap-2.5 p-3">
        <Avatar src={picture} fallback={<InstagramIcon className="h-6 w-6" />} ring={IG_GRADIENT} />
        <div className="min-w-0">
          <p className="truncate text-body-sm font-semibold text-text-primary">{username}</p>
          {at && <p className="text-[0.6875rem] text-text-tertiary">{t('Scheduled for {when}', { when: at })}</p>}
        </div>
        <Icon name="more_horiz" className="ml-auto text-text-secondary" />
      </div>
      <div className="relative aspect-square bg-slate-950">
        {images[0] ? (
          <ImageWithFallback src={images[0]} alt="" className="h-full w-full object-cover" />
        ) : video ? (
          <span className="absolute inset-0 flex flex-col items-center justify-center gap-1 text-white" style={{ background: IG_GRADIENT }}>
            <Icon name="movie" className="text-[3rem]" />
            <span className="text-body-sm font-semibold">{t('Reel')}</span>
          </span>
        ) : images.length ? (
          <Icon name="image" className="absolute inset-0 m-auto h-fit w-fit text-[2.5rem] text-text-tertiary" />
        ) : (
          <span className="absolute inset-0 flex flex-col items-center justify-center gap-2 p-6 text-center text-body-sm text-text-tertiary">
            <Icon name="add_photo_alternate" className="text-[2.5rem]" />
            {t('Instagram needs a picture or video.')}
          </span>
        )}
        {images.length > 1 && (
          <span className="absolute right-2 top-2 rounded-full bg-black/60 px-2 py-0.5 text-[0.6875rem] font-semibold text-white">1/{images.length}</span>
        )}
      </div>
      <div className="space-y-2 p-3">
        <div className="flex items-center gap-3 text-text-primary">
          <Icon name="favorite" className="text-[1.4rem]" />
          <Icon name="chat_bubble" className="text-[1.3rem]" />
          <Icon name="send" className="text-[1.3rem]" />
          {images.length > 1 && (
            <span className="mx-auto flex gap-1" aria-hidden>
              {images.slice(0, 10).map((_, i) => (
                <span key={i} className="h-1.5 w-1.5 rounded-full" style={{ background: i === 0 ? IG_PINK : 'var(--app-border-strong)' }} />
              ))}
            </span>
          )}
          <Icon name="bookmark" className="ml-auto text-[1.3rem]" />
        </div>
        <p className="whitespace-pre-wrap break-words text-body-sm text-text-primary line-clamp-4">
          <span className="font-semibold">{username}</span> {text.trim() ? text : <span className="italic text-text-tertiary">{t('Your caption shows here.')}</span>}
        </p>
      </div>
    </Card>
  );
}
