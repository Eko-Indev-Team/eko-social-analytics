import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { FACEBOOK_BLUE, PLATFORM_LABEL, PlatformBadge } from '@/components/ui/Platform';
import { Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { StudioBriefStep, StudioCopyStep, StudioDestinationStep, StudioTargetingStep, useStudioForm } from '@/features/ad-studio/StudioBuilder';
import { inr } from '@/features/ad-studio/studioUi';
import { useMutation } from '@/hooks/useMutation';
import { invalidateQueries, useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn, formatNumber } from '@/lib/format';
import { accountService } from '@/services/accounts';
import { adStudioService, guardrailViolations } from '@/services/adStudio';
import { campaignService, type NewCampaignInput } from '@/services/campaigns';
import type { StudioObjective, StudioOptions } from '@/types/adStudio';
import type { Campaign, CampaignObjective } from '@/types/domain';
import { usesFacebook, usesInstagram, type Platform } from '@/types/platform';
import { AccountFields, AudienceFields, BasicsFields } from '../CampaignFormFields';
import {
  campaignDurationLabel,
  emptyCampaignForm,
  OBJECTIVE_LABEL,
  optionalNumber,
  parseHashtags,
  validateCampaignForm,
  type CampaignFormErrors,
  type CampaignFormValues,
} from '../campaignUtils';
import { PlatformPicker } from '../PlatformPicker';
import { MediaStep, emptyWizardMedia, wizardMediaInvalid, wizardMediaProblems, type WizardMedia } from './MediaStep';
import { StepRail, type RailStep } from './StepRail';
import { ComplianceNotice, useComplianceCheck } from '@/features/compliance/ComplianceFindings';

/** The nine steps of New campaign (docs/UNIFIED_PLATFORM_PLAN.md, Part C). Steps 4-8 are the old Ad Studio steps. */
export const NEW_CAMPAIGN_STEPS = [
  {
    key: 'platform',
    label: msg('Platform'),
    hint: msg('Facebook, Instagram or both'),
  },
  {
    key: 'basics',
    label: msg('Basics'),
    hint: msg('Name, goal, dates, lead target'),
  },
  {
    key: 'account',
    label: msg('Account'),
    hint: msg('Instagram account, Facebook Page'),
  },
  {
    key: 'brief',
    label: msg('What is the ad for'),
    hint: msg('Who you are talking to'),
  },
  {
    key: 'words',
    label: msg('The words'),
    hint: msg('Approved caption or AI copy'),
  },
  {
    key: 'targeting',
    label: msg('Where and who'),
    hint: msg('Districts, ages, budget'),
  },
  {
    key: 'destination',
    label: msg('Where people land'),
    hint: msg('Website or Meta lead form'),
  },
  { key: 'picture', label: msg('Media'), hint: msg('Image, video or carousel') },
  {
    key: 'review',
    label: msg('Check and save'),
    hint: msg('Save as draft or publish paused'),
  },
] as const;

export type NewCampaignStepKey = (typeof NEW_CAMPAIGN_STEPS)[number]['key'];

/** Steps that only apply when the campaign has an ad (skipped by "Save the campaign without an ad"). */
const AD_STEPS: NewCampaignStepKey[] = ['targeting', 'destination', 'picture'];

const BASICS_FIELDS: Array<keyof CampaignFormValues> = ['name', 'startDate', 'endDate', 'budget', 'leadGoal'];

const AD_OBJECTIVE: Record<CampaignObjective, StudioObjective> = {
  'Lead Generation': 'leads',
  Awareness: 'awareness',
  Engagement: 'engagement',
};

/** The full New campaign flow: platform → basics → account → the ad (brief, words, targeting, destination, picture) → check and save. */
export function NewCampaignWizard({ options }: { options: StudioOptions }) {
  const t = useT();
  const toast = useToast();
  const navigate = useNavigate();
  const { can } = useAuth();
  const caps = options.capabilities;
  const accountsQ = useQuery('accounts:campaign-options', accountService.campaignOptions);
  const accounts = useMemo(() => accountsQ.data ?? [], [accountsQ.data]);

  const [step, setStep] = useState(0);
  const [reached, setReached] = useState(0);
  const [values, setValues] = useState<CampaignFormValues>(() => emptyCampaignForm());
  const [errors, setErrors] = useState<CampaignFormErrors>({});
  const [skipAd, setSkipAd] = useState(false);
  const [media, setMedia] = useState<WizardMedia>(() => emptyWizardMedia());
  const picture = media.format === 'image' ? media.picture : null;
  const [created, setCreated] = useState<Campaign | null>(null);
  const [confirmPublish, setConfirmPublish] = useState(false);
  const form = useStudioForm(options);
  const platform = values.platform;

  // Default to the first connected Instagram account once accounts load.
  useEffect(() => {
    if (values.accountId || accounts.length === 0) return;
    const first = accounts.find((a) => a.status === 'connected');
    if (first) setValues((v) => ({ ...v, accountId: first.id }));
  }, [accounts, values.accountId]);

  // The ad's States picker starts from the campaign's target states (step "Audience") until someone changes it.
  const { prefillStates } = form;
  useEffect(() => prefillStates(values.targetRegions), [values.targetRegions, prefillStates]);

  // The ad's goal follows the campaign goal until someone changes it on the ad step.
  const { setObjective } = form;
  useEffect(() => setObjective(AD_OBJECTIVE[values.objective]), [values.objective, setObjective]);

  const createCampaign = useMutation((input: NewCampaignInput) => campaignService.create(input), {
    invalidate: ['campaigns'],
    onError: (e) =>
      toast({
        tone: 'error',
        title: t('Could not save the campaign'),
        description: e.message,
      }),
  });
  const createDraft = useMutation(adStudioService.createDraft, {
    invalidate: ['ads:studio:drafts'],
    onError: (err) => {
      const v = guardrailViolations(err);
      form.setServerViolations(v.length ? v : [err.message]);
      toast({
        tone: 'error',
        title: t('Could not save the ad draft'),
        description: err.message,
      });
    },
  });
  const upload = useMutation(adStudioService.uploadImage, {
    onError: (e) =>
      toast({
        tone: 'error',
        title: t('The picture was not uploaded'),
        description: t('{error} Add it again on the draft.', {
          error: e.message,
        }),
      }),
  });
  const publish = useMutation(adStudioService.publish, {
    onError: (e) =>
      toast({
        tone: 'error',
        title: t('Could not publish'),
        description: t('{error} The draft is saved; publish it from there.', {
          error: e.message,
        }),
      }),
  });

  const onChange = (patch: Partial<CampaignFormValues>) => {
    setValues((v) => ({ ...v, ...patch }));
    setErrors((e) => {
      const next = { ...e };
      for (const k of Object.keys(patch) as Array<keyof CampaignFormValues>) delete next[k];
      return next;
    });
  };

  const key = NEW_CAMPAIGN_STEPS[step].key;
  // compliance_guard: check the ad words on "Check and save" (banned claims, SBI/ESAF wording, Meta policy, PII).
  const adText = form.copy
    ? [form.copy.headlineLine1, form.copy.headlineLine2, form.copy.subheading, form.copy.primaryText, form.copy.description, ...(form.copy.bullets ?? []), form.copy.ctaText]
        .filter(Boolean)
        .join('\n')
    : '';
  const compliance = useComplianceCheck(key === 'review' && !skipAd ? adText : '', 'ad', form.language);
  const isSkipped = (k: NewCampaignStepKey) => skipAd && AD_STEPS.includes(k);

  /** Problems that keep a step from being finished (empty = fine). */
  const stepProblems = (k: NewCampaignStepKey): { errors?: CampaignFormErrors; message?: string } | null => {
    if (k === 'basics') {
      const all = validateCampaignForm(values);
      const relevant: CampaignFormErrors = {};
      BASICS_FIELDS.forEach((f) => all[f] && (relevant[f] = all[f]));
      return Object.keys(relevant).length ? { errors: relevant } : null;
    }
    if (k === 'account') {
      const all = validateCampaignForm(values, { requireAccount: true });
      return all.accountId ? { errors: { accountId: all.accountId } } : null;
    }
    if (skipAd) return null;
    if (k === 'words') {
      if (!form.copy)
        return {
          message: t('Pick the words first: use an approved caption or write with AI.'),
        };
      if (form.localViolations.length) return { message: t('Fix the wording problems first.') };
    }
    if (k === 'targeting' && (form.ageError || form.budgetError)) return { message: form.ageError ?? form.budgetError };
    if (k === 'picture') {
      const bad = wizardMediaInvalid(media);
      if (bad) return { message: t(bad) };
    }
    if (k === 'destination') {
      if (form.urlError) return { message: form.urlError };
      if (form.leadFormErrors.length) return { message: t(form.leadFormErrors[0]) };
    }
    return null;
  };
  const [stepMessage, setStepMessage] = useState<string | null>(null);

  const goTo = (target: number) => {
    setStepMessage(null);
    setStep(target);
    setReached((r) => Math.max(r, target));
  };

  const next = () => {
    const problem = stepProblems(key);
    if (problem) {
      if (problem.errors) setErrors(problem.errors);
      setStepMessage(problem.message ?? null);
      return;
    }
    let target = step + 1;
    while (target < NEW_CAMPAIGN_STEPS.length - 1 && isSkipped(NEW_CAMPAIGN_STEPS[target].key)) target += 1;
    goTo(Math.min(target, NEW_CAMPAIGN_STEPS.length - 1));
  };
  const back = () => {
    let target = step - 1;
    while (target > 0 && isSkipped(NEW_CAMPAIGN_STEPS[target].key)) target -= 1;
    goTo(Math.max(0, target));
  };

  const skipToReview = () => {
    setSkipAd(true);
    goTo(NEW_CAMPAIGN_STEPS.length - 1);
  };

  /** First step with a problem (used before saving). */
  const firstProblem = () => NEW_CAMPAIGN_STEPS.findIndex((s) => stepProblems(s.key) !== null);

  const serverAvailable = caps.livePublishMissing.length === 0;
  const igPublishAccount = platform !== 'facebook' ? caps.instagramPublishAccounts?.[0] : undefined;
  const canWrite = can('write') && caps.canEdit;
  const canManage = can('ads:manage');
  let publishBlocked: string | null = null;
  if (skipAd) publishBlocked = t('This campaign has no ad yet.');
  else if (!caps.livePublish) publishBlocked = t('Live publishing is not set up. Missing in backend/.env: {missing}.', { missing: caps.livePublishMissing.join(', ') || '-' });
  else if (!canManage) publishBlocked = t('Only an Admin or Owner can publish ads.');
  else if (!serverAvailable && !igPublishAccount) publishBlocked = t('No way to publish this platform yet: the server Meta token is not set up.');
  else if (wizardMediaProblems(media).length) publishBlocked = t(wizardMediaProblems(media)[0]);

  const [mediaBusy, setMediaBusy] = useState(false);
  const saving = createCampaign.isPending || createDraft.isPending || upload.isPending || publish.isPending || mediaBusy;

  /** Video / carousel: set the format, then upload the files. Returns false (after a toast) when something failed. */
  const uploadMedia = async (draftId: string): Promise<boolean> => {
    setMediaBusy(true);
    try {
      const cards = media.cards.map((c) => ({ key: c.key, headline: c.headline.trim(), description: c.description.trim(), link: c.link.trim() || null }));
      await adStudioService.setFormat(draftId, {
        position: 1,
        format: media.format,
        ...(media.format === 'carousel' ? { cards, multiShareOptimized: media.multiShareOptimized, endCard: media.endCard } : {}),
      });
      if (media.format === 'video') {
        if (media.thumbnail) await adStudioService.uploadMediaImage(draftId, 1, 'thumbnail', media.thumbnail.blob, media.thumbnail.type);
        if (media.video) await adStudioService.uploadVideo(draftId, 1, 'video', media.video);
      } else {
        for (const c of media.cards) if (c.file) await adStudioService.uploadMediaImage(draftId, 1, `card-${c.key}`, c.file, c.file.type);
      }
      return true;
    } catch (e) {
      toast({ tone: 'error', title: t('The media was not uploaded'), description: t('{error} Add it again on the draft.', { error: (e as Error).message }) });
      return false;
    } finally {
      setMediaBusy(false);
    }
  };

  const save = async (andPublish: boolean) => {
    setConfirmPublish(false);
    const bad = firstProblem();
    if (bad !== -1) {
      const problem = stepProblems(NEW_CAMPAIGN_STEPS[bad].key);
      if (problem?.errors) setErrors(problem.errors);
      setStepMessage(problem?.message ?? null);
      setStep(bad);
      return;
    }
    let campaign = created;
    if (!campaign) {
      const result = await createCampaign.mutate({
        name: values.name.trim(),
        objective: values.objective,
        startDate: values.startDate,
        endDate: values.endDate,
        platform,
        accountId: usesInstagram(platform) ? values.accountId : null,
        targetRegions: values.targetRegions,
        hashtags: parseHashtags(values.hashtags),
        budgetInr: optionalNumber(values.budget),
        leadGoal: optionalNumber(values.leadGoal),
        primaryAgeGroup: values.primaryAgeGroup || undefined,
        status: 'draft',
      });
      if (!result) return;
      campaign = result;
      setCreated(result);
    }
    if (skipAd) {
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: t('Draft "{name}" saved', { name: campaign.name }),
        description: t('Saved in NADIA only. Nothing was sent to Meta.'),
      });
      navigate(`/campaigns/${campaign.id}`);
      return;
    }
    const input = form.buildInput({ platform, campaignId: campaign.id });
    if (!input) return;
    const draft = await createDraft.mutate(input);
    if (!draft) {
      setStep(NEW_CAMPAIGN_STEPS.findIndex((s) => s.key === 'words'));
      return;
    }
    let published = false;
    const mediaReady = wizardMediaProblems(media).length === 0;
    if (media.format === 'image') {
      if (picture) {
        const withPicture = await upload.mutate(draft.id, picture);
        if (withPicture && andPublish) published = !!(await publish.mutate(draft.id, serverAvailable ? undefined : igPublishAccount?.id));
      }
    } else if (await uploadMedia(draft.id)) {
      if (mediaReady && andPublish) published = !!(await publish.mutate(draft.id, serverAvailable ? undefined : igPublishAccount?.id));
    }
    invalidateQueries('ads:studio:');
    invalidateQueries('campaigns');
    toast(
      published
        ? {
            tone: 'success',
            title: t('Created on Meta, paused'),
            description: t('"{name}" is saved. Start it from the draft when you are ready.', { name: campaign.name }),
          }
        : {
            tone: isDemoMode ? 'demo' : 'success',
            title: t('Draft "{name}" saved', { name: campaign.name }),
            description: t('Dry run: nothing was sent to Meta.'),
          },
    );
    navigate(`/campaigns/new?draft=${encodeURIComponent(draft.id)}`);
  };

  const railSteps: RailStep[] = NEW_CAMPAIGN_STEPS.map((s, i) => ({
    key: s.key,
    label: t(s.label),
    hint: t(s.hint),
    state: i === step ? 'current' : isSkipped(s.key) ? 'skipped' : i < reached || (i <= reached && i < step) ? 'done' : 'todo',
    onSelect: i <= reached && !isSkipped(s.key) ? () => goTo(i) : undefined,
  }));

  const account = accounts.find((a) => a.id === values.accountId);
  const pageName = caps.facebookPage?.name ?? caps.facebookPage?.id ?? null;
  const pageMissing = caps.livePublishMissing.includes('META_ADS_PAGE_ID') && !caps.facebookPage;

  return (
    <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)] items-start">
      <div className="lg:sticky lg:top-20">
        <StepRail steps={railSteps} ariaLabel={t('New campaign steps')} />
      </div>

      <Card className="p-5 md:p-6 space-y-5 min-w-0">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div>
            <p className="text-[0.6875rem] font-semibold uppercase tracking-wide text-text-tertiary">
              {t('Step {step} of {total}', {
                step: step + 1,
                total: NEW_CAMPAIGN_STEPS.length,
              })}
            </p>
            <h2 className="font-heading text-[1.375rem] font-bold text-text-primary">{t(NEW_CAMPAIGN_STEPS[step].label)}</h2>
          </div>
          {step > 0 && <PlatformBadge platform={platform} />}
        </div>

        {key === 'platform' && (
          <div className="space-y-3">
            <p className="text-body-sm text-text-secondary">{t('Where should this campaign run? You can change this until you save.')}</p>
            <PlatformPicker value={platform} onChange={(p: Platform) => onChange({ platform: p })} />
          </div>
        )}

        {key === 'basics' && <BasicsFields values={values} errors={errors} onChange={onChange} autoFocus />}

        {key === 'account' &&
          (accountsQ.status === 'loading' ? (
            <Skeleton className="h-32" />
          ) : (
            <div className="space-y-5">
              {usesFacebook(platform) && (
                <div
                  className="rounded-xl border border-border-strong p-4 flex items-start gap-3"
                  style={{
                    background: `color-mix(in srgb, ${FACEBOOK_BLUE} 7%, var(--app-surface))`,
                  }}
                >
                  <PlatformBadge platform="facebook" iconOnly className="mt-0.5" />
                  <div className="min-w-0">
                    <p className="text-label-md font-semibold text-text-primary">{t('Facebook Page')}</p>
                    {pageMissing ? (
                      <p className="text-body-sm text-status-paused">{t('Not set up: an admin selects a Facebook Page in Facebook settings. You can still save a dry run.')}</p>
                    ) : (
                      <p className="text-body-sm text-text-secondary">
                        {pageName ? t('Ads are sent from {page}.', { page: pageName }) : t('Ads are sent from the Facebook Page set on the server (META_ADS_PAGE_ID).')}
                      </p>
                    )}
                    {caps.instagramIdentity && (
                      <p className="text-body-sm text-text-secondary">
                        {t('On Instagram, ads run as @{username}.', { username: caps.instagramIdentity.username ?? caps.instagramIdentity.id })}
                      </p>
                    )}
                    {caps.adAccountId && (
                      <p className="text-body-sm text-text-secondary">{t('Ad account {account}', { account: caps.adAccountId })}</p>
                    )}
                  </div>
                </div>
              )}
              <AccountFields values={values} errors={errors} onChange={onChange} accounts={accounts} />
              <div className="border-t border-border-strong pt-5">
                <AudienceFields values={values} onChange={onChange} />
              </div>
            </div>
          ))}

        {key === 'brief' && <StudioBriefStep form={form} />}

        {key === 'words' && (
          <div className="space-y-4">
            <StudioCopyStep form={form} />
            <p className="text-[0.75rem] text-text-tertiary flex flex-wrap items-center gap-1">
              {t('Not ready to make the ad?')}
              <button type="button" className="font-semibold text-text-secondary hover:text-text-primary underline" onClick={skipToReview}>
                {t('Save the campaign without an ad')}
              </button>
            </p>
          </div>
        )}

        {key === 'targeting' && <StudioTargetingStep form={form} />}
        {key === 'destination' && <StudioDestinationStep form={form} />}
        {key === 'picture' && (
          <MediaStep
            options={options}
            value={media}
            onChange={setMedia}
            platform={platform}
            preview={{
              pageName: caps.facebookPage?.name || caps.instagramIdentity?.username || 'Eko',
              primaryText: form.copy?.primaryText ?? '',
              headline: form.copy ? `${form.copy.headlineLine1} ${form.copy.headlineLine2}`.trim() : '',
              cta: form.copy?.ctaText ?? t('Learn more'),
            }}
          />
        )}

        {key === 'review' && (
          <div className="space-y-4">
            {skipAd && (
              <Notice tone="info" title={t('No ad in this campaign yet')}>
                <span className="flex flex-wrap items-center gap-2">
                  {t('It is saved for planning only.')}
                  <button
                    type="button"
                    className="font-semibold underline"
                    onClick={() => {
                      setSkipAd(false);
                      goTo(NEW_CAMPAIGN_STEPS.findIndex((s) => s.key === 'words'));
                    }}
                  >
                    {t('Add the ad after all')}
                  </button>
                </span>
              </Notice>
            )}
            <dl className="p-4 rounded-xl bg-surface-canvas space-y-2.5 text-body-sm">
              <ReviewRow label={t('Platform')}>
                <span className="inline-flex items-center gap-2">
                  <PlatformBadge platform={platform} iconOnly />
                  {t(PLATFORM_LABEL[platform])}
                </span>
              </ReviewRow>
              <ReviewRow label={t('Name')}>{values.name.trim()}</ReviewRow>
              <ReviewRow label={t('Goal')}>{t(OBJECTIVE_LABEL[values.objective])}</ReviewRow>
              <ReviewRow label={t('Dates')}>
                {values.startDate || values.endDate
                  ? campaignDurationLabel(
                      {
                        startDate: values.startDate || null,
                        endDate: values.endDate || null,
                      },
                      t,
                    )
                  : t('Not set')}
              </ReviewRow>
              {usesInstagram(platform) && <ReviewRow label={t('Instagram account')}>{account ? `${account.displayName} (@${account.handle})` : '—'}</ReviewRow>}
              <ReviewRow label={t('Lead target')} highlight>
                {values.leadGoal ? formatNumber(Number(values.leadGoal)) : t('Not set')}
              </ReviewRow>
              {!skipAd && (
                <>
                  <ReviewRow label={t('Ad words')}>{form.copy ? `${form.copy.headlineLine1} ${form.copy.headlineLine2}`.trim() : '—'}</ReviewRow>
                  <ReviewRow label={t('Where')}>
                    {form.states.length > 0 && (
                      <span className="block" data-testid="review-states">
                        {form.stateSplit.whole.length > 0 && t('Whole state: {names}', { names: form.stateSplit.whole.join(', ') })}
                        {Object.entries(form.stateSplit.narrowed).map(([st, ds]) => (
                          <span key={st} className="block">
                            {t('{state}: only {districts}', { state: st, districts: ds.join(', ') })}
                          </span>
                        ))}
                      </span>
                    )}
                    {form.states.length === 0 && (form.districts.length ? form.districts.join(', ') : t('All of India'))}
                  </ReviewRow>
                  <ReviewRow label={t('Who')}>
                    {form.ageMin}-{form.ageMax} · {form.gender === 'all' ? t('Everyone') : form.gender === 'male' ? t('Men') : t('Women')}
                  </ReviewRow>
                  <ReviewRow label={t('Daily budget')}>{inr(form.dailyBudget)}</ReviewRow>
                  <ReviewRow label={t('Where people land')}>
                    {form.destination === 'lead_form'
                      ? t('Meta lead form ({count} questions)', {
                          count: form.leadForm.questions.length,
                        })
                      : form.url}
                  </ReviewRow>
                  <ReviewRow label={t('Media')}>
                    {media.format === 'image'
                      ? picture
                        ? picture.name
                        : t('None yet')
                      : media.format === 'video'
                        ? `${t('Single video')}: ${media.video ? media.video.name : t('None yet')}${media.thumbnail ? ` · ${t('Thumbnail')} ✓` : ''}`
                        : `${t('Carousel')}: ${t('{n} cards', { n: media.cards.length })}`}
                  </ReviewRow>
                </>
              )}
            </dl>
            {!skipAd && <Notice tone="demo">{t('"Save as draft" is a dry run: you see exactly what would go to Meta, and nothing is sent.')}</Notice>}
            {!canWrite && <Notice tone="info">{t('Your role can look but not create campaigns.')}</Notice>}
            {publishBlocked && !skipAd && <p className="text-body-sm text-text-secondary">{publishBlocked}</p>}
            {!skipAd && <ComplianceNotice result={compliance} />}
          </div>
        )}

        {stepMessage && (
          <p role="alert" className="text-body-sm text-error flex items-center gap-1.5">
            <Icon name="error" className="text-[1rem]" />
            {stepMessage}
          </p>
        )}

        <div className="flex items-center justify-between gap-2 flex-wrap border-t border-border-strong pt-4">
          <Button onClick={back} disabled={step === 0 || saving} icon="arrow_back">
            {t('Back')}
          </Button>
          <div className="flex items-center gap-2 flex-wrap">
            <Button variant="ghost" onClick={() => navigate('/campaigns')} disabled={saving}>
              {t('Cancel')}
            </Button>
            {key !== 'review' ? (
              <Button variant="primary" onClick={next} iconRight="arrow_forward">
                {t('Next')}
              </Button>
            ) : (
              <>
                <Button icon="draft" loading={saving && !confirmPublish} disabled={!canWrite || saving} onClick={() => void save(false)}>
                  {t('Save as draft')}
                </Button>
                {!skipAd && (
                  <Button variant="primary" icon="cloud_upload" disabled={!canWrite || !!publishBlocked || saving} onClick={() => setConfirmPublish(true)}>
                    {t('Save and publish to Meta (paused)')}
                  </Button>
                )}
              </>
            )}
          </div>
        </div>
      </Card>

      <Modal
        open={confirmPublish}
        onClose={() => setConfirmPublish(false)}
        icon="cloud_upload"
        title={t('Create this ad on Meta?')}
        footer={
          <>
            <Button onClick={() => setConfirmPublish(false)}>{t('Cancel')}</Button>
            <Button variant="primary" loading={saving} onClick={() => void save(true)} data-autofocus>
              {t('Save and create paused')}
            </Button>
          </>
        }
      >
        <div className="space-y-2 text-body-sm text-text-secondary">
          <p>
            {t(
              'This saves the campaign, then creates the campaign, ad set, picture, creative and ad in your Meta ad account. Everything is created PAUSED: nothing is spent until you start it.',
            )}
          </p>
          <p>
            {t('Runs on: {platform}.', {
              platform: t(PLATFORM_LABEL[platform]),
            })}
          </p>
          {!serverAvailable && igPublishAccount && <p>{t('It is published with @{username}: the ad runs on Instagram only.', { username: igPublishAccount.username })}</p>}
        </div>
      </Modal>
    </div>
  );
}

function ReviewRow({ label, children, highlight }: { label: string; children: ReactNode; highlight?: boolean }) {
  return (
    <div className="flex justify-between gap-4">
      <dt className="text-text-secondary shrink-0">{label}</dt>
      <dd className={cn('font-semibold text-right min-w-0 break-words', highlight ? 'text-primary' : 'text-text-primary')}>{children}</dd>
    </div>
  );
}
