import { useId, useRef, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Field, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback, Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { useToast } from '@/components/ui/Toast';
import { apiAssetUrl } from '@/features/ads-reports/reportFormat';
import { ComplianceNotice, useComplianceCheck } from '@/features/compliance/ComplianceFindings';
import { localToIsoWithOffset } from '@/features/instagram/PublishComposer';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import {
  FACEBOOK_IMAGE_MAX_BYTES,
  FACEBOOK_MESSAGE_MAX,
  FACEBOOK_SCHEDULE_MAX_DAYS,
  FACEBOOK_SCHEDULE_MIN_MINUTES,
  facebookService,
} from '@/services/facebook';
import type { FacebookAsset, FacebookPage, FacebookPostInput, FacebookStatus } from '@/types/facebook';
import { FB_BLUE, fbMix, refreshOnPageStateError } from './facebookMeta';

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

const pad = (n: number) => String(n).padStart(2, '0');
const toLocalInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
const URL_RE = /^https?:\/\/[^\s/$.?#][^\s]*\.[^\s]+$/i;
/** The server stores post pictures as JPEG (PUT /facebook/assets). */
const IMAGE_TYPES = ['image/jpeg'];

/** Text, optional link, optional picture and optional schedule for a post on the connected Page (facebook:publish). */
export function FacebookPostComposer({ page, status }: { page: FacebookPage; status?: FacebookStatus }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const ids = useId();
  const fileInput = useRef<HTMLInputElement>(null);

  const [message, setMessage] = useState('');
  const compliance = useComplianceCheck(message, 'post'); // compliance_guard inline check
  const [link, setLink] = useState('');
  const [asset, setAsset] = useState<FacebookAsset | null>(null);
  const [when, setWhen] = useState<'now' | 'schedule'>('now');
  const [scheduledLocal, setScheduledLocal] = useState('');
  const [errors, setErrors] = useState<string[]>([]);
  const [serverError, setServerError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [confirm, setConfirm] = useState(false);

  const permitted = can('facebook:publish') && status?.canPublish !== false;
  const enabled = permitted && page.status === 'connected';

  const onFile = async (file: File | undefined) => {
    if (fileInput.current) fileInput.current.value = '';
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
      setAsset(await facebookService.uploadImage(file));
    } catch (e) {
      setServerError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  };

  const validate = (): string[] => {
    const out: string[] = [];
    if (!message.trim() && !link.trim() && !asset) out.push(t('Write some text, or add a link or a picture.'));
    if (message.length > FACEBOOK_MESSAGE_MAX)
      out.push(
        t('The text is too long (max {max} characters).', {
          max: FACEBOOK_MESSAGE_MAX.toLocaleString('en-US'),
        }),
      );
    if (link.trim() && !URL_RE.test(link.trim())) out.push(t('The link must be a full web address starting with https://'));
    if (link.trim() && asset) out.push(t('Add a link or a picture, not both. Facebook shows only one of them.'));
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
    }
    return out;
  };

  const buildBody = (): FacebookPostInput => ({
    ...(message.trim() ? { message: message.trim() } : {}),
    ...(link.trim() ? { link: link.trim() } : {}),
    ...(asset ? { imageAssetId: asset.id } : {}),
    ...(when === 'schedule' ? { scheduledAt: localToIsoWithOffset(scheduledLocal) } : {}),
  });

  const reset = () => {
    setMessage('');
    setLink('');
    setAsset(null);
    setWhen('now');
    setScheduledLocal('');
    setErrors([]);
  };

  const create = useMutation((body: FacebookPostInput) => facebookService.createPost(page.id, body), {
    invalidate: ['facebook:posts', 'facebook:summary'],
    onSuccess: (p) => {
      setConfirm(false);
      reset();
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: p.status === 'scheduled' ? t('Post scheduled') : t('Post published on Facebook'),
        description: isDemoMode ? t('Saved in the sample data only. Nothing was posted to Facebook.') : undefined,
      });
    },
    onError: (e) => {
      setConfirm(false);
      refreshOnPageStateError(e);
      setServerError(e.message);
    },
  });

  const submit = () => {
    setServerError(null);
    const found = validate();
    setErrors(found);
    if (found.length) return;
    if (when === 'now') setConfirm(true);
    else void create.mutate(buildBody());
  };

  const now = new Date();
  const minLocal = toLocalInput(new Date(now.getTime() + (FACEBOOK_SCHEDULE_MIN_MINUTES + 1) * 60_000));
  const maxLocal = toLocalInput(new Date(now.getTime() + FACEBOOK_SCHEDULE_MAX_DAYS * 86_400_000));
  const preview = asset?.previewUrl ? (asset.previewUrl.startsWith('blob:') ? asset.previewUrl : apiAssetUrl(asset.previewUrl)) : undefined;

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
            <div className="flex flex-col gap-1">
              <span className="text-label-sm text-text-primary font-semibold">{t('Picture (optional)')}</span>
              <input
                ref={fileInput}
                type="file"
                accept="image/jpeg"
                className="sr-only"
                aria-label={t('Choose a picture')}
                onChange={(e) => void onFile(e.target.files?.[0])}
              />
              {asset ? (
                <div className="flex items-center gap-3 p-2 rounded-lg border border-border-strong bg-surface-card-subtle">
                  <div className="w-12 h-12 rounded-md overflow-hidden shrink-0 bg-slate-950 flex items-center justify-center">
                    {preview ? (
                      <ImageWithFallback src={preview} alt={t('Picture')} className="w-full h-full object-cover" />
                    ) : (
                      <Icon name="image" className="text-text-tertiary" />
                    )}
                  </div>
                  <span className="text-body-sm text-text-secondary flex-1">{t('Picture added')}</span>
                  <Button size="icon" variant="ghost" icon="close" aria-label={t('Remove picture')} onClick={() => setAsset(null)} />
                </div>
              ) : (
                <div>
                  <Button size="sm" icon="upload" loading={uploading} onClick={() => fileInput.current?.click()}>
                    {t('Upload picture')}
                  </Button>
                  <p className="text-[0.6875rem] text-text-tertiary mt-1">
                    {t('JPEG, up to {mb} MB.', {
                      mb: Math.round(FACEBOOK_IMAGE_MAX_BYTES / 1048576),
                    })}
                  </p>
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
          </div>
        </div>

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
          <Button variant="primary" icon={when === 'now' ? 'send' : 'schedule'} loading={create.isPending && !confirm} onClick={submit}>
            {when === 'now' ? t('Publish') : t('Schedule post')}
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
