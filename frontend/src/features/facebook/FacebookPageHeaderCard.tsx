import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { Avatar } from '@/components/ui/Misc';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { formatNumber } from '@/lib/format';
import type { FacebookPage } from '@/types/facebook';
import { FacebookSyncButton } from './FacebookSyncButton';
import { FacebookMark, facebookUiState, fbCardStyle, fbMix, formatFbDateTime, pageStateMeta } from './facebookMeta';

/** The Page at a glance: picture, name, followers, the connection state, and "Sync now" with the last sync's outcome. */
export function FacebookPageHeaderCard({ page, canPublish }: { page: FacebookPage; canPublish?: boolean }) {
  const t = useT();
  const state = facebookUiState({ configured: true, pages: [page] });
  const meta = pageStateMeta[state];
  return (
    <section className="relative overflow-hidden rounded-2xl border shadow-card p-5" style={fbCardStyle} aria-label={t('Facebook Page')}>
      <span
        aria-hidden
        className="pointer-events-none absolute inset-x-0 top-0 h-[3px]"
        style={{
          background: `linear-gradient(90deg, ${fbMix(70, 'transparent')}, transparent)`,
        }}
      />
      <div className="flex flex-col sm:flex-row sm:items-center gap-4">
        <div className="relative shrink-0">
          <Avatar name={page.name} src={page.pictureUrl ?? undefined} size="lg" className="!w-14 !h-14 text-base" />
          <FacebookMark size={20} className="absolute -bottom-1 -right-1 ring-2 ring-[var(--app-surface)]" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="font-heading text-[1.25rem] font-bold text-text-primary truncate">{page.name}</h2>
            <Badge tone={meta.tone} icon={meta.icon}>
              {t(meta.label)}
            </Badge>
            {isDemoMode && <DemoBadge />}
          </div>
          <div className="text-body-sm text-text-secondary mt-1 flex flex-wrap gap-x-4 gap-y-1">
            {page.category && <span>{page.category}</span>}
            <span className="inline-flex items-center gap-1">
              <Icon name="group" className="text-[1rem]" />
              {t('{count} followers', {
                count: formatNumber(page.followersCount),
              })}
            </span>
            {page.lastSyncedAt && (
              <span className="inline-flex items-center gap-1">
                <Icon name="sync" className="text-[1rem]" />
                {t('Updated {when}', {
                  when: formatFbDateTime(page.lastSyncedAt),
                })}
              </span>
            )}
          </div>
          {page.lastError && <p className="text-[0.75rem] text-error mt-1">{page.lastError}</p>}
          {!page.sync?.active && page.sync?.last?.status === 'failed' && (
            <p className="text-[0.75rem] text-error mt-1" data-testid="fb-sync-failed">
              {t('The last sync failed ({when}): {error}', {
                when: formatFbDateTime(page.sync.last.finishedAt),
                error: page.sync.last.errorMessage ?? page.sync.last.errorCategory ?? t('unknown error'),
              })}
            </p>
          )}
        </div>
        <FacebookSyncButton page={page} canPublish={canPublish} />
        {page.link && (
          <a
            href={page.link}
            target="_blank"
            rel="noopener noreferrer"
            className="text-label-sm font-semibold text-text-primary hover:underline inline-flex items-center gap-1 shrink-0"
          >
            {t('Open on Facebook')} <Icon name="arrow_outward" className="text-[0.875rem]" />
          </a>
        )}
      </div>
    </section>
  );
}
