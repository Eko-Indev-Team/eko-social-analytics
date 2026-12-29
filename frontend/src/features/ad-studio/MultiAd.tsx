import { useRef, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback, Notice } from '@/components/ui/Misc';
import { useToast } from '@/components/ui/Toast';
import { apiAssetUrl } from '@/features/ads-reports/reportFormat';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { AdCopyInput, Draft, ExternalAdsControl, ExtraAd, StudioOptions } from '@/types/adStudio';
import { ExternalControlCard } from './MetaControls';
import { textareaCls } from './StudioBuilder';
import { inr } from './studioUi';

/** Several ads, one budget: Meta delivers the ads of one ad set from that ad set's (or its campaign's) budget. */
export const MAX_ADS = 4;

export function blankAd(options: StudioOptions): AdCopyInput {
  return { headlineLine1: '', primaryText: '', description: '', ctaText: options.ctas[0]?.text ?? '', source: 'custom' };
}

export function adFromExtra(a: ExtraAd): AdCopyInput {
  return { headlineLine1: a.headlineLine1, headlineLine2: a.headlineLine2, primaryText: a.primaryText, description: a.description, ctaText: a.ctaText, source: 'custom' };
}

export const adComplete = (a: AdCopyInput) => a.headlineLine1.trim() !== '' && a.primaryText.trim() !== '' && a.ctaText.trim() !== '';

/** The words of one ad: headline, main text, description and button (the link is shared by every ad). */
export function AdCopyFields({ value, onChange, options, idPrefix }: { value: AdCopyInput; onChange: (next: AdCopyInput) => void; options: StudioOptions; idPrefix: string }) {
  const t = useT();
  const set = (patch: Partial<AdCopyInput>) => onChange({ ...value, ...patch, source: 'custom' });
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Field label={t('Headline')} htmlFor={`${idPrefix}-headline`} required>
        <TextInput id={`${idPrefix}-headline`} value={value.headlineLine1} maxLength={120} onChange={(e) => set({ headlineLine1: e.target.value })} />
      </Field>
      <Field label={t('Button')} htmlFor={`${idPrefix}-cta`} required>
        <Select id={`${idPrefix}-cta`} value={value.ctaText} onChange={(e) => set({ ctaText: e.target.value })} className="w-full">
          {options.ctas.map((c) => (
            <option key={c.text} value={c.text}>
              {c.text}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t('Main text')} htmlFor={`${idPrefix}-primary`} required className="sm:col-span-2">
        <textarea id={`${idPrefix}-primary`} rows={3} maxLength={500} className={textareaCls} value={value.primaryText} onChange={(e) => set({ primaryText: e.target.value })} />
      </Field>
      <Field label={t('Description')} htmlFor={`${idPrefix}-description`} className="sm:col-span-2">
        <TextInput id={`${idPrefix}-description`} value={value.description ?? ''} maxLength={200} onChange={(e) => set({ description: e.target.value })} />
      </Field>
    </div>
  );
}

/** Why new ads cannot be created yet in a campaign made in Ads Manager, and how the Owner allows it. */
export function ExternalControlHelp({ control }: { control: ExternalAdsControl }) {
  const t = useT();
  if (control === 'full') return null;
  return (
    <Notice tone="warning" title={t('New ads need the setting "Campaigns created in Ads Manager" set to Full')} icon="lock">
      <p>
        {control === 'off' ? t('It is Off now.') : t('It is Pause only now.')} {t('Only the workspace Owner can change it.')}
      </p>
      <ol className="list-decimal pl-4 mt-1 space-y-0.5">
        <li>{t('The Owner signs in to NADIA.')}</li>
        <li>{t('In the card "Campaigns created in Ads Manager", choose Full.')}</li>
        <li>{t('Tick "I am the Owner and I approve this setting" and press Save setting.')}</li>
      </ol>
      <p className="mt-1">{t('New ads still start paused, and starting them passes the spending checks.')}</p>
    </Notice>
  );
}

/** The existing ad set the draft adds ads to: its budget (read-only), how many ads share it, and the setting. */
export function ExistingTargetCard({ draft }: { draft: Draft }) {
  const t = useT();
  const target = draft.existingTarget;
  if (!target) return null;
  const kind = target.budgetKind === 'lifetime' ? t('Lifetime budget') : t('Daily budget');
  const level = target.budgetLevel === 'campaign' ? t('Campaign (Advantage campaign budget)') : t('Ad set');
  return (
    <Card className="p-5 space-y-3" data-testid="existing-target-card">
      <CardHeader
        title={t('Adds to an existing campaign')}
        subtitle={t('The campaign and the ad set are not changed. The new ads use the ad set’s budget.')}
        icon={<Icon name="playlist_add" className="text-[1.25rem]" />}
      />
      <div className="rounded-lg border border-border-subtle bg-surface-card-subtle p-3 space-y-1">
        <p className="text-label-md font-semibold text-text-primary">{target.campaignName ?? target.campaignId}</p>
        <p className="text-body-sm text-text-secondary flex items-center gap-1">
          <Icon name="subdirectory_arrow_right" className="text-[1rem]" />
          {target.adSetName ?? target.adSetId}
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <p className="text-[0.75rem] text-text-tertiary">{kind}</p>
          <p className="text-[1.25rem] font-bold text-text-primary">{inr(target.budgetAmount)}</p>
          <p className="text-[0.6875rem] text-text-tertiary">{level}</p>
        </div>
        <div>
          <p className="text-[0.75rem] text-text-tertiary">{t('Shared budget')}</p>
          <p className="text-[1.25rem] font-bold text-primary" data-testid="shared-budget">
            {t('These ads share {amount}/day', { amount: inr(target.sharedDailyBudget) })}
          </p>
        </div>
        <div>
          <p className="text-[0.75rem] text-text-tertiary">{t('Ads in the ad set')}</p>
          <p className="text-[1.25rem] font-bold text-text-primary">
            {target.activeAds} + {target.newAds} = {target.adsAfter}
          </p>
          <p className="text-[0.6875rem] text-text-tertiary">{t('running now + new')}</p>
        </div>
      </div>
      {target.overRecommended && (
        <Notice tone="warning" title={t('More than {max} ads would share this budget', { max: target.recommendedMax })}>
          {t('Each ad gets less money to learn. Pause an older ad, or add fewer.')}
        </Notice>
      )}
      <ExternalControlHelp control={target.externalAdsControl} />
    </Card>
  );
}

function ExtraAdPicture({ draft, ad, options, canEdit }: { draft: Draft; ad: ExtraAd; options: StudioOptions; canEdit: boolean }) {
  const t = useT();
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const caps = options.capabilities;
  const onError = (e: Error) => toast({ tone: 'error', title: t('Could not save the picture'), description: e.message });
  const upload = useMutation((file: File) => adStudioService.uploadAdImage(draft.id, ad.position, file), { invalidate: ['ads:studio:'], onError });
  const remove = useMutation(() => adStudioService.removeAdImage(draft.id, ad.position), { invalidate: ['ads:studio:'], onError });
  const onFile = (file: File | undefined) => {
    if (!file) return;
    if (!caps.acceptedImageTypes.includes(file.type)) return onError(new Error(t('Use a JPEG, PNG or WebP picture.')));
    if (file.size > caps.maxImageBytes) return onError(new Error(t('The picture is too large (max {mb} MB).', { mb: Math.round(caps.maxImageBytes / 1048576) })));
    void upload.mutate(file);
  };
  return (
    <div className="space-y-2">
      {ad.hasImage && ad.imageUrl ? (
        <ImageWithFallback src={apiAssetUrl(ad.imageUrl) ?? undefined} alt={t('Picture of ad {n}', { n: ad.position })} className="w-full h-32 rounded-lg object-contain bg-surface-card-subtle" />
      ) : (
        <div className="h-32 rounded-lg border border-dashed border-border-strong flex flex-col items-center justify-center text-text-tertiary gap-1 text-center px-2">
          <Icon name="image" className="text-[1.5rem]" />
          <span className="text-[0.75rem]">{t('Uses the picture of ad 1')}</span>
        </div>
      )}
      {canEdit && (
        <div className="flex flex-wrap gap-1.5">
          <input
            ref={input}
            type="file"
            accept={caps.acceptedImageTypes.join(',')}
            className="sr-only"
            aria-label={t('Choose a picture for ad {n}', { n: ad.position })}
            onChange={(e) => onFile(e.target.files?.[0])}
          />
          <Button size="xs" icon="upload" loading={upload.isPending} disabled={!caps.imageUpload} onClick={() => input.current?.click()}>
            {ad.hasImage ? t('Replace picture') : t('Upload picture')}
          </Button>
          {ad.hasImage && (
            <Button size="xs" variant="ghost" icon="delete" loading={remove.isPending} onClick={() => void remove.mutate()}>
              {t('Remove')}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

/** Ads 2–4 of a draft: their words and pictures, and (while it is a dry run) adding, changing or removing them. */
export function ExtraAdsCard({ draft, options }: { draft: Draft; options: StudioOptions }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const extras = draft.extraAds ?? [];
  const maxAds = draft.maxAds ?? MAX_ADS;
  const canEdit = can('write') && draft.mode === 'dry_run' && !draft.workspaceDemo;
  const [editing, setEditing] = useState<AdCopyInput[] | null>(null);
  const save = useMutation((ads: AdCopyInput[]) => adStudioService.setExtraAds(draft.id, ads), {
    invalidate: ['ads:studio:'],
    onSuccess: () => {
      setEditing(null);
      toast({ tone: 'success', title: t('Ads saved') });
    },
    onError: (e) => toast({ tone: 'error', title: t('Could not save the ads'), description: e.message }),
  });
  if (extras.length === 0 && !canEdit) return null;
  const total = 1 + (editing ? editing.length : extras.length);
  return (
    <Card className="p-5 space-y-3" data-testid="extra-ads-card">
      <CardHeader
        title={t('Ads in this ad set')}
        subtitle={t('Up to {max} ads share one budget. The link and URL parameters are the same for every ad.', { max: maxAds })}
        titleAddon={<Badge tone="completed">{t('{count} of {max}', { count: total, max: maxAds })}</Badge>}
        actions={
          canEdit && !editing ? (
            <Button size="xs" icon="edit" onClick={() => setEditing(extras.map(adFromExtra))}>
              {extras.length ? t('Change ads 2–4') : t('Add more ads')}
            </Button>
          ) : undefined
        }
      />
      <div className="flex items-center gap-2 rounded-lg bg-surface-card-subtle px-3 py-2">
        <Badge tone="active">{t('Ad {n}', { n: 1 })}</Badge>
        <span className="text-body-sm text-text-primary truncate">{draft.copy.headline}</span>
      </div>
      {editing ? (
        <div className="space-y-3">
          {editing.map((ad, i) => (
            <div key={i} className="rounded-lg border border-border-subtle p-3 space-y-2">
              <div className="flex items-center justify-between">
                <Badge tone="active">{t('Ad {n}', { n: i + 2 })}</Badge>
                <Button size="xs" variant="ghost" icon="close" onClick={() => setEditing(editing.filter((_, j) => j !== i))}>
                  {t('Remove')}
                </Button>
              </div>
              <AdCopyFields value={ad} options={options} idPrefix={`extra-ad-${i + 2}`} onChange={(next) => setEditing(editing.map((a, j) => (j === i ? next : a)))} />
            </div>
          ))}
          <div className="flex flex-wrap gap-2">
            {editing.length < maxAds - 1 && (
              <Button size="xs" icon="add" onClick={() => setEditing([...editing, blankAd(options)])}>
                {t('Add an ad')}
              </Button>
            )}
            <Button size="xs" variant="primary" icon="save" loading={save.isPending} disabled={save.isPending || !editing.every(adComplete)} onClick={() => void save.mutate(editing)}>
              {t('Save ads')}
            </Button>
            <Button size="xs" variant="ghost" onClick={() => setEditing(null)}>
              {t('Cancel')}
            </Button>
          </div>
        </div>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {extras.map((ad) => (
            <div key={ad.position} className="rounded-lg border border-border-subtle p-3 space-y-2" data-testid={`extra-ad-${ad.position}`}>
              <div className="flex items-center justify-between gap-2">
                <Badge tone="active">{t('Ad {n}', { n: ad.position })}</Badge>
                {ad.adId && <span className="font-mono-code text-[0.6875rem] text-text-tertiary truncate">{ad.adId}</span>}
              </div>
              <ExtraAdPicture draft={draft} ad={ad} options={options} canEdit={canEdit} />
              <p className="text-label-md font-semibold text-text-primary">{ad.headline}</p>
              <p className="text-body-sm text-text-secondary line-clamp-3">{ad.primaryText}</p>
              <Badge tone="completed">{ad.ctaText}</Badge>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

/** The Owner's setting, shown where new ads in a campaign made in Ads Manager are prepared (only when it is not Full). */
export function ExternalControlWhenNeeded({ control, options }: { control: ExternalAdsControl; options: StudioOptions }) {
  if (control === 'full') return null;
  return (
    <div className="space-y-3" data-testid="external-control-needed">
      <ExternalControlHelp control={control} />
      <ExternalControlCard options={options} />
    </div>
  );
}
