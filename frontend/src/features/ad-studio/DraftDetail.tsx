import { useRef, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Field, Select } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback, Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { PlatformBadge } from '@/components/ui/Platform';
import { ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { apiAssetUrl } from '@/features/ads-reports/reportFormat';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import { adStudioService, newIdempotencyKey } from '@/services/adStudio';
import type { Draft, StudioOptions } from '@/types/adStudio';
import { CampaignChangeControls, CopyOnMetaControl, LiveEditControls, ComplianceCard, DeliveryControls, ExternalControlCard, OperationPanel, SpendingLimitCard } from './MetaControls';
import { ExistingTargetCard, ExtraAdsCard } from './MultiAd';
import { CopySourceBadge, DraftStatusBadges, inr } from './studioUi';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col sm:flex-row sm:gap-4 py-1.5 border-b border-border-subtle last:border-b-0">
      <dt className="text-[0.75rem] text-text-tertiary sm:w-44 shrink-0">{label}</dt>
      <dd className="text-body-sm text-text-primary min-w-0 break-words">{children}</dd>
    </div>
  );
}

function PayloadSummary({ draft }: { draft: Draft }) {
  const t = useT();
  const [showJson, setShowJson] = useState(false);
  const p = draft.payload;
  const linkData = ((p.ad_creative.object_story_spec as Record<string, unknown> | undefined)?.link_data ?? {}) as Record<string, unknown>;
  const adSet = (p.ad_set ?? {}) as Record<string, unknown>;
  const campaign = p.campaign ?? {};
  const target = draft.existingTarget;
  return (
    <Card className="p-5 space-y-3">
      <CardHeader
        title={draft.mode === 'dry_run' ? t('What would be sent to Meta') : t('What was sent to Meta')}
        subtitle={
          target
            ? t('Picture → Creative → Ad, in the existing ad set. The campaign and the ad set are not changed. New ads are created paused.')
            : t('Campaign → Ad set → Picture → Creative → Ad. Everything is created paused.')
        }
        actions={
          <Button size="xs" variant="ghost" icon="data_object" onClick={() => setShowJson((s) => !s)} aria-expanded={showJson}>
            {showJson ? t('Hide exact requests') : t('Show exact requests')}
          </Button>
        }
      />
      <dl>
        {target ? (
          <>
            <Row label={t('Adds to')}>
              {target.campaignName ?? target.campaignId} → {target.adSetName ?? target.adSetId}
            </Row>
            <Row label={t('Shared budget')}>
              <span data-testid="draft-shared-budget">{t('These ads share {amount}/day', { amount: inr(target.sharedDailyBudget) })}</span>
            </Row>
            <Row label={t('Ads in this draft')}>{draft.adCount ?? 1}</Row>
            <Row label={t('Optimised for')}>{target.optimizationGoal ?? '-'}</Row>
          </>
        ) : (
          <Row label={t('Campaign')}>
            {String(campaign.name ?? '')} · {String(campaign.objective ?? '')} · <Badge tone="paused">{String(campaign.status ?? 'PAUSED')}</Badge>
          </Row>
        )}
        {target ? null : p.review.budget_type === 'lifetime' ? (
          <Row label={t('Lifetime budget')}>
            {t('{total} in total (about {daily} a day)', { total: inr(Number(p.review.lifetime_budget ?? 0)), daily: inr(draft.dailyBudget) })}
          </Row>
        ) : (
          <Row label={t('Daily budget')}>{inr(draft.dailyBudget)}</Row>
        )}
        <Row label={t('Budget set on')}>
          <span data-testid="draft-budget-level">
            {(target ? target.budgetLevel : p.review.budget_level) === 'campaign' ? t('Campaign (Advantage campaign budget)') : t('Ad set')}
          </span>
        </Row>
        {!target && (
          <>
        <Row label={t('Schedule')}>
          <span data-testid="draft-schedule">
            {p.review.start_time || p.review.end_time
              ? `${p.review.start_time ? new Date(p.review.start_time).toLocaleString() : t('From publishing')} → ${p.review.end_time ? new Date(p.review.end_time).toLocaleString() : t('No end date')}`
              : t('No end date')}
          </span>
        </Row>
        <Row label={t('Bid strategy')}>
          {String(p.review.bid_strategy ?? adSet.bid_strategy ?? 'LOWEST_COST_WITHOUT_CAP')}
          {adSet.bid_amount != null ? ` · ${inr(Number(adSet.bid_amount) / 100)}` : ''}
        </Row>
        <Row label={t('Placements')}>
          {p.review.placements === 'manual'
            ? ['facebook_positions', 'instagram_positions']
                .flatMap((k) => ((p.ad_set as { targeting?: Record<string, unknown> }).targeting?.[k] as string[] | undefined) ?? [])
                .join(', ') || t('Manual placements')
            : t('Advantage+ placements (Meta chooses)')}
        </Row>
        <Row label={t('Optimised for')}>{String(adSet.optimization_goal ?? '-')}</Row>
        <Row label={t('Where')}>
          {draft.targeting.districts.length ? draft.targeting.districts.join(', ') : draft.targeting.states?.length ? t('Whole states') : t('All of India')}
          {` · ${t('{count} map points', { count: draft.targeting.anchors.length })} · ${t('{count} PIN codes', { count: draft.targeting.pincodes.length })}`}
        </Row>
        {(draft.targeting.states?.length ?? 0) > 0 && (
          <Row label={t('States')}>
            {draft.targeting.states!.join(', ')}
            {(draft.targeting.regionStates?.length ?? 0) > 0 && (
              <span className="block text-[0.75rem] text-text-tertiary">{t('Whole state: {names}', { names: draft.targeting.regionStates!.join(', ') })}</span>
            )}
            {Object.entries(draft.targeting.narrowedStates ?? {}).map(([st, ds]) => (
              <span key={st} className="block text-[0.75rem] text-text-tertiary">
                {t('{state}: only {districts}', { state: st, districts: ds.join(', ') })}
              </span>
            ))}
          </Row>
        )}
        <Row label={t('Who')}>
          {draft.targeting.ageMin}-{draft.targeting.ageMax} · {draft.targeting.gender === 'all' ? t('Everyone') : draft.targeting.gender === 'male' ? t('Men') : t('Women')}
        </Row>
          </>
        )}
        <Row label={t('Headline')}>{String(linkData.name ?? draft.headline)}</Row>
        <Row label={t('Button')}>
          {draft.copy.ctaText} ({String((linkData.call_to_action as { type?: string } | undefined)?.type ?? draft.copy.cta)})
        </Row>
        <Row label={t('Runs on')}>
          <PlatformBadge platform={draft.platform} />
        </Row>
        {draft.destination.type === 'lead_form' ? (
          <Row label={t('Where people land')}>
            {t('Meta lead form')}
            {draft.leadForm && (
              <span className="block text-[0.75rem] text-text-tertiary">
                {t('{count} questions', { count: draft.leadForm.questions.length })} · {draft.leadForm.questions.map((q) => q.label).join(' · ')}
                <br />
                {t('Privacy policy: {url}', { url: draft.leadForm.privacyPolicyUrl || '-' })}
              </span>
            )}
          </Row>
        ) : (
          <Row label={t('Link')}>{String(linkData.link ?? draft.destination.url)}</Row>
        )}
        <Row label={t('Picture')}>{p.ad_image?.upload ?? (draft.hasImage ? t('Uploaded') : t('None yet'))}</Row>
        {p.review.call_whatsapp_number && <Row label={t('Call / WhatsApp')}>{p.review.call_whatsapp_number}</Row>}
        {(p.review.unresolved_districts ?? []).length > 0 && <Row label={t('Looked up on publish')}>{p.review.unresolved_districts.join(', ')}</Row>}
        {!target && (
          <Row label={t('Run length')}>
            {t('{days} days', { days: p.review.schedule_days })} <span className="text-text-tertiary">· {p.review.schedule_note}</span>
          </Row>
        )}
      </dl>
      {showJson && (
        <pre className="text-[0.6875rem] leading-relaxed bg-slate-950 border border-border-strong rounded-lg p-3 overflow-auto max-h-96 custom-scrollbar text-slate-200">
          {JSON.stringify(p, null, 2)}
        </pre>
      )}
    </Card>
  );
}

function PictureCard({ draft, options }: { draft: Draft; options: StudioOptions }) {
  const t = useT();
  const { can } = useAuth();
  const input = useRef<HTMLInputElement>(null);
  const caps = options.capabilities;
  const live = draft.mode === 'live';
  const upload = useMutation(adStudioService.uploadImage, { invalidate: ['ads:studio:'] });
  const remove = useMutation(adStudioService.removeImage, { invalidate: ['ads:studio:'] });
  const generate = useMutation(adStudioService.generateImage, { invalidate: ['ads:studio:'] });
  const [localError, setLocalError] = useState<string | null>(null);
  const canEdit = can('write') && !live;

  const onFile = (file: File | undefined) => {
    setLocalError(null);
    if (!file) return;
    if (!caps.acceptedImageTypes.includes(file.type)) return setLocalError(t('Use a JPEG, PNG or WebP picture.'));
    if (file.size > caps.maxImageBytes) return setLocalError(t('The picture is too large (max {mb} MB).', { mb: Math.round(caps.maxImageBytes / 1048576) }));
    void upload.mutate(draft.id, file);
  };

  const src = draft.imageUrl ? (draft.imageUrl.startsWith('blob:') ? draft.imageUrl : apiAssetUrl(draft.imageUrl)) : null;
  return (
    <Card className="p-5 space-y-3">
      <CardHeader title={t('Picture')} subtitle={t('Used as-is: no text is drawn onto it.')} />
      {draft.hasImage && src ? (
        <ImageWithFallback src={src} alt={t('Ad picture')} className="w-full max-h-72 rounded-lg object-contain bg-surface-card-subtle" />
      ) : (
        <div className="h-40 rounded-lg border border-dashed border-border-strong flex flex-col items-center justify-center text-text-tertiary gap-1">
          <Icon name="add_photo_alternate" className="text-[2rem]" />
          <span className="text-body-sm">{t('No picture yet')}</span>
        </div>
      )}
      {canEdit && (
        <div className="flex flex-wrap gap-2">
          <input ref={input} type="file" accept={caps.acceptedImageTypes.join(',')} className="sr-only" aria-label={t('Choose a picture')} onChange={(e) => onFile(e.target.files?.[0])} />
          <Button size="xs" icon="upload" loading={upload.isPending} disabled={!caps.imageUpload} onClick={() => input.current?.click()}>
            {draft.hasImage ? t('Replace picture') : t('Upload picture')}
          </Button>
          {caps.imageGeneration && (
            <Button size="xs" variant="ai" icon="auto_awesome" loading={generate.isPending} onClick={() => void generate.mutate(draft.id)}>
              {t('Make one ({provider})', { provider: caps.imageProvider })}
            </Button>
          )}
          {draft.hasImage && (
            <Button size="xs" variant="ghost" icon="delete" loading={remove.isPending} onClick={() => void remove.mutate(draft.id)}>
              {t('Remove')}
            </Button>
          )}
        </div>
      )}
      {generate.isPending && <p className="text-[0.75rem] text-text-tertiary">{t('Making a picture can take up to a minute.')}</p>}
      {localError && (
        <p className="text-[0.75rem] text-error" role="alert">
          {localError}
        </p>
      )}
      <p className="text-[0.6875rem] text-text-tertiary">{t('JPEG, PNG or WebP, up to {mb} MB.', { mb: Math.round(caps.maxImageBytes / 1048576) })}</p>
    </Card>
  );
}

function PublishCard({ draft, options }: { draft: Draft; options: StudioOptions }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const [confirm, setConfirm] = useState<'publish' | null>(null);
  const publishKey = useRef<string | null>(null);
  const caps = options.capabilities;
  const manage = can('ads:manage');
  const serverAvailable = caps.livePublishMissing.length === 0;
  // An Instagram account's token only places ads on Instagram, so it is no choice for a Facebook-only draft.
  // Ads added to an existing ad set are published with the server token only (the ad set belongs to that account).
  const igAccounts = draft.platform === 'facebook' || draft.existingTarget ? [] : (caps.instagramPublishAccounts ?? []);
  const [publishWith, setPublishWith] = useState<string>(serverAvailable ? 'server' : igAccounts[0]?.id ?? '');
  const withAccount = igAccounts.find((a) => a.id === publishWith);
  const hasChoice = serverAvailable || igAccounts.length > 0;
  const publish = useMutation((id: string, account?: string) => adStudioService.publish(id, account, (publishKey.current ??= newIdempotencyKey())), {
    invalidate: ['ads:studio:'],
    onSuccess: (d) => {
      setConfirm(null);
      publishKey.current = null;
      if (d.status === 'unresolved') toast({ tone: 'warning', title: t('Meta did not confirm the change'), description: d.error ?? undefined });
      else toast(d.status === 'failed' ? { tone: 'error', title: t('Publishing failed'), description: d.error ?? undefined } : { tone: 'success', title: t('Created on Meta, paused') });
    },
    onError: (e) => {
      setConfirm(null);
      if (!(e instanceof Error) || (e as { status?: number }).status !== 0) publishKey.current = null; // a network error keeps the key: a retry replays it
      toast({ tone: 'error', title: t('Could not publish'), description: e.message });
    },
  });

  let reason: string | null = null;
  if (draft.workspaceDemo) reason = t('Demonstration workspace: nothing is sent to Meta from here. The payload above is what would be sent.');
  else if (!caps.livePublish) reason = t('Live publishing is not set up. Missing in backend/.env: {missing}.', { missing: caps.livePublishMissing.join(', ') || '-' });
  else if (!manage) reason = t('Only an Admin or Owner can publish ads.');
  else if (draft.mode === 'dry_run' && !draft.hasImage) reason = t('Add a picture first.');
  else if (draft.compatibility && draft.compatibility.status !== 'supported') reason = draft.compatibility.reason ?? t('This objective and destination are not supported.');
  else if (draft.specialAdCategory?.status === 'undeclared') reason = t('Declare the special ad category first.');
  else if (draft.existingTarget && !draft.existingTarget.createAllowed)
    reason = t('The workspace Owner must set "Campaigns created in Ads Manager" to Full before new ads can be added here.');

  return (
    <Card className="p-5 space-y-3">
      <CardHeader title={t('Publish to Meta')} subtitle={t('Two steps: create everything paused, then start it when you are ready.')} />
      {draft.error && (
        <Notice tone="warning" title={draft.status === 'unresolved' ? t('Meta did not confirm the change') : t('Last attempt failed')}>
          {draft.error}
        </Notice>
      )}
      {draft.mode === 'live' && (
        <dl className="text-[0.75rem] grid grid-cols-2 gap-1">
          {Object.entries(draft.metaIds).map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-text-tertiary">{k}</dt>
              <dd className="font-mono-code text-text-primary truncate">{v ?? '-'}</dd>
            </div>
          ))}
        </dl>
      )}
      {draft.mode === 'live' && draft.publishedWith && (
        <p className="text-body-sm text-text-secondary">
          {draft.publishedWith === 'server' ? t('Published with the server token') : t('Published with {account}', { account: draft.publishedWith })}
        </p>
      )}
      {draft.mode === 'dry_run' && hasChoice && (
        <Field label={t('Publish with')} htmlFor={`publish-with-${draft.id}`} hint={igAccounts.length > 0 ? t('Ads published with an Instagram account run on Instagram only.') : undefined}>
          <Select id={`publish-with-${draft.id}`} value={publishWith} onChange={(e) => setPublishWith(e.target.value)} className="w-full sm:w-auto" disabled={!manage}>
            {serverAvailable && <option value="server">{t('Server Meta token')}</option>}
            {igAccounts.map((a) => (
              <option key={a.id} value={a.id}>
                {t('@{username} (Instagram only)', { username: a.username })}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {draft.mode === 'dry_run' && (
        <div className="flex flex-wrap gap-2">
          <Button
            variant="primary"
            icon="cloud_upload"
            disabled={!draft.canPublish || !caps.livePublish || !manage || !hasChoice || !publishWith || publish.isPending}
            onClick={() => setConfirm('publish')}
          >
            {t('Publish (paused)')}
          </Button>
        </div>
      )}
      {draft.mode === 'live' && <DeliveryControls draft={draft} />}
      {draft.mode === 'live' && !draft.existingTarget && <CampaignChangeControls draft={draft} />}
      {draft.mode === 'live' && <LiveEditControls draft={draft} />}
      {draft.mode === 'live' && <CopyOnMetaControl draft={draft} />}
      {reason && draft.mode === 'dry_run' && <p className="text-body-sm text-text-secondary">{reason}</p>}

      <Modal
        open={confirm === 'publish'}
        onClose={() => setConfirm(null)}
        icon="cloud_upload"
        title={t('Create this ad on Meta?')}
        footer={
          <>
            <Button onClick={() => setConfirm(null)}>{t('Cancel')}</Button>
            <Button variant="primary" loading={publish.isPending} disabled={publish.isPending} onClick={() => void publish.mutate(draft.id, withAccount?.id)} data-autofocus>
              {t('Create paused')}
            </Button>
          </>
        }
      >
        <div className="space-y-2 text-body-sm text-text-secondary">
          {draft.existingTarget ? (
            <p>
              {t('This creates {count} new ads in the ad set "{adSet}". They are created PAUSED. The campaign, the ad set and its budget are not changed.', {
                count: draft.adCount ?? 1,
                adSet: draft.existingTarget.adSetName ?? draft.existingTarget.adSetId,
              })}
            </p>
          ) : (
            <p>
              {(draft.adCount ?? 1) > 1
                ? t('This creates a campaign, an ad set and {count} ads in your Meta ad account, all under one budget. Everything is created PAUSED: nothing is spent until you start it.', {
                    count: draft.adCount ?? 1,
                  })
                : t('This creates a campaign, ad set, picture, creative and ad in your Meta ad account. Everything is created PAUSED: nothing is spent until you start it.')}
            </p>
          )}
          {withAccount && <p>{t('It is published with @{username}: the ad runs on Instagram only, in the ad account chosen when that account was connected.', { username: withAccount.username })}</p>}
          <p>{t('Live publishing has only been tested against a simulated Meta. Check the result in Meta Ads Manager.')}</p>
        </div>
      </Modal>
    </Card>
  );
}

/** P1-10: Meta's delivery estimate for the draft's targeting, or "unavailable" (never a guessed number). */
function EstimateCard({ draft }: { draft: Draft }) {
  const t = useT();
  const q = useQuery(`ads:studio:estimate:${draft.id}:${draft.mode}`, () => adStudioService.estimate(draft.id), { isEmpty: () => false });
  const chosen = draft.targeting.detailedTargeting ?? [];
  return (
    <Card className="p-5 space-y-2" data-testid="estimate-card">
      <CardHeader title={t('Audience estimate')} />
      {chosen.length > 0 && <p className="text-body-sm text-text-secondary">{chosen.map((c) => c.name).join(', ')}</p>}
      <QueryState query={q} loading={<Skeleton className="h-10" />} error={(err, retry) => <ErrorState error={err} onRetry={retry} />}>
        {(e) => (
          <div data-testid="estimate-value">
            <p className="text-label-md text-text-primary">
              {e.available && e.lower !== null && e.upper !== null
                ? t('{lower} to {upper} people a month', { lower: e.lower.toLocaleString('en-IN'), upper: e.upper.toLocaleString('en-IN') })
                : t('Estimate unavailable')}
            </p>
            <p className="text-[0.75rem] text-text-tertiary">{e.note}</p>
          </div>
        )}
      </QueryState>
    </Card>
  );
}

/** The preview iframe URL only when it is https and on an origin the server allowed (defence in depth with the CSP). */
function allowedSrc(src: string | null, origins: string[]): string | null {
  if (!src) return null;
  try {
    const u = new URL(src);
    return u.protocol === 'https:' && origins.includes(u.origin) ? u.toString() : null;
  } catch {
    return null;
  }
}

/** P1-12: Meta's preview in a sandboxed iframe, or NADIA's mock-up clearly labelled "Not a Meta preview". */
function PreviewCard({ draft }: { draft: Draft }) {
  const t = useT();
  const [platform, setPlatform] = useState<'facebook' | 'instagram'>(draft.platform === 'instagram' ? 'instagram' : 'facebook');
  const [format, setFormat] = useState<'feed' | 'story' | 'reels'>('feed');
  const q = useQuery(`ads:studio:preview:${draft.id}:${draft.mode}:${platform}:${format}`, () => adStudioService.preview(draft.id, platform, format), { isEmpty: () => false });
  const picture = draft.imageUrl ? (draft.imageUrl.startsWith('blob:') ? draft.imageUrl : apiAssetUrl(draft.imageUrl)) : null;
  return (
    <Card className="p-5 space-y-3" data-testid="preview-card">
      <CardHeader title={t('Preview')} />
      <div className="flex flex-wrap gap-2">
        <Field label={t('Platform')} htmlFor={`preview-platform-${draft.id}`}>
          <Select id={`preview-platform-${draft.id}`} value={platform} onChange={(e) => setPlatform(e.target.value as 'facebook' | 'instagram')}>
            <option value="facebook">Facebook</option>
            <option value="instagram">Instagram</option>
          </Select>
        </Field>
        <Field label={t('Format')} htmlFor={`preview-format-${draft.id}`}>
          <Select id={`preview-format-${draft.id}`} value={format} onChange={(e) => setFormat(e.target.value as 'feed' | 'story' | 'reels')}>
            <option value="feed">{t('Feed')}</option>
            <option value="story">{t('Story')}</option>
            <option value="reels">{t('Reels')}</option>
          </Select>
        </Field>
      </div>
      <QueryState query={q} loading={<Skeleton className="h-40" />} error={(err, retry) => <ErrorState error={err} onRetry={retry} />}>
        {(p) => {
          const src = p.source === 'meta' ? allowedSrc(p.src, p.origins) : null;
          if (src)
            return (
              <div className="space-y-1">
                <Badge tone="active">{t('Meta preview')}</Badge>
                <iframe
                  title={t('Meta preview')}
                  src={src}
                  sandbox={p.sandbox}
                  referrerPolicy="no-referrer"
                  loading="lazy"
                  className="w-full max-w-sm h-[32rem] border-0"
                  data-testid="meta-preview-frame"
                />
                <p className="text-[0.75rem] text-text-tertiary">{p.note}</p>
              </div>
            );
          return (
            <div className="space-y-2" data-testid="preview-mockup">
              <Badge tone="amber">{t('Not a Meta preview')}</Badge>
              <div className="max-w-sm rounded-lg border border-border-subtle p-3 space-y-2">
                <p className="text-label-md text-text-primary">{draft.copy.headlineLine1}</p>
                {picture && <img src={picture} alt="" className="w-full rounded" />}
                <p className="text-body-sm text-text-secondary whitespace-pre-line">{draft.copy.primaryText}</p>
                <p className="text-label-sm text-text-primary">{draft.copy.ctaText}</p>
              </div>
              <p className="text-[0.75rem] text-text-tertiary">{p.note}</p>
            </div>
          );
        }}
      </QueryState>
    </Card>
  );
}

function InsightsCard({ draft }: { draft: Draft }) {
  const t = useT();
  const q = useQuery(`ads:studio:insights:${draft.id}:${draft.status}`, () => adStudioService.insights(draft.id), { isEmpty: () => false });
  return (
    <Card className="p-5 space-y-3">
      <CardHeader title={t('Results')} />
      <QueryState query={q} loading={<Skeleton className="h-20" />} error={(err, retry) => <ErrorState error={err} onRetry={retry} />}>
        {(ins) =>
          !ins.metrics ? (
            <div className="text-center py-6 space-y-1">
              <Icon name="query_stats" className="text-[2rem] text-text-tertiary" />
              <p className="text-body-sm text-text-secondary">{t('No results yet')}</p>
              <p className="text-[0.75rem] text-text-tertiary max-w-md mx-auto">{ins.note}</p>
            </div>
          ) : (
            <>
              <dl className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                {(
                  [
                    [t('Spend'), inr(ins.metrics.spend)],
                    [t('Reach'), ins.metrics.reach.toLocaleString('en-IN')],
                    [t('Clicks'), ins.metrics.clicks.toLocaleString('en-IN')],
                    [t('Leads'), ins.metrics.leads.toLocaleString('en-IN')],
                    [t('Cost per lead'), inr(ins.metrics.cpa)],
                  ] as const
                ).map(([l, v]) => (
                  <div key={l}>
                    <dt className="text-[0.75rem] text-text-tertiary">{l}</dt>
                    <dd className="font-heading text-[1.125rem] font-bold tnum text-text-primary">{v}</dd>
                  </div>
                ))}
              </dl>
              <p className="text-[0.75rem] text-text-tertiary">{t('Totals since the ad started')}</p>
              {ins.dailyCheck && (ins.dailyCheck.status === 'within' || ins.dailyCheck.status === 'over') && (
                <p className="text-body-sm text-text-secondary">
                  {t("Today's spend ({date}, {timezone}): {spend} of {cap} daily limit", {
                    date: ins.dailyCheck.date ?? '',
                    timezone: ins.dailyCheck.timezone ?? '',
                    spend: inr(ins.dailyCheck.spend),
                    cap: inr(ins.guardrails.maxDailySpend),
                  })}
                </p>
              )}
              {ins.advice.map((a, i) => (
                <Notice key={i} tone={a.tone === 'good' ? 'info' : 'warning'}>
                  {a.text}
                </Notice>
              ))}
              <p className="text-[0.75rem] text-text-tertiary">{ins.note}</p>
            </>
          )
        }
      </QueryState>
    </Card>
  );
}

/** One draft: status, notes, picture, copy, payload summary, publish/activate and results. */
export function DraftDetail({ draft, options, onDeleted }: { draft: Draft; options: StudioOptions; onDeleted: () => void }) {
  const t = useT();
  const { can } = useAuth();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const toast = useToast();
  const del = useMutation(adStudioService.deleteDraft, { invalidate: ['ads:studio:drafts'], onSuccess: onDeleted });
  const duplicate = useMutation(adStudioService.duplicate, {
    invalidate: ['ads:studio:drafts'],
    onSuccess: () => toast({ tone: 'success', title: t('Copied as a new dry run'), description: t('Nothing was created on Meta. Publish the copy when it is ready.') }),
    onError: (e) => toast({ tone: 'error', title: t('Could not copy the draft'), description: e.message }),
  });
  return (
    <div className="space-y-4">
      <Card className="p-5 space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="font-heading text-[1.25rem] font-bold text-text-primary">{draft.headline || t('Untitled ad')}</h2>
            <p className="text-[0.75rem] text-text-tertiary mt-0.5">
              {draft.id} · {formatDate(draft.createdAt)}
              {draft.createdByName && ` · ${draft.createdByName}`}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <PlatformBadge platform={draft.platform} />
            <DraftStatusBadges status={draft.status} mode={draft.mode} />
            <CopySourceBadge source={draft.copySource} />
            {can('write') && (
              <Button size="xs" variant="ghost" icon="content_copy" loading={duplicate.isPending} disabled={duplicate.isPending} onClick={() => void duplicate.mutate(draft.id)}>
                {t('Duplicate as draft')}
              </Button>
            )}
            {can('write') && draft.mode === 'dry_run' && (
              <Button size="xs" variant="ghost" icon="delete" onClick={() => setConfirmDelete(true)}>
                {t('Delete')}
              </Button>
            )}
          </div>
        </div>
        {draft.notes.length > 0 && (
          <ul className="space-y-1">
            {draft.notes.map((n) => (
              <li key={n} className="text-body-sm text-text-secondary flex gap-2">
                <Icon name="info" className="text-[1rem] text-status-completed mt-0.5 shrink-0" />
                {n}
              </li>
            ))}
          </ul>
        )}
      </Card>
      <div className="grid gap-4 2xl:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
        <div className="space-y-4">
          <PictureCard draft={draft} options={options} />
          <Card className="p-5 space-y-2">
            <CardHeader title={t('The words')} />
            <p className="text-label-md font-semibold text-text-primary">{draft.copy.headline}</p>
            <p className="text-body-sm text-text-secondary">{draft.copy.primaryText}</p>
            {draft.copy.bullets.length > 0 && (
              <ul className="list-disc pl-5 text-body-sm text-text-secondary">
                {draft.copy.bullets.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>
            )}
            <Badge tone="completed">{draft.copy.ctaText}</Badge>
          </Card>
          <ExtraAdsCard draft={draft} options={options} />
        </div>
        <div className="space-y-4">
          <ExistingTargetCard draft={draft} />
          <PayloadSummary draft={draft} />
          <OperationPanel draft={draft} />
          <PublishCard draft={draft} options={options} />
          <ComplianceCard draft={draft} options={options} />
          <SpendingLimitCard options={options} />
          <ExternalControlCard options={options} />
          <EstimateCard draft={draft} />
          <PreviewCard draft={draft} />
          <InsightsCard draft={draft} />
        </div>
      </div>
      <Modal
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        icon="delete"
        title={t('Delete this draft?')}
        footer={
          <>
            <Button onClick={() => setConfirmDelete(false)}>{t('Cancel')}</Button>
            <Button variant="danger" loading={del.isPending} onClick={() => void del.mutate(draft.id)}>
              {t('Delete')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">{t('The draft and its picture are removed. Nothing on Meta changes.')}</p>
      </Modal>
    </div>
  );
}
