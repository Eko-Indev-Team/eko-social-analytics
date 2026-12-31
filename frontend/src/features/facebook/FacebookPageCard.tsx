import { Link } from 'react-router-dom';
import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { Skeleton } from '@/components/ui/States';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn, formatCompact, formatNumber } from '@/lib/format';
import { facebookService } from '@/services/facebook';
import type { DashMetric } from '@/types/dashboard';
import type { FacebookPage } from '@/types/facebook';
import { GradientPanel, GradientPanelHeader } from '@/components/ui/GradientPanel';
import { pageStateMeta, useFacebookPage, type FacebookUiState } from './facebookMeta';

export interface FacebookPageCardProps {
  className?: string;
}

/** Glass tile in the progress-tiles look: coloured icon + label, big number (no bar: these numbers have no real share). */
function Stat({ label, value, icon, color }: { label: string; value: string; icon: string; color: string }) {
  return (
    <div className="glass min-w-0 p-3.5">
      <p className="flex items-center gap-1.5 text-[0.875rem] text-text-secondary font-semibold break-words">
        <span aria-hidden className="flex shrink-0" style={{ color }}>
          <Icon name={icon} className="text-[1.125rem]" />
        </span>
        <span className="min-w-0">{label}</span>
      </p>
      <p className={cn('font-heading text-[1.75rem] leading-8 font-extrabold tnum', value === '—' ? 'text-slate-400' : 'text-white')}>{value}</p>
    </div>
  );
}

function ConnectedStats({ page }: { page: FacebookPage }) {
  const t = useT();
  const s = useQuery(`facebook:summary:${page.id}:30`, () => facebookService.summary(page.id, 30), { isEmpty: () => false });
  if (s.status === 'loading') return <Skeleton className="h-14" />;
  if (s.status === 'error' || !s.data) return <p className="text-body-sm text-error">{t('Could not load the Page numbers.')}</p>;
  const m = s.data.metrics;
  // Status-aware: an unavailable number is "—", a partial sum is marked "*"; daily unique reach is never added up.
  const show = (x: DashMetric) => (x.value === null || x.status === 'unavailable' ? '—' : `${formatCompact(x.value)}${x.status === 'partial' ? '*' : ''}`);
  const partial = [m.engagements, m.views].some((x) => x.status === 'partial');
  return (
    <div className="space-y-1">
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
        <Stat icon="group_add" color="#6ee7b7" label={t('Followers')} value={m.followers.value !== null ? show(m.followers) : formatCompact(page.followersCount)} />
        <Stat icon="favorite" color="#f472b6" label={t('Engagements, 30 days')} value={show(m.engagements)} />
        <Stat icon="visibility" color="#7dd3fc" label={t('Media views, 30 days')} value={show(m.views)} />
      </div>
      {partial && <p className="text-[0.6875rem] text-text-tertiary">{t('* Some days are not synced yet.')}</p>}
    </div>
  );
}

const STATE_TEXT: Record<Exclude<FacebookUiState, 'connected'>, string> = {
  not_configured: msg('Facebook is not set up on the server yet.'),
  not_connected: msg('Connect the Eko Facebook Page to see its numbers here.'),
  action_required: msg('Connected. Numbers appear once Meta grants the Page permissions.'),
  expired: msg('The Facebook login has expired. Reconnect it on the Accounts page.'),
};

/**
 * Compact dashboard card for the Facebook Page: followers, 30-day engagements and media views, with a link to
 * /facebook. Without a usable Page it shows the state (not set up, not connected, waiting for Meta, expired) and no
 * numbers.
 */
export function FacebookPageCard({ className }: FacebookPageCardProps) {
  const t = useT();
  const { status, page, state } = useFacebookPage();
  const meta = state ? pageStateMeta[state] : undefined;
  const target = state === 'connected' ? '/facebook' : '/accounts';

  return (
    <GradientPanel className={className} aria-labelledby="fb-card-title">
      <GradientPanelHeader
        brand="facebook"
        titleId="fb-card-title"
        eyebrow={page && state === 'connected' ? t('Facebook Page') : undefined}
        title={page && state === 'connected' ? page.name : t('Facebook Page')}
        subtitle={
          page && state === 'connected' && page.followersCount !== null
            ? t('{count} followers', {
                count: formatNumber(page.followersCount),
              })
            : undefined
        }
        addon={
          (isDemoMode && state === 'connected') || (meta && state !== 'connected') ? (
            <>
              {isDemoMode && state === 'connected' && <DemoBadge />}
              {meta && state !== 'connected' && (
                <Badge tone={meta.tone} icon={meta.icon}>
                  {t(meta.label)}
                </Badge>
              )}
            </>
          ) : undefined
        }
      />

      {status.status === 'loading' ? (
        <Skeleton className="h-14" />
      ) : status.status === 'error' ? (
        <p className="text-body-sm text-error">{t('Could not load the Facebook status.')}</p>
      ) : state === 'connected' && page ? (
        <ConnectedStats page={page} />
      ) : state ? (
        <p className="text-body-sm text-text-secondary">{t(STATE_TEXT[state as Exclude<FacebookUiState, 'connected'>])}</p>
      ) : null}

      <Link to={target} className="mt-auto inline-flex items-center gap-1 min-h-[44px] text-label-sm font-semibold text-white hover:underline self-start">
        {state === 'connected' ? t('Open') : state === 'not_configured' ? t('See accounts') : t('Go to accounts')}
        <Icon name="arrow_forward" className="text-[0.875rem]" />
      </Link>
    </GradientPanel>
  );
}
