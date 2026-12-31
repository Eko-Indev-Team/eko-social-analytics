import { useAuth } from '@/app/AuthContext';
import { LinkButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { FacebookIcon, InstagramIcon } from '@/components/ui/Platform';
import { PageSkeleton } from '@/components/ui/States';
import { SharedPostComposer } from '@/features/publishing/SharedPostComposer';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { facebookService } from '@/services/facebook';
import { instagramPublishingService } from '@/services/instagramPublishing';

/** Create post: write once, post on Facebook, Instagram or both (same endpoints as the two single composers). */
export default function CreatePostPage() {
  const t = useT();
  useDocumentTitle(t('Create post'));
  const { can } = useAuth();
  const wantsFb = can('facebook:publish');
  const wantsIg = can('instagram:publish');
  const fb = useQuery('facebook:status', facebookService.status, { isEmpty: () => false, enabled: wantsFb });
  const ig = useQuery('ig:publish:status', instagramPublishingService.status, { isEmpty: () => false, enabled: wantsIg });
  const loading = (wantsFb && fb.status === 'loading') || (wantsIg && ig.status === 'loading');

  return (
    <div className="space-y-6">
      {/* Banner */}
      <div
        className="relative overflow-hidden rounded-2xl p-6 shadow-card"
        style={{ background: 'linear-gradient(120deg, #0b3d91 0%, #1877F2 35%, #962fbf 68%, #d62976 88%, #fa7e1e 100%)' }}
        data-testid="create-post-banner"
      >
        <span aria-hidden className="pointer-events-none absolute -right-12 -top-16 h-64 w-64 rounded-full bg-white/10 blur-2xl" />
        <span aria-hidden className="pointer-events-none absolute right-40 -bottom-24 h-56 w-56 rounded-full bg-amber-300/20 blur-2xl" />
        <div className="relative flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="text-white">
            <p className="flex items-center gap-1.5 text-[0.6875rem] font-bold uppercase tracking-[0.18em] text-white/75">
              <Icon name="edit_square" className="text-[0.9rem]" />
              {t('Facebook + Instagram')}
            </p>
            <h1 className="mt-1 font-heading text-[1.75rem] font-bold leading-9">{t('Create post')}</h1>
            <p className="mt-1 max-w-xl text-body-sm text-white/85">{t('Write it once. Post it on Facebook, Instagram or both, now or later.')}</p>
          </div>
          <div className="flex items-center gap-4">
            <div aria-hidden className="relative hidden h-16 w-28 sm:block">
              <span className="absolute left-0 top-1 flex h-14 w-14 -rotate-6 items-center justify-center rounded-2xl bg-white/95 shadow-xl">
                <FacebookIcon className="h-9 w-9" />
              </span>
              <span className="absolute left-12 top-0 flex h-14 w-14 rotate-6 items-center justify-center rounded-2xl bg-white/95 shadow-xl">
                <InstagramIcon className="h-9 w-9" />
              </span>
            </div>
            <LinkButton to="/publishing/calendar" icon="calendar_month" className="bg-white/15 text-white border-white/30 hover:bg-white/25">
              {t('Open calendar')}
            </LinkButton>
          </div>
        </div>
      </div>

      {loading ? (
        <PageSkeleton kpis={0} />
      ) : (
        <SharedPostComposer
          facebook={fb.data ?? null}
          facebookError={fb.status === 'error'}
          instagram={ig.data ?? null}
          instagramError={ig.status === 'error'}
        />
      )}
    </div>
  );
}
