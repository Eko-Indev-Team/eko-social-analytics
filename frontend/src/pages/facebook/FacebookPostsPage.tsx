import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { DemoBadge } from '@/components/ui/Badge';
import { ErrorState, PageSkeleton, QueryState } from '@/components/ui/States';
import { FacebookPostComposer } from '@/features/facebook/FacebookPostComposer';
import { FacebookPostsTable } from '@/features/facebook/FacebookPostsTable';
import { FacebookPageGate } from '@/features/facebook/FacebookStates';
import { FacebookMark, useFacebookPage } from '@/features/facebook/facebookMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';

/** /facebook/posts: the Page's posts with their numbers, a composer (text, link, picture, schedule) and delete. */
export default function FacebookPostsPage() {
  const t = useT();
  useDocumentTitle(t('Facebook posts'));
  const { can } = useAuth();
  const { status, page, state } = useFacebookPage();
  return (
    <div className="space-y-6 pb-12">
      <PageHeader
        breadcrumbs={[{ label: 'Facebook Page', to: '/facebook' }, { label: 'Posts' }]}
        title={t('Facebook posts')}
        titleAddon={
          <>
            <FacebookMark size={22} />
            {isDemoMode && <DemoBadge />}
          </>
        }
        description={t('Write, schedule and remove posts on the Eko Facebook Page.')}
      />
      <QueryState
        query={status}
        loading={<PageSkeleton kpis={0} />}
        error={(err, retry) => <ErrorState title={t('Could not load the Facebook status')} error={err} onRetry={retry} />}
      >
        {(s) =>
          state === 'connected' && page ? (
            <div className="space-y-6">
              <FacebookPostComposer page={page} status={s} />
              <div className="min-w-0">
                <FacebookPostsTable page={page} canDelete={can('facebook:publish') && s.canPublish !== false} />
              </div>
            </div>
          ) : state && state !== 'connected' ? (
            <FacebookPageGate state={state} page={page} status={s} />
          ) : null
        }
      </QueryState>
    </div>
  );
}
