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
import { FacebookMark, fbCardStyle, fbMix, pageStateMeta, useFacebookPage, type FacebookUiState } from './facebookMeta';

export interface FacebookPageCardProps {
  className?: string;
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <p className="text-[0.6875rem] text-text-tertiary font-medium truncate">{label}</p>
      <p className="font-heading text-[1.375rem] leading-7 font-bold text-text-primary tnum">{value}</p>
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
      <div className="grid grid-cols-3 gap-3">
        <Stat label={t('Followers')} value={m.followers.value !== null ? show(m.followers) : formatCompact(page.followersCount)} />
        <Stat label={t('Engagements, 30 days')} value={show(m.engagements)} />
        <Stat label={t('Media views, 30 days')} value={show(m.views)} />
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
    <section
      className={cn('relative overflow-hidden rounded-xl border shadow-card p-5 flex flex-col gap-4', className)}
      style={fbCardStyle}
      aria-labelledby="fb-card-title"
    >
      <span
        aria-hidden
        className="pointer-events-none absolute inset-x-0 top-0 h-[3px]"
        style={{
          background: `linear-gradient(90deg, ${fbMix(70, 'transparent')}, transparent)`,
        }}
      />
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <FacebookMark size={22} />
          <div className="min-w-0">
            <h2 id="fb-card-title" className="font-heading text-[1.0625rem] font-semibold text-text-primary truncate">
              {page && state === 'connected' ? page.name : t('Facebook Page')}
            </h2>
            {page && state === 'connected' && page.followersCount !== null && (
              <p className="text-[0.6875rem] text-text-tertiary">
                {t('{count} followers', {
                  count: formatNumber(page.followersCount),
                })}
              </p>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {isDemoMode && state === 'connected' && <DemoBadge />}
          {meta && state !== 'connected' && (
            <Badge tone={meta.tone} icon={meta.icon}>
              {t(meta.label)}
            </Badge>
          )}
        </div>
      </div>

      {status.status === 'loading' ? (
        <Skeleton className="h-14" />
      ) : status.status === 'error' ? (
        <p className="text-body-sm text-error">{t('Could not load the Facebook status.')}</p>
      ) : state === 'connected' && page ? (
        <ConnectedStats page={page} />
      ) : state ? (
        <p className="text-body-sm text-text-secondary">{t(STATE_TEXT[state as Exclude<FacebookUiState, 'connected'>])}</p>
      ) : null}

      <Link to={target} className="mt-auto inline-flex items-center gap-1 text-label-sm font-semibold text-text-primary hover:underline self-start">
        {state === 'connected' ? t('Open') : state === 'not_configured' ? t('See accounts') : t('Go to accounts')}
        <Icon name="arrow_forward" className="text-[0.875rem]" />
      </Link>
    </section>
  );
}
