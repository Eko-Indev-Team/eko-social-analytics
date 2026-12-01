import { Link, useNavigate } from 'react-router-dom';
import { Button } from '@/components/ui/Button';
import { ImageWithFallback } from '@/components/ui/Misc';
import { PLATFORM_LABEL, PlatformBadge, PlatformEdge, PlatformIcons } from '@/components/ui/Platform';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { DraftStatusBadges, inr } from '@/features/ad-studio/studioUi';
import { apiAssetUrl } from '@/features/ads-reports/reportFormat';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import { adStudioService } from '@/services/adStudio';
import type { DraftSummary } from '@/types/adStudio';
import type { Platform, PlatformFilter } from '@/types/platform';

const GROUP_ORDER: Platform[] = ['facebook', 'instagram', 'both'];

function DraftCard({ draft, campaignName }: { draft: DraftSummary; campaignName?: string }) {
  const t = useT();
  const navigate = useNavigate();
  const src = draft.imageUrl?.startsWith('blob:') ? draft.imageUrl : apiAssetUrl(draft.imageUrl);
  return (
    <PlatformEdge platform={draft.platform} className="bg-surface-card border border-border-strong rounded-xl shadow-card transition-all duration-200 hover:-translate-y-0.5">
      <button
        type="button"
        onClick={() => navigate(`/campaigns/new?draft=${encodeURIComponent(draft.id)}`)}
        className="w-full text-left p-4 flex gap-3"
        aria-label={t('Open draft: {name}', {
          name: draft.headline || t('Untitled ad'),
        })}
      >
        <ImageWithFallback src={draft.hasImage && src ? src : undefined} alt="" className="w-16 h-16 rounded-lg shrink-0" />
        <span className="min-w-0 flex-1 space-y-1">
          <span className="flex items-start justify-between gap-2">
            <span className="block text-label-md font-semibold text-text-primary line-clamp-2">{draft.headline || t('Untitled ad')}</span>
            <PlatformBadge platform={draft.platform} />
          </span>
          <span className="block text-[0.6875rem] text-text-tertiary truncate">
            {formatDate(draft.createdAt)} · {draft.districts.length ? draft.districts.join(', ') : t('All of India')} · {inr(draft.dailyBudget)}
            {t('/day')}
          </span>
          <span className="flex flex-wrap items-center gap-1.5">
            <DraftStatusBadges status={draft.status} mode={draft.mode} />
            {!draft.hasImage && <span className="text-[0.6875rem] text-text-tertiary">{t('No picture yet')}</span>}
          </span>
          {draft.error && <span className="block text-[0.6875rem] text-error truncate">{draft.error}</span>}
        </span>
      </button>
      {draft.campaignId && (
        <div className="px-4 pb-3 -mt-1 text-[0.75rem]">
          <Link to={`/campaigns/${draft.campaignId}`} className="text-text-secondary hover:text-text-primary hover:underline">
            {t('Campaign: {name}', { name: campaignName ?? draft.campaignId })}
          </Link>
        </div>
      )}
    </PlatformEdge>
  );
}

/** Campaigns → Drafts: every saved ad draft (the old Ad Studio list), grouped by platform. */
export function CampaignDraftsView({ platform, campaignNames, onCreate }: { platform: PlatformFilter; campaignNames: Map<string, string>; onCreate: () => void }) {
  const t = useT();
  const q = useQuery(`ads:studio:drafts:${platform}`, () => adStudioService.drafts(platform));
  return (
    <QueryState
      query={q}
      loading={
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" role="status" aria-label={t('Loading…')}>
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-28" />
          ))}
        </div>
      }
      error={(err, retry) => <ErrorState title={t('Could not load drafts')} error={err} onRetry={retry} />}
      empty={
        <EmptyState
          icon="draft"
          title={
            platform === 'all'
              ? t('No drafts yet')
              : t('No {platform} drafts yet', {
                  platform: t(PLATFORM_LABEL[platform]),
                })
          }
          description={t('Drafts are saved from New campaign. Nothing is sent to Meta until you publish.')}
          action={
            <Button variant="primary" size="md" icon="add" onClick={onCreate}>
              {t('New campaign')}
            </Button>
          }
        />
      }
    >
      {(drafts) => (
        <div className="space-y-6">
          {GROUP_ORDER.map((p) => {
            const group = drafts.filter((d) => d.platform === p);
            if (group.length === 0) return null;
            return (
              <section key={p} aria-label={t(PLATFORM_LABEL[p])} className="space-y-3">
                <h3 className="flex items-center gap-2 font-heading text-[1rem] font-semibold text-text-primary">
                  <PlatformIcons platform={p} className="h-5 w-5" />
                  {t(PLATFORM_LABEL[p])}
                  <span className="text-[0.75rem] font-semibold text-text-tertiary tnum">({group.length})</span>
                </h3>
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                  {group.map((d) => (
                    <DraftCard key={d.id} draft={d} campaignName={d.campaignId ? campaignNames.get(d.campaignId) : undefined} />
                  ))}
                </div>
              </section>
            );
          })}
        </div>
      )}
    </QueryState>
  );
}
