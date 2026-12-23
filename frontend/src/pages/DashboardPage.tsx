import { useSearchParams } from 'react-router-dom';
import { useAppUi } from '@/app/AppUiContext';
import { Button, LinkButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { PLATFORM_FILTER_LABEL, PlatformFilterChips } from '@/components/ui/Platform';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { AudienceSnapshot } from '@/features/dashboard/AudienceSnapshot';
import { CampaignPerformanceTable } from '@/features/dashboard/CampaignPerformanceTable';
import { DashboardHeader } from '@/features/dashboard/DashboardHeader';
import { ExecutiveBrief } from '@/features/dashboard/ExecutiveBrief';
import { PerformanceTrends } from '@/features/dashboard/PerformanceTrends';
import { PlatformKpis, PlatformKpisSkeleton } from '@/features/dashboard/PlatformKpis';
import { activeCampaigns } from '@/features/dashboard/selectors';
import { TopContent } from '@/features/dashboard/TopContent';
import { FacebookPageCard } from '@/features/facebook/FacebookPageCard';
import { LiveInstagramCard } from '@/features/instagram/LiveInstagramCard';
import { LiveConnectEmpty, useLiveConnections } from '@/features/live/LiveCommon';
import { LiveGrowthCard, LiveTopPosts } from '@/features/live/LiveInstagramOverview';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { useQuery } from '@/hooks/useQuery';
import { accountService } from '@/services/accounts';
import { campaignService } from '@/services/campaigns';
import { dashboardService } from '@/services/dashboard';
import { isPlatformFilter, type PlatformFilter } from '@/types/platform';

/**
 * Dashboard: greeting, an All / Facebook / Instagram switch (kept in the URL as `?platform=`), the headline numbers from
 * GET /dashboard/summary, campaigns on that platform, and the Instagram-only sections (growth chart, AI summary,
 * best posts, audience) when Instagram is part of the view.
 */
export default function DashboardPage() {
  const t = useT();
  useDocumentTitle(t('Dashboard'));
  const { openCreateCampaign } = useAppUi();
  const [params, setParams] = useSearchParams();
  const fromUrl = params.get('platform');
  const platform: PlatformFilter = isPlatformFilter(fromUrl) ? fromUrl : 'all';
  const showInstagram = platform !== 'facebook';

  // The sample account overview exists only in the demo build; the live build reads synced Instagram data instead.
  const overview = useQuery('accounts:overview', accountService.overview, { enabled: showInstagram && isDemoMode });
  const summary = useQuery(`dashboard:summary:${platform}`, () => dashboardService.summary(platform), { isEmpty: () => false });
  const campaigns = useQuery(platform === 'all' ? 'campaigns:list' : `campaigns:list:${platform}`, () => campaignService.list(platform));

  const setPlatform = (p: PlatformFilter) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (p === 'all') next.delete('platform');
        else next.set('platform', p);
        return next;
      },
      { replace: true },
    );

  return (
    <div className="space-y-6">
      <DashboardHeader activeCount={campaigns.data ? activeCampaigns(campaigns.data).length : undefined} healthScore={showInstagram ? overview.data?.aiHealthScore : undefined} />

      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 -mt-2">
        <PlatformFilterChips value={platform} onChange={setPlatform} ariaLabel={t('Show numbers for')} />
        <p className="text-body-sm text-text-tertiary">
          {platform === 'all' ? t('Showing Facebook and Instagram together.') : t('Showing {platform} only.', { platform: t(PLATFORM_FILTER_LABEL[platform]) })}
        </p>
      </div>

      {!isDemoMode && showInstagram && <LiveInstagramCard />}
      {platform !== 'instagram' && <FacebookPageCard />}

      <QueryState
        query={summary}
        loading={<PlatformKpisSkeleton rows={2} />}
        error={(err, retry) => <ErrorState title={t('Could not load your numbers')} error={err} onRetry={retry} />}
      >
        {(s) => <PlatformKpis summary={s} platform={platform} />}
      </QueryState>

      {showInstagram && !isDemoMode && <LiveInstagramSections />}

      {showInstagram && isDemoMode && (
        <QueryState
          query={overview}
          loading={<Skeleton className="h-80" />}
          error={(err, retry) => <ErrorState title={t('Could not load the Instagram growth chart')} error={err} onRetry={retry} />}
          empty={
            <EmptyState
              icon="search_off"
              title={t('Nothing here yet')}
              description={t('No Instagram activity in this period. Start a campaign or connect an account.')}
              action={
                <div className="flex flex-wrap justify-center gap-2">
                  <Button variant="primary" size="md" icon="add" onClick={openCreateCampaign}>
                    {t('New campaign')}
                  </Button>
                  <LinkButton to="/accounts">{t('Instagram accounts')}</LinkButton>
                </div>
              }
            />
          }
        >
          {() => <PerformanceTrends />}
        </QueryState>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <QueryState
          query={campaigns}
          loading={<Skeleton className="lg:col-span-2 h-80" />}
          error={(err, retry) => <ErrorState className="lg:col-span-2" title={t('Could not load campaigns')} error={err} onRetry={retry} />}
          empty={<CampaignsEmpty onCreate={openCreateCampaign} platform={platform} />}
        >
          {(list) => <CampaignPerformanceTable campaigns={list} seeAllTo={platform === 'all' ? '/campaigns' : `/campaigns?platform=${platform}`} />}
        </QueryState>
        {!isDemoMode ? (
          <LiveAiSummaryNote />
        ) : showInstagram ? (
          <ExecutiveBrief />
        ) : (
          <InstagramOnlyNote className="h-full" text={t('The AI summary reads Instagram posts and comments, so it is not shown for Facebook yet.')} />
        )}
      </div>

      {!isDemoMode ? null : showInstagram ? (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <TopContent />
          <AudienceSnapshot />
        </div>
      ) : (
        <InstagramOnlyNote text={t('Best posts and the audience breakdown come from Instagram only. Facebook Page posts are on the Facebook Page screens.')} />
      )}
    </div>
  );
}

/**
 * Live build: growth and best posts of the connected Instagram account, from what NADIA synced. The audience breakdown
 * is not shown: Instagram's demographics are not synced yet, and the sample one is never used here.
 */
function LiveInstagramSections() {
  const live = useLiveConnections();
  if (live.loading) return <Skeleton className="h-80" />;
  if (!live.primary) return <LiveConnectEmpty enabled={live.enabled} what="your growth and best posts" />;
  return (
    <>
      <LiveGrowthCard connection={live.primary} />
      <LiveTopPosts connection={live.primary} />
    </>
  );
}

/** Live build: the AI summary lives on AI insights (it is generated from live data there, never a sample brief). */
function LiveAiSummaryNote() {
  const t = useT();
  return (
    <section className="relative overflow-hidden bg-surface-card border border-ai-border rounded-xl shadow-card p-5 flex flex-col gap-3">
      <div aria-hidden className="pointer-events-none absolute -top-16 -right-10 h-40 w-40 rounded-[9999px] bg-ai-subtle blur-2xl" />
      <h2 className="relative font-heading text-[1.0625rem] font-semibold text-text-primary flex items-center gap-2">
        <Icon name="auto_awesome" className="text-ai-accent text-[1.2rem]" />
        {t('AI summary')}
      </h2>
      <p className="relative text-body-sm text-text-secondary">
        {t('Ask AI to read your live posts, comments and campaigns and write a short summary with next steps.')}
      </p>
      <div className="relative mt-auto">
        <LinkButton to="/ai-insights" variant="secondary" icon="auto_awesome">
          {t('Open AI insights')}
        </LinkButton>
      </div>
    </section>
  );
}

/** Says plainly that an Instagram-only section is hidden for Facebook, instead of showing made-up numbers. */
function InstagramOnlyNote({ text, className }: { text: string; className?: string }) {
  const t = useT();
  return (
    <Notice tone="demo" icon="visibility_off" title={t('Instagram only')} className={className}>
      {text}
    </Notice>
  );
}

function CampaignsEmpty({ onCreate, platform }: { onCreate: () => void; platform: PlatformFilter }) {
  const t = useT();
  return (
    <EmptyState
      className="lg:col-span-2"
      icon="campaign"
      title={platform === 'all' ? t('No campaigns yet') : t('No {platform} campaigns yet', { platform: t(PLATFORM_FILTER_LABEL[platform]) })}
      description={t('Create your first campaign to see its numbers here.')}
      action={
        <Button variant="primary" size="md" icon="add" onClick={onCreate}>
          {t('New campaign')}
        </Button>
      }
    />
  );
}
