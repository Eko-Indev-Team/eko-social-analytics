import { useId, useRef, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Field, SegmentedControl, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback, Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { useToast } from '@/components/ui/Toast';
import { apiAssetUrl } from '@/features/ads-reports/reportFormat';
import { FirstCommentControl, firstCommentBody, RepeatControl } from '@/features/calendar/RepeatFields';
import { emptyRepeat, repeatProblems, toRule, type RepeatDraft } from '@/features/calendar/repeat';
import { ComplianceNotice, useComplianceCheck } from '@/features/compliance/ComplianceFindings';
import { localToIsoWithOffset } from '@/features/instagram/PublishComposer';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import { DEFAULT_FIRST_COMMENT, postCalendarService } from '@/services/postCalendar';
import {
  FACEBOOK_IMAGE_MAX_BYTES,
  FACEBOOK_MESSAGE_MAX,
  FACEBOOK_PHOTOS_MAX,
  FACEBOOK_VIDEO_MAX_BYTES,
  FACEBOOK_SCHEDULE_MAX_DAYS,
  FACEBOOK_SCHEDULE_MIN_MINUTES,
  facebookService,
} from '@/services/facebook';
import type { FacebookAsset, FacebookPage, FacebookPostInput, FacebookStatus, FacebookVideoAsset } from '@/types/facebook';
import type { FirstCommentInput } from '@/types/postCalendar';
import { FB_BLUE, fbMix, refreshOnPageStateError } from './facebookMeta';

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

const pad = (n: number) => String(n).padStart(2, '0');
const toLocalInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
const URL_RE = /^https?:\/\/[^\s/$.?#][^\s]*\.[^\s]+$/i;
/** The server stores post pictures as JPEG (PUT /facebook/assets). */
const IMAGE_TYPES = ['image/jpeg'];
/** Facebook video posts: MP4 / MOV (the server checks the file itself). */
const VIDEO_TYPES = ['video/mp4', 'video/quicktime'];
const MAX_TITLE = 255;

/**
 * Text, optional link, pictures (1, or 2–10 as one multi-photo post) or a video, optional schedule and repeat, and the
 * website link as the first comment, for a post on the connected Page (facebook:publish).
 */
export function FacebookPostComposer({ page, status }: { page: FacebookPage; status?: FacebookStatus }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const ids = useId();
  const fileInput = useRef<HTMLInputElement>(null);
  const videoInput = useRef<HTMLInputElement>(null);
  const thumbInput = useRef<HTMLInputElement>(null);

  const [message, setMessage] = useState('');
  const compliance = useComplianceCheck(message, 'post'); // compliance_guard inline check
  const [link, setLink] = useState('');
  const [media, setMedia] = useState<'photos' | 'video'>('photos');
  const [assets, setAssets] = useState<FacebookAsset[]>([]);
  const [video, setVideo] = useState<(FacebookVideoAsset & { name: string }) | null>(null);
  const [thumb, setThumb] = useState<FacebookAsset | null>(null);
  const [title, setTitle] = useState('');
  const [repeat, setRepeat] = useState<RepeatDraft>(emptyRepeat);
  const [firstComment, setFirstComment] = useState<FirstCommentInput>({ enabled: true, text: DEFAULT_FIRST_COMMENT });
  const [when, setWhen] = useState<'now' | 'schedule'>('now');
  const [scheduledLocal, setScheduledLocal] = useState('');
  const [errors, setErrors] = useState<string[]>([]);
  const [serverError, setServerError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [confirm, setConfirm] = useState(false);

  const permitted = can('facebook:publish') && status?.canPublish !== false;
  const enabled = permitted && page.status === 'connected';

  const onFile = async (file: File | undefined, target: 'photo' | 'thumb' = 'photo') => {
    if (fileInput.current) fileInput.current.value = '';
    if (thumbInput.current) thumbInput.current.value = '';
    if (!file) return;
    setServerError(null);
    if (!IMAGE_TYPES.includes(file.type)) return setServerError(t('Upload a JPEG picture.'));
    if (file.size > FACEBOOK_IMAGE_MAX_BYTES)
      return setServerError(
        t('The picture is too large (max {mb} MB).', {
          mb: Math.round(FACEBOOK_IMAGE_MAX_BYTES / 1048576),
        }),
      );
    setUploading(true);
    try {
      const uploaded = await facebookService.uploadImage(file);
      if (target === 'thumb') setThumb(uploaded);
      else setAssets((prev) => [...prev, uploaded].slice(0, FACEBOOK_PHOTOS_MAX));
    } catch (e) {
      setServerError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  };

  const onVideo = async (file: File | undefined) => {
    if (videoInput.current) videoInput.current.value = '';
    if (!file) return;
    setServerError(null);
    if (!VIDEO_TYPES.includes(file.type)) return setServerError(t('Upload an MP4 or MOV video.'));
    if (file.size > FACEBOOK_VIDEO_MAX_BYTES)
      return setServerError(t('The video is too large (max {mb} MB).', { mb: Math.round(FACEBOOK_VIDEO_MAX_BYTES / 1048576) }));
    setUploading(true);
    try {
      setVideo({ ...(await facebookService.uploadVideo(file)), name: file.name });
    } catch (e) {
      setServerError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  };

  const hasMedia = media === 'photos' ? assets.length > 0 : !!video;
  const repeating = when === 'schedule' && repeat.frequency !== 'off';

  const validate = (): string[] => {
    const out: string[] = [];
    if (!message.trim() && !link.trim() && !hasMedia) out.push(t('Write some text, or add a link or a picture.'));
    if (message.length > FACEBOOK_MESSAGE_MAX)
      out.push(
        t('The text is too long (max {max} characters).', {
          max: FACEBOOK_MESSAGE_MAX.toLocaleString('en-US'),
        }),
      );
    if (link.trim() && !URL_RE.test(link.trim())) out.push(t('The link must be a full web address starting with https://'));
    if (link.trim() && hasMedia) out.push(t('Add a link or a picture, not both. Facebook shows only one of them.'));
    if (media === 'video' && title.length > MAX_TITLE) out.push(t('The video title is too long (max {max} characters).', { max: MAX_TITLE }));
    if (repeating && media === 'video' && video) out.push(t('A video cannot repeat. Schedule it once.'));
    if (when === 'schedule') {
      const at = scheduledLocal ? new Date(scheduledLocal).getTime() : NaN;
      if (Number.isNaN(at)) out.push(t('Choose a date and time.'));
      else if (at < Date.now() + FACEBOOK_SCHEDULE_MIN_MINUTES * 60_000)
        out.push(
          t('Choose a time at least {min} minutes from now.', {
            min: FACEBOOK_SCHEDULE_MIN_MINUTES,
          }),
        );
      else if (at > Date.now() + FACEBOOK_SCHEDULE_MAX_DAYS * 86_400_000)
        out.push(
          t('Posts can be scheduled at most {days} days ahead.', {
            days: FACEBOOK_SCHEDULE_MAX_DAYS,
          }),
        );
      if (!Number.isNaN(at)) out.push(...repeatProblems(repeat, new Date(at)).map((p) => t(p)));
    }
    return out;
  };

  const buildBody = (): FacebookPostInput => ({
    ...(message.trim() ? { message: message.trim() } : {}),
    ...(link.trim() ? { link: link.trim() } : {}),
    ...(media === 'photos' && assets.length === 1 ? { imageAssetId: assets[0].id } : {}),
    ...(media === 'photos' && assets.length > 1 ? { photoAssetIds: assets.map((a) => a.id) } : {}),
    ...(media === 'video' && video ? { videoAssetId: video.id, ...(thumb ? { thumbnailAssetId: thumb.id } : {}), ...(title.trim() ? { title: title.trim() } : {}) } : {}),
    ...(when === 'schedule' ? { scheduledAt: localToIsoWithOffset(scheduledLocal) } : {}),
    firstComment: firstCommentBody(firstComment),
  });

  const reset = () => {
    setMessage('');
    setLink('');
    setAssets([]);
    setVideo(null);
    setThumb(null);
    setTitle('');
    setRepeat(emptyRepeat());
    setWhen('now');
    setScheduledLocal('');
    setErrors([]);
  };

  const create = useMutation((body: FacebookPostInput) => facebookService.createPost(page.id, body), {
    invalidate: ['facebook:posts', 'facebook:summary', 'calendar'],
    onSuccess: (p) => {
      setConfirm(false);
      reset();
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: p.status === 'scheduled' ? t('Post scheduled') : t('Post published on Facebook'),
        description: isDemoMode ? t('Saved in the sample data only. Nothing was posted to Facebook.') : undefined,
      });
      if (p.firstCommentWarning) toast({ tone: 'warning', title: t('The website link was not added'), description: p.firstCommentWarning });
    },
    onError: (e) => {
      setConfirm(false);
      refreshOnPageStateError(e);
      setServerError(e.message);
    },
  });

  const createSeries = useMutation(
    (body: FacebookPostInput & { scheduledAt: string }) => {
      const { firstComment: fc, ...facebook } = body;
      return postCalendarService.createSeries({ platform: 'facebook', pageId: page.id, facebook, repeat: toRule(repeat)!, firstComment: fc });
    },
    {
      invalidate: ['facebook:posts', 'calendar'],
      onSuccess: (series) => {
        reset();
        toast({ tone: 'success', title: t('Repeating post scheduled'), description: t('{n} posts are on the calendar.', { n: series.items.length }) });
        if (series.firstCommentWarning) toast({ tone: 'warning', title: t('The website link was not added'), description: series.firstCommentWarning });
      },
      onError: (e) => {
        refreshOnPageStateError(e);
        setServerError(e.message);
      },
    },
  );

  const submit = () => {
    setServerError(null);
    const found = validate();
    setErrors(found);
    if (found.length) return;
    if (when === 'now') setConfirm(true);
    else if (repeating) void createSeries.mutate(buildBody() as FacebookPostInput & { scheduledAt: string });
    else void create.mutate(buildBody());
  };

  const now = new Date();
  const minLocal = toLocalInput(new Date(now.getTime() + (FACEBOOK_SCHEDULE_MIN_MINUTES + 1) * 60_000));
  const maxLocal = toLocalInput(new Date(now.getTime() + FACEBOOK_SCHEDULE_MAX_DAYS * 86_400_000));
  const previewOf = (a: FacebookAsset | null): string | undefined => (a?.previewUrl ? (a.previewUrl.startsWith('blob:') ? a.previewUrl : apiAssetUrl(a.previewUrl) ?? undefined) : undefined);
  const scheduledAt = when === 'schedule' && scheduledLocal ? new Date(scheduledLocal) : null;

  return (
    <Card className="p-5 space-y-4 relative overflow-hidden">
      <span
        aria-hidden
        className="pointer-events-none absolute inset-x-0 top-0 h-[3px]"
        style={{
          background: `linear-gradient(90deg, ${fbMix(70, 'transparent')}, transparent)`,
        }}
      />
      <CardHeader title={t('New post')} subtitle={t('Posts go live on {name}. Check everything before you publish.', { name: page.name })} />
      {!permitted && (
        <Notice tone="warning" title={t('You cannot post right now')}>
          {t('Only an Editor, Admin or Owner can post on the Facebook Page.')}
        </Notice>
      )}
      {permitted && page.status !== 'connected' && (
        <Notice tone="warning" title={t('You cannot post right now')}>
          {t('The Page needs to be fully connected before you can post.')}
        </Notice>
      )}
      <fieldset disabled={!enabled} className="space-y-4 min-w-0 disabled:opacity-60">
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
          <Field
            label={t('Text')}
            htmlFor={`${ids}-msg`}
            hint={
              <span className={cn(message.length > FACEBOOK_MESSAGE_MAX && 'text-error')}>
                {t('{n} characters', {
                  n: message.length.toLocaleString('en-US'),
                })}
              </span>
            }
          >
            <textarea
              id={`${ids}-msg`}
              rows={8}
              className={textareaCls}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder={t('What do you want to tell people? Hindi and English both work.')}
            />
            <ComplianceNotice result={compliance} className="mt-2" />
          </Field>

          <div className="space-y-4 min-w-0">
            <Field label={t('Link (optional)')} htmlFor={`${ids}-link`}>
              <TextInput id={`${ids}-link`} type="url" inputMode="url" placeholder="https://…" value={link} onChange={(e) => setLink(e.target.value)} />
            </Field>
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <span className="text-label-sm text-text-primary font-semibold">{media === 'photos' ? t('Picture (optional)') : t('Video')}</span>
                <SegmentedControl
                  size="xs"
                  ariaLabel={t('Media')}
                  value={media}
                  onChange={(m) => {
                    setMedia(m);
                    setServerError(null);
                  }}
                  options={[
                    { value: 'photos', label: t('Pictures') },
                    { value: 'video', label: t('Video') },
                  ]}
                />
              </div>
              <input
                ref={fileInput}
                type="file"
                accept="image/jpeg"
                className="sr-only"
                aria-label={t('Choose a picture')}
                onChange={(e) => void onFile(e.target.files?.[0])}
              />
              {media === 'photos' && (
                <>
                  {assets.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 p-2 rounded-lg border border-border-strong bg-surface-card-subtle">
                      {assets.map((a, i) => (
                        <div key={a.id} className="relative w-14 h-14 rounded-md overflow-hidden shrink-0 bg-slate-950 flex items-center justify-center group shadow-sm">
                          {previewOf(a) ? (
                            <ImageWithFallback src={previewOf(a)} alt={t('Picture {n}', { n: i + 1 })} className="w-full h-full object-cover transition-transform duration-200 group-hover:scale-110" />
                          ) : (
                            <Icon name="image" className="text-text-tertiary" />
                          )}
                          <button
                            type="button"
                            aria-label={assets.length === 1 ? t('Remove picture') : t('Remove picture {n}', { n: i + 1 })}
                            onClick={() => setAssets((prev) => prev.filter((x) => x.id !== a.id))}
                            className="absolute top-0.5 right-0.5 w-5 h-5 rounded-full bg-black/60 text-white flex items-center justify-center opacity-80 hover:opacity-100"
                          >
                            <Icon name="close" className="text-[0.75rem]" />
                          </button>
                        </div>
                      ))}
                      <span className="text-body-sm text-text-secondary flex-1 min-w-[6rem]">
                        {assets.length === 1 ? t('Picture added') : t('{n} pictures: one post with several photos', { n: assets.length })}
                      </span>
                    </div>
                  )}
                  {assets.length < FACEBOOK_PHOTOS_MAX && (
                    <div>
                      <Button size="sm" icon="upload" loading={uploading} onClick={() => fileInput.current?.click()}>
                        {assets.length ? t('Add another picture') : t('Upload picture')}
                      </Button>
                      <p className="text-[0.6875rem] text-text-tertiary mt-1">
                        {t('JPEG, up to {mb} MB.', {
                          mb: Math.round(FACEBOOK_IMAGE_MAX_BYTES / 1048576),
                        })}{' '}
                        {t('Add up to {max} for one post with several photos.', { max: FACEBOOK_PHOTOS_MAX })}
                      </p>
                    </div>
                  )}
                </>
              )}
              {media === 'video' && (
                <div className="space-y-2">
                  <input
                    ref={videoInput}
                    type="file"
                    accept="video/mp4,video/quicktime"
                    className="sr-only"
                    aria-label={t('Choose a video')}
                    onChange={(e) => void onVideo(e.target.files?.[0])}
                  />
                  <input ref={thumbInput} type="file" accept="image/jpeg" className="sr-only" aria-label={t('Choose a thumbnail')} onChange={(e) => void onFile(e.target.files?.[0], 'thumb')} />
                  {video ? (
                    <div className="flex items-center gap-3 p-2 rounded-lg border border-border-strong bg-surface-card-subtle">
                      <div className="w-12 h-12 rounded-md overflow-hidden shrink-0 flex items-center justify-center text-white shadow-sm" style={{ background: `linear-gradient(135deg, ${FB_BLUE}, ${fbMix(40, '#0f172a')})` }}>
                        {thumb && previewOf(thumb) ? <ImageWithFallback src={previewOf(thumb)} alt={t('Thumbnail')} className="w-full h-full object-cover" /> : <Icon name="play_circle" className="text-[1.5rem]" />}
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="text-body-sm text-text-primary truncate">{video.name}</p>
                        <p className="text-[0.6875rem] text-text-tertiary">{t('{mb} MB video added', { mb: (video.byteSize / 1048576).toFixed(1) })}</p>
                      </div>
                      <Button size="icon" variant="ghost" icon="close" aria-label={t('Remove video')} onClick={() => setVideo(null)} />
                    </div>
                  ) : (
                    <div>
                      <Button size="sm" icon="movie" loading={uploading} onClick={() => videoInput.current?.click()}>
                        {t('Upload video')}
                      </Button>
                      <p className="text-[0.6875rem] text-text-tertiary mt-1">{t('MP4 or MOV, up to {mb} MB.', { mb: Math.round(FACEBOOK_VIDEO_MAX_BYTES / 1048576) })}</p>
                    </div>
                  )}
                  {video && (
                    <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto] items-end">
                      <Field label={t('Video title (optional)')} htmlFor={`${ids}-title`}>
                        <TextInput id={`${ids}-title`} maxLength={MAX_TITLE} value={title} onChange={(e) => setTitle(e.target.value)} />
                      </Field>
                      {thumb ? (
                        <Button size="sm" variant="ghost" icon="hide_image" onClick={() => setThumb(null)}>
                          {t('Remove thumbnail')}
                        </Button>
                      ) : (
                        <Button size="sm" icon="add_photo_alternate" loading={uploading} onClick={() => thumbInput.current?.click()}>
                          {t('Add thumbnail')}
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="space-y-2">
              <span className="text-label-sm text-text-primary font-semibold">{t('When')}</span>
              <div className="flex flex-wrap items-center gap-4">
                <label className="flex items-center gap-2 text-body-sm text-text-primary cursor-pointer">
                  <input type="radio" name={`${ids}-when`} checked={when === 'now'} onChange={() => setWhen('now')} style={{ accentColor: FB_BLUE }} />
                  {t('Publish now')}
                </label>
                <label className="flex items-center gap-2 text-body-sm text-text-primary cursor-pointer">
                  <input
                    type="radio"
                    name={`${ids}-when`}
                    checked={when === 'schedule'}
                    onChange={() => setWhen('schedule')}
                    style={{ accentColor: FB_BLUE }}
                  />
                  {t('Schedule')}
                </label>
                {when === 'schedule' && (
                  <TextInput
                    type="datetime-local"
                    aria-label={t('Date and time')}
                    className="w-auto"
                    min={minLocal}
                    max={maxLocal}
                    value={scheduledLocal}
                    onChange={(e) => setScheduledLocal(e.target.value)}
                  />
                )}
              </div>
              {when === 'schedule' && (
                <p className="text-[0.6875rem] text-text-tertiary">
                  {t('Your local time. From {min} minutes to {days} days ahead.', {
                    min: FACEBOOK_SCHEDULE_MIN_MINUTES,
                    days: FACEBOOK_SCHEDULE_MAX_DAYS,
                  })}
                </p>
              )}
            </div>
            {when === 'schedule' && !(media === 'video' && video) && (
              <RepeatControl value={repeat} onChange={setRepeat} first={scheduledAt && !Number.isNaN(scheduledAt.getTime()) ? scheduledAt : null} windowDays={FACEBOOK_SCHEDULE_MAX_DAYS} accent={FB_BLUE} />
            )}
          </div>
        </div>

        <FirstCommentControl value={firstComment} onChange={setFirstComment} platform="facebook" accent={FB_BLUE} />

        {errors.length > 0 && (
          <ul role="alert" className="space-y-0.5 text-[0.75rem] text-error">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        )}
        {serverError && (
          <p role="alert" className="text-[0.75rem] text-error">
            {serverError}
          </p>
        )}
        <div className="flex justify-end">
          <Button variant="primary" icon={when === 'now' ? 'send' : 'schedule'} loading={(create.isPending && !confirm) || createSeries.isPending} onClick={submit}>
            {when === 'now' ? t('Publish') : repeating ? t('Schedule repeating post') : t('Schedule post')}
          </Button>
        </div>
      </fieldset>

      <Modal
        open={confirm}
        onClose={() => setConfirm(false)}
        icon="send"
        title={t('Publish this post now?')}
        footer={
          <>
            <Button onClick={() => setConfirm(false)}>{t('Cancel')}</Button>
            <Button variant="primary" loading={create.isPending} onClick={() => void create.mutate(buildBody())} data-autofocus>
              {t('Yes, publish')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">
          {isDemoMode ? t('This is sample data: the post is only added to the sample list.') : t('This will post publicly on {name}.', { name: page.name })}
        </p>
      </Modal>
    </Card>
  );
}
