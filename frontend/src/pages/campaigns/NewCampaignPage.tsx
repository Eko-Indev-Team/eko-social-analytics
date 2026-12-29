import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { PageHeader } from '@/components/layout/PageHeader';
import { Button, LinkButton } from '@/components/ui/Button';
import { Notice } from '@/components/ui/Misc';
import { ErrorState, PageSkeleton, QueryState } from '@/components/ui/States';
import { DraftDetail } from '@/features/ad-studio/DraftDetail';
import { DraftsList } from '@/features/ad-studio/DraftsList';
import { DemoTitleBadge } from '@/features/ads-reports/ReportUi';
import { NEW_CAMPAIGN_STEPS, NewCampaignWizard } from '@/features/campaigns/new/NewCampaignWizard';
import { StepRail, type RailStep } from '@/features/campaigns/new/StepRail';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { Draft, StudioOptions } from '@/types/adStudio';

/** Rail for a saved draft: everything up to "Where people land" is done; picture and publishing happen on the draft. */
function DraftRail({ draft }: { draft: Draft }) {
  const t = useT();
  const steps: RailStep[] = NEW_CAMPAIGN_STEPS.map((s) => ({
    key: s.key,
    label: t(s.label),
    hint: t(s.hint),
    state: s.key === 'picture' ? (draft.hasImage ? 'done' : 'current') : s.key === 'review' ? (draft.hasImage ? 'current' : 'todo') : 'done',
  }));
  return <StepRail steps={steps} ariaLabel={t('New campaign steps')} />;
}

function DraftView({ id, options }: { id: string; options: StudioOptions }) {
  const t = useT();
  const navigate = useNavigate();
  const q = useQuery(`ads:studio:draft:${id}`, () => adStudioService.draft(id));
  return (
    <QueryState query={q} loading={<PageSkeleton kpis={3} />} error={(err, retry) => <ErrorState title={t('Could not load this draft')} error={err} onRetry={retry} />}>
      {(draft) => (
        <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)] items-start">
          <div className="lg:sticky lg:top-20 space-y-3">
            <DraftRail draft={draft} />
            {draft.campaignId && (
              <LinkButton to={`/campaigns/${draft.campaignId}`} icon="campaign" className="w-full justify-center">
                {t('Open the campaign')}
              </LinkButton>
            )}
          </div>
          <div className="grid gap-4 2xl:grid-cols-[minmax(0,1fr)_20rem] min-w-0">
            <div className="min-w-0">
              <DraftDetail draft={draft} options={options} onDeleted={() => navigate('/campaigns?view=drafts')} />
            </div>
            <div className="2xl:sticky 2xl:top-20 self-start">
              <DraftsList selectedId={id} onOpen={(next) => navigate(`/campaigns/new?draft=${encodeURIComponent(next)}`)} />
            </div>
          </div>
        </div>
      )}
    </QueryState>
  );
}

/**
 * New campaign (/campaigns/new): one flow for the campaign and its Meta ad (the old New campaign wizard + Ad Studio).
 * `?draft=<id>` resumes a saved draft: add the picture, publish paused (ads:manage) and start it.
 */
export default function NewCampaignPage() {
  const t = useT();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const draftId = params.get('draft');
  useDocumentTitle(draftId ? t('Campaign draft') : t('New campaign'));
  const options = useQuery('ads:studio:options', adStudioService.options);

  return (
    <div className="space-y-6">
      <PageHeader
        title={draftId ? t('Campaign draft') : t('New campaign')}
        titleAddon={<DemoTitleBadge />}
        breadcrumbs={[{ label: 'Campaigns', to: '/campaigns' }, { label: draftId ? 'Campaign draft' : 'New campaign' }]}
        description={
          draftId
            ? t('Add the picture, check what would be sent to Meta, then publish it paused and start it when you are ready.')
            : t('Pick the platform, plan the campaign and build its ad step by step. Saving is a dry run until you publish.')
        }
        actions={
          <div className="flex items-center gap-2">
            <LinkButton to="/campaigns?view=drafts" icon="draft">
              {t('All drafts')}
            </LinkButton>
            <LinkButton to="/campaigns/add-ads" icon="playlist_add">
              {t('Add ads to an existing campaign')}
            </LinkButton>
            {draftId && (
              <Button variant="primary" icon="add" onClick={() => navigate('/campaigns/new')}>
                {t('New campaign')}
              </Button>
            )}
          </div>
        }
      />
      <QueryState
        query={options}
        loading={<PageSkeleton kpis={0} />}
        error={(err, retry) => <ErrorState title={t('Could not load the campaign builder')} error={err} onRetry={retry} />}
      >
        {(opts) => (
          <div className="space-y-4">
            {opts.notes.length > 0 && (
              <Notice tone="info" title={t('Good to know')}>
                <ul className="list-disc pl-4 space-y-0.5">
                  {opts.notes.map((n) => (
                    <li key={n}>{n}</li>
                  ))}
                </ul>
              </Notice>
            )}
            {draftId ? <DraftView key={draftId} id={draftId} options={opts} /> : <NewCampaignWizard key={location.key} options={opts} />}
          </div>
        )}
      </QueryState>
    </div>
  );
}
