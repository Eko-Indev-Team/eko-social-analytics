import { PageHeader } from '@/components/layout/PageHeader';
import { LinkButton } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Icon } from '@/components/ui/Icon';
import { EmptyState, ErrorState, PageSkeleton, QueryState, Skeleton } from '@/components/ui/States';
import { Kpi, PeriodLine } from '@/features/dashboard/live/LiveDashboard';
import { FacebookGrowthChart } from '@/features/facebook/FacebookGrowthChart';
import { FacebookPageHeaderCard } from '@/features/facebook/FacebookPageHeaderCard';
import { FacebookPageGate } from '@/features/facebook/FacebookStates';
import { FacebookMark, formatFbDateTime, useFacebookPage } from '@/features/facebook/facebookMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { formatCompact, formatNumber } from '@/lib/format';
import { facebookService } from '@/services/facebook';
import type { FacebookPage as FbPage, FacebookPost, FacebookSummary } from '@/types/facebook';

const engagementOf = (p: FacebookPost) => p.engagedUsers ?? (p.likes ?? 0) + (p.comments ?? 0) + (p.shares ?? 0);

/**
 * The Page's KPIs over one explicit period (complete days, workspace timezone), with the live dashboard's rules:
 * a missing number says why, a partial sum says so, and daily unique reach is never added up (so there is no
 * period engagement rate). Page media views are views, not impressions.
 */
function Kpis({ s }: { s: FacebookSummary }) {
  const m = s.metrics;
  const signed = (v: number) => `${v >= 0 ? '+' : '−'}${formatNumber(Math.abs(v))}`;
  return (
    <div className="space-y-2">
      <PeriodLine period={s.period} />
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-4">
        <Kpi testId="fb-kpi-followers" label={msg('Followers')} icon="group" tone="facebook" metric={m.followers} format={formatCompact} />
        <Kpi testId="fb-kpi-net-followers" label={msg('Follower change')} icon="trending_up" tone="success" metric={m.netFollowers} format={signed}
          hint={msg('New followers minus unfollows over the period. Shown only when every day was reported.')} />
        <Kpi testId="fb-kpi-reach" label={msg('People reached')} icon="visibility" tone="teal" metric={m.reach}
          hint={msg('Reach is reported per day; see the daily chart.')} />
        <Kpi testId="fb-kpi-views" label={msg('Media views')} icon="play_circle" tone="ai" metric={m.views} format={formatCompact}
          hint={msg('Views of the Page\'s posts and media. Views are not impressions.')} />
        <Kpi testId="fb-kpi-engagements" label={msg('Engagements')} icon="thumb_up" tone="success" metric={m.engagements} format={formatCompact}
          hint={msg('Reactions, comments, shares and clicks on the Page and its posts.')} />
        <Kpi testId="fb-kpi-page-views" label={msg('Page views')} icon="pageview" tone="gold" metric={m.pageViews} format={formatCompact} />
      </div>
    </div>
  );
}

function TopPosts({ pageId }: { pageId: string }) {
  const t = useT();
  const q = useQuery(`facebook:posts:${pageId}:published:1`, () => facebookService.posts(pageId, 'published', 1), { isEmpty: (d) => d.items.length === 0 });
  return (
    <Card className="p-5 space-y-4">
      <CardHeader
        title={t('Top posts')}
        subtitle={t('Most engaging recent posts')}
        actions={
          <LinkButton to="/facebook/posts" size="xs" iconRight="arrow_forward">
            {t('All posts')}
          </LinkButton>
        }
      />
      <QueryState
        query={q}
        loading={<Skeleton className="h-48" />}
        empty={<EmptyState icon="article" title={t('No posts yet')} description={t('Published posts appear here with their numbers.')} className="py-8" />}
        error={(err, retry) => <ErrorState title={t('Could not load posts')} error={err} onRetry={retry} />}
      >
        {(d) => (
          <ol className="divide-y divide-border-subtle">
            {[...d.items]
              .sort((a, b) => engagementOf(b) - engagementOf(a))
              .slice(0, 5)
              .map((p, i) => (
                <li key={p.id} className="py-3 flex items-start gap-3">
                  <span className="w-6 h-6 rounded-full bg-surface-card-subtle border border-border-strong text-[0.6875rem] font-bold text-text-secondary flex items-center justify-center shrink-0 mt-0.5">
                    {i + 1}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-body-sm text-text-primary line-clamp-2">{p.message ?? t('(no text)')}</p>
                    <p className="text-[0.6875rem] text-text-tertiary mt-0.5">{formatFbDateTime(p.createdTime)}</p>
                  </div>
                  <div className="text-right shrink-0">
                    <p className="text-body-sm font-semibold text-text-primary tnum">{formatCompact(p.reach)}</p>
                    <p className="text-[0.6875rem] text-text-tertiary">
                      {t('{count} engaged', {
                        count: formatCompact(engagementOf(p)),
                      })}
                    </p>
                  </div>
                  {p.permalink && (
                    <a
                      href={p.permalink}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-text-tertiary hover:text-text-primary mt-0.5"
                      aria-label={t('View on Facebook')}
                    >
                      <Icon name="arrow_outward" className="text-[1rem]" />
                    </a>
                  )}
                </li>
              ))}
          </ol>
        )}
      </QueryState>
    </Card>
  );
}

function ConnectedBody({ page, canPublish }: { page: FbPage; canPublish?: boolean }) {
  const t = useT();
  const summary = useQuery(`facebook:summary:${page.id}:30`, () => facebookService.summary(page.id, 30), { isEmpty: () => false });
  return (
    <div className="space-y-6">
      <FacebookPageHeaderCard page={page} canPublish={canPublish} />
      <QueryState
        query={summary}
        loading={<PageSkeleton kpis={6} />}
        error={(err, retry) => <ErrorState title={t('Could not load the Page numbers')} error={err} onRetry={retry} />}
      >
        {(s) => (
          <div className="space-y-6">
            <Kpis s={s} />
            <div className="grid gap-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
              <section className="bg-surface-card border border-border-strong rounded-xl shadow-card p-5 min-w-0" aria-labelledby="fb-growth-title">
                <h2 id="fb-growth-title" className="font-heading text-[1.0625rem] font-semibold text-text-primary">
                  {t('Growth, day by day')}
                </h2>
                <p className="text-body-sm text-text-secondary">{t('Followers and people reached, day by day')}</p>
                <div className="pt-4">
                  {s.daily.length > 0 ? (
                    <FacebookGrowthChart daily={s.daily} />
                  ) : (
                    <div className="h-64 flex items-center justify-center text-body-sm text-text-secondary">
                      {t('No daily numbers yet. They appear after the first sync.')}
                    </div>
                  )}
                </div>
              </section>
              <TopPosts pageId={page.id} />
            </div>
          </div>
        )}
      </QueryState>
      {isDemoMode && <p className="text-label-sm text-text-tertiary">{t('Sample data, not from Facebook.')}</p>}
    </div>
  );
}

/** /facebook: the Eko Facebook Page at a glance (followers, reach, engagement, growth and top posts). */
export default function FacebookPage() {
  const t = useT();
  useDocumentTitle(t('Facebook Page'));
  const { status, page, state } = useFacebookPage();
  return (
    <div className="space-y-6 pb-12">
      <PageHeader
        title={t('Facebook Page')}
        titleAddon={<FacebookMark size={22} />}
        description={t('Followers, reach and engagement of the Eko Facebook Page.')}
        actions={
          state === 'connected' ? (
            <>
              <LinkButton to="/comments?platform=facebook" icon="chat_bubble">
                {t('Comments')}
              </LinkButton>
              <LinkButton to="/facebook/posts" variant="primary" icon="edit_square">
                {t('Posts')}
              </LinkButton>
            </>
          ) : undefined
        }
      />
      <QueryState
        query={status}
        loading={<PageSkeleton kpis={6} />}
        error={(err, retry) => <ErrorState title={t('Could not load the Facebook status')} error={err} onRetry={retry} />}
      >
        {(s) =>
          state === 'connected' && page ? (
            <ConnectedBody page={page} canPublish={s.canPublish} />
          ) : state && state !== 'connected' ? (
            <FacebookPageGate state={state} page={page} status={s} />
          ) : null
        }
      </QueryState>
    </div>
  );
}
