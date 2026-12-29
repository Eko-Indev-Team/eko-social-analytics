import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { Badge } from '@/components/ui/Badge';
import { Button, LinkButton } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { EmptyState, ErrorState, PageSkeleton, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { DemoTitleBadge } from '@/features/ads-reports/ReportUi';
import { AdCopyFields, adComplete, blankAd, ExternalControlWhenNeeded, MAX_ADS } from '@/features/ad-studio/MultiAd';
import { inr, StepCard } from '@/features/ad-studio/studioUi';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { AdCopyInput, ExistingAdSet, ExistingTargets, StudioOptions } from '@/types/adStudio';

/** The ad set as Meta has it now (read live, read-only): budget, how many ads share it, and whether it fits. */
function LiveAdSet({ adSetId, newAds }: { adSetId: string; newAds: number }) {
  const t = useT();
  const q = useQuery(`ads:studio:existing-target:${adSetId}`, () => adStudioService.existingTarget(adSetId));
  return (
    <QueryState query={q} loading={<Skeleton className="h-28" />} error={(err, retry) => <ErrorState title={t('Could not read the ad set from Meta')} error={err} onRetry={retry} />}>
      {(s: ExistingAdSet) => {
        const after = s.activeAds + newAds;
        return (
          <div className="space-y-3" data-testid="live-ad-set">
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg bg-surface-card-subtle p-3">
                <p className="text-[0.75rem] text-text-tertiary">{s.budgetKind === 'lifetime' ? t('Lifetime budget') : t('Daily budget')}</p>
                <p className="text-[1.25rem] font-bold text-text-primary">{inr(s.budgetAmount)}</p>
                <p className="text-[0.6875rem] text-text-tertiary">{s.budgetLevel === 'campaign' ? t('Campaign (Advantage campaign budget)') : t('Ad set')}</p>
              </div>
              <div className="rounded-lg bg-primary-container/30 p-3">
                <p className="text-[0.75rem] text-text-tertiary">{t('Shared budget')}</p>
                <p className="text-[1.125rem] font-bold text-text-primary" data-testid="shared-budget">
                  {t('These ads share {amount}/day', { amount: inr(s.sharedDailyBudget) })}
                </p>
                <p className="text-[0.6875rem] text-text-tertiary">{t('Read-only: NADIA does not change this budget.')}</p>
              </div>
              <div className="rounded-lg bg-surface-card-subtle p-3">
                <p className="text-[0.75rem] text-text-tertiary">{t('Ads in the ad set')}</p>
                <p className="text-[1.25rem] font-bold text-text-primary">
                  {s.activeAds} + {newAds} = {after}
                </p>
                <p className="text-[0.6875rem] text-text-tertiary">{t('running now + new')}</p>
              </div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {s.optimizationGoal && <Badge tone="neutral">{s.optimizationGoal}</Badge>}
              {s.destinationType && <Badge tone="neutral">{s.destinationType}</Badge>}
              {s.specialAdCategories.map((c) => (
                <Badge key={c} tone="ai">
                  {c}
                </Badge>
              ))}
            </div>
            {!s.supported && (
              <Notice tone="warning" title={t('New ads cannot be added to this ad set')}>
                {s.reason}
              </Notice>
            )}
            {after > s.recommendedMax && (
              <Notice tone="warning" title={t('More than {max} ads would share this budget', { max: s.recommendedMax })}>
                {t('Each ad gets less money to learn. Pause an older ad, or add fewer.')}
              </Notice>
            )}
          </div>
        );
      }}
    </QueryState>
  );
}

function AddAdsForm({ targets, options }: { targets: ExistingTargets; options: StudioOptions }) {
  const t = useT();
  const toast = useToast();
  const navigate = useNavigate();
  const { can } = useAuth();
  const [campaignId, setCampaignId] = useState(targets.campaigns[0]?.id ?? '');
  const campaign = targets.campaigns.find((c) => c.id === campaignId);
  const [adSetId, setAdSetId] = useState(campaign?.adSets[0]?.id ?? '');
  const [ads, setAds] = useState<AdCopyInput[]>(() => [blankAd(options)]);
  const [url, setUrl] = useState(options.defaults.destinationUrl ?? '');
  const maxAds = targets.maxAds || MAX_ADS;
  const create = useMutation(adStudioService.createExistingDraft, {
    invalidate: ['ads:studio:'],
    onSuccess: (d) => {
      toast({ tone: 'success', title: t('Draft saved'), description: t('Add the pictures, declare the special ad category, then publish paused.') });
      navigate(`/campaigns/new?draft=${encodeURIComponent(d.id)}`);
    },
    onError: (e) => toast({ tone: 'error', title: t('Could not save the draft'), description: e.message }),
  });
  const ready = Boolean(campaignId && adSetId && ads.length > 0 && ads.every(adComplete));
  const pickCampaign = (id: string) => {
    setCampaignId(id);
    setAdSetId(targets.campaigns.find((c) => c.id === id)?.adSets[0]?.id ?? '');
  };

  return (
    <div className="space-y-4">
      <StepCard step={1} title={t('Pick the campaign and ad set')} subtitle={t('From the last Meta sync. The ad set is then read live from Meta.')}>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={t('Campaign')} htmlFor="existing-campaign">
            <Select id="existing-campaign" value={campaignId} onChange={(e) => pickCampaign(e.target.value)} className="w-full">
              {targets.campaigns.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} · {c.effectiveStatus ?? c.status ?? '-'}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('Ad set')} htmlFor="existing-ad-set">
            <Select id="existing-ad-set" value={adSetId} onChange={(e) => setAdSetId(e.target.value)} className="w-full" disabled={!campaign?.adSets.length}>
              {(campaign?.adSets ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} · {t('{count} running', { count: s.activeAds })}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {campaign && !campaign.adSets.length && <Notice tone="info">{t('This campaign has no ad sets in the last sync.')}</Notice>}
        {adSetId && <LiveAdSet adSetId={adSetId} newAds={ads.length} />}
      </StepCard>

      <StepCard step={2} title={t('Write the new ads')} subtitle={t('1 to {max} ads. Each can have its own words and picture.', { max: maxAds })}>
        <div className="space-y-3">
          {ads.map((ad, i) => (
            <div key={i} className="rounded-lg border border-border-subtle p-3 space-y-2">
              <div className="flex items-center justify-between">
                <Badge tone="active">{t('Ad {n}', { n: i + 1 })}</Badge>
                {ads.length > 1 && (
                  <Button size="xs" variant="ghost" icon="close" onClick={() => setAds(ads.filter((_, j) => j !== i))}>
                    {t('Remove')}
                  </Button>
                )}
              </div>
              <AdCopyFields value={ad} options={options} idPrefix={`new-ad-${i + 1}`} onChange={(next) => setAds(ads.map((a, j) => (j === i ? next : a)))} />
            </div>
          ))}
          {ads.length < maxAds && (
            <Button size="xs" icon="add" onClick={() => setAds([...ads, blankAd(options)])}>
              {t('Add an ad')}
            </Button>
          )}
        </div>
      </StepCard>

      <StepCard step={3} title={t('Where people land')} subtitle={t('The same link for every new ad.')}>
        <Field label={t('Website link')} htmlFor="existing-url" hint={t('The ad set must send people to a website.')}>
          <TextInput id="existing-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://" />
        </Field>
      </StepCard>

      <Card className="p-5 flex flex-wrap items-center justify-between gap-3">
        <p className="text-body-sm text-text-secondary flex items-center gap-2">
          <Icon name="science" className="text-[1.125rem]" />
          {t('Saving is a dry run: nothing is sent to Meta until you publish.')}
        </p>
        <Button
          variant="primary"
          icon="save"
          loading={create.isPending}
          disabled={!ready || !can('write') || create.isPending}
          onClick={() => void create.mutate({ campaignId, adSetId, ads, url: url.trim() || null })}
        >
          {t('Save as draft')}
        </Button>
      </Card>
    </div>
  );
}

/**
 * Add to an existing campaign (/campaigns/add-ads): 1–4 new ads in an ad set made in Ads Manager (or by NADIA), under
 * that ad set's own budget. Saved as a dry-run draft; the draft page adds pictures, publishes paused and starts them.
 */
export default function AddAdsPage() {
  const t = useT();
  useDocumentTitle(t('Add ads to an existing campaign'));
  const targets = useQuery('ads:studio:existing-targets', adStudioService.existingTargets);
  const options = useQuery('ads:studio:options', adStudioService.options);
  const both = useMemo(() => (targets.data && options.data ? { targets: targets.data, options: options.data } : null), [targets.data, options.data]);
  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Add ads to an existing campaign')}
        titleAddon={<DemoTitleBadge />}
        breadcrumbs={[{ label: 'Campaigns', to: '/campaigns' }, { label: 'Add ads to an existing campaign' }]}
        description={t('Several ads, one budget: new ads go into an ad set that already runs, and share its budget. Nothing about the campaign or the ad set changes.')}
        actions={
          <LinkButton to="/campaigns/new" icon="add">
            {t('New campaign')}
          </LinkButton>
        }
      />
      <QueryState query={targets} loading={<PageSkeleton kpis={0} />} error={(err, retry) => <ErrorState title={t('Could not load your campaigns')} error={err} onRetry={retry} />}>
        {(data) => (
          <div className="space-y-4">
            {options.data && <ExternalControlWhenNeeded control={data.externalAdsControl} options={options.data} />}
            {data.campaigns.length === 0 ? (
              <Card className="p-5">
                <EmptyState icon="campaign" title={t('No synced campaigns yet')} description={t('Sync Meta first. Campaigns and ad sets appear here after the sync.')} />
              </Card>
            ) : both ? (
              <>
                <Card className="p-4">
                  <CardHeader title={t('How it works')} />
                  <ol className="list-decimal pl-5 text-body-sm text-text-secondary space-y-0.5">
                    <li>{t('Pick the ad set and write 1 to {max} ads.', { max: data.maxAds })}</li>
                    <li>{t('On the draft: add pictures and declare the special ad category (it must match the campaign).')}</li>
                    <li>{t('Publish: the new ads are created paused. The campaign and ad set are not touched.')}</li>
                    <li>{t('Start: confirm the shared budget. The spending checks run first.')}</li>
                  </ol>
                </Card>
                <AddAdsForm targets={both.targets} options={both.options} />
              </>
            ) : (
              <PageSkeleton kpis={0} />
            )}
          </div>
        )}
      </QueryState>
    </div>
  );
}
