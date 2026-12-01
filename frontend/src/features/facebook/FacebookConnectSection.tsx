import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { Avatar, Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { invalidateQueries } from '@/hooks/useQuery';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { formatNumber } from '@/lib/format';
import { FACEBOOK_QUERY_PREFIX, facebookService } from '@/services/facebook';
import type { FacebookPage } from '@/types/facebook';
import { SetupGuideLink, useCanManageFacebook, useFacebookConnect } from './FacebookStates';
import { FacebookMark, facebookCallbackReasons, facebookUiState, fbCardStyle, formatFbDateTime, pageStateMeta, useFacebookPage } from './facebookMeta';

/** Handles the redirect back from Facebook (`/accounts?facebook=connected|error&reason=…`) once. */
function useFacebookCallback() {
  const t = useT();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const handled = useRef(false);
  const [error, setError] = useState<{ title: string; detail: string } | null>(null);
  useEffect(() => {
    const outcome = params.get('facebook');
    if (!outcome || handled.current) return;
    handled.current = true;
    const reason = params.get('reason') ?? 'authorization_failed';
    const next = new URLSearchParams(params);
    ['facebook', 'reason', 'pages'].forEach((k) => next.delete(k));
    setParams(next, { replace: true });
    if (outcome === 'connected') {
      invalidateQueries(FACEBOOK_QUERY_PREFIX);
      toast({
        tone: 'success',
        title: t('Facebook Page connected'),
        description: t('The first sync has started in the background.'),
      });
    } else {
      setError(facebookCallbackReasons[reason] ?? facebookCallbackReasons.authorization_failed);
    }
  }, [params, setParams, toast, t]);
  return { error, dismiss: () => setError(null) };
}

function PageRow({
  page,
  canManage,
  onDisconnect,
  onReconnect,
  reconnecting,
}: {
  page: FacebookPage;
  canManage: boolean;
  onDisconnect: () => void;
  onReconnect: () => void;
  reconnecting: boolean;
}) {
  const t = useT();
  const state = facebookUiState({ configured: true, pages: [page] });
  const meta = pageStateMeta[state];
  return (
    <li className="p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
      <div className="flex items-center gap-3 min-w-0">
        <div className="relative shrink-0">
          <Avatar name={page.name} src={page.pictureUrl ?? undefined} />
          <FacebookMark size={14} className="absolute -bottom-1 -right-1 ring-2 ring-[var(--app-surface)]" />
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <Link to="/facebook" className="font-semibold text-text-primary hover:underline">
              {page.name}
            </Link>
            <Badge tone={meta.tone} icon={meta.icon}>
              {t(meta.label)}
            </Badge>
          </div>
          <div className="text-[0.75rem] text-text-secondary mt-0.5 flex flex-wrap gap-x-3">
            {page.category && <span>{page.category}</span>}
            <span>
              {t('Followers: {count}', {
                count: page.followersCount === null ? t('not returned') : formatNumber(page.followersCount),
              })}
            </span>
            {page.lastSyncedAt && (
              <span>
                {t('Updated {when}', {
                  when: formatFbDateTime(page.lastSyncedAt),
                })}
              </span>
            )}
          </div>
          {state === 'action_required' && (
            <p className="text-[0.75rem] text-text-secondary mt-1">
              {t('Meta has not granted the Page permissions yet. Numbers appear once it does.')}
              {page.missingScopes && page.missingScopes.length > 0 && <span className="font-mono"> ({page.missingScopes.join(', ')})</span>} <SetupGuideLink />
            </p>
          )}
          {state === 'expired' && (
            <p className="text-[0.75rem] text-error mt-1">{t('The Facebook login has expired. Reconnect to keep the numbers up to date.')}</p>
          )}
          {page.lastError && state !== 'expired' && <p className="text-[0.75rem] text-error mt-1">{page.lastError}</p>}
        </div>
      </div>
      <div className="flex items-center gap-2 flex-wrap shrink-0">
        {state === 'expired' && canManage && (
          <Button variant="primary" icon="key" loading={reconnecting} onClick={onReconnect}>
            {t('Reconnect')}
          </Button>
        )}
        {state === 'connected' && (
          <Link
            to="/facebook"
            className="h-8 px-3 inline-flex items-center rounded-lg border border-border-strong text-label-sm font-semibold text-text-primary hover:bg-surface-canvas"
          >
            {t('View data')}
          </Link>
        )}
        {canManage && (
          <Button variant="ghost" icon="link_off" onClick={onDisconnect}>
            {t('Disconnect')}
          </Button>
        )}
      </div>
    </li>
  );
}

/**
 * Accounts page → "Facebook Page" section, next to the Instagram connections. Admin+ connect, reconnect and
 * disconnect. States: not set up on the server, not connected, waiting for Meta permission, expired, connected.
 */
export function FacebookConnectSection() {
  const t = useT();
  const toast = useToast();
  const { status, state } = useFacebookPage();
  const canManage = useCanManageFacebook(status.data);
  const { connect, connecting } = useFacebookConnect();
  const callback = useFacebookCallback();
  const [toDisconnect, setToDisconnect] = useState<FacebookPage | null>(null);
  const pages = (status.data?.pages ?? []).filter((p) => p.status !== 'disconnected');

  const disconnect = useMutation((id: string) => facebookService.disconnect(id), {
    invalidate: [FACEBOOK_QUERY_PREFIX],
    onSuccess: () => {
      setToDisconnect(null);
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: t('Facebook Page disconnected'),
        description: isDemoMode ? t('Sample data only. Reload the page to bring the sample Page back.') : t('Its saved login was deleted.'),
      });
    },
    onError: (e) => {
      setToDisconnect(null);
      toast({
        tone: 'error',
        title: t('Could not disconnect the Page'),
        description: e.message,
      });
    },
  });

  const showConnect = status.data?.configured && !isDemoMode;

  return (
    <section className="border rounded-xl shadow-card" style={fbCardStyle} aria-labelledby="fb-connect-heading">
      <div className="px-5 pt-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <FacebookMark size={20} />
            <h2 id="fb-connect-heading" className="font-heading text-[1.0625rem] font-semibold text-text-primary">
              {t('Facebook Page')}
            </h2>
            {isDemoMode && <DemoBadge />}
          </div>
          <p className="text-body-sm text-text-secondary mt-0.5">
            {t('Followers, posts and comments of the Eko Facebook Page. Uses Facebook Login for Business.')}
          </p>
        </div>
        {showConnect && (
          <Button
            variant="primary"
            size="md"
            icon="add_link"
            onClick={() => void connect()}
            loading={connecting}
            disabled={!canManage}
            title={canManage ? undefined : t('Only owners and admins can connect a Facebook Page.')}
          >
            {pages.length ? t('Connect another Page') : t('Connect Facebook Page')}
          </Button>
        )}
      </div>

      <div className="p-5 space-y-4">
        {callback.error && (
          <div className="flex items-start justify-between gap-3 p-3 rounded-lg border border-error/30 bg-error-container/40" role="alert">
            <div>
              <p className="font-semibold text-text-primary text-body-sm">{t(callback.error.title)}</p>
              <p className="text-body-sm text-text-secondary">{t(callback.error.detail)}</p>
            </div>
            <button type="button" aria-label={t('Dismiss')} onClick={callback.dismiss} className="text-text-secondary hover:text-text-primary">
              <Icon name="close" />
            </button>
          </div>
        )}
        {status.status === 'loading' ? (
          <Skeleton className="h-16" />
        ) : status.error ? (
          <ErrorState title={t('Could not load the Facebook status')} error={status.error} onRetry={status.refetch} />
        ) : state === 'not_configured' ? (
          <Notice tone="warning" title={t('Facebook is not set up on this server')}>
            {canManage ? (
              <>
                {t('An admin needs to add these server settings:')}{' '}
                <span className="font-mono text-[0.75rem]">
                  {(status.data?.missingConfig?.length ? status.data.missingConfig : ['FACEBOOK_APP_ID', 'FACEBOOK_APP_SECRET']).join(', ')}
                </span>{' '}
                <SetupGuideLink />
              </>
            ) : (
              t('Ask an Owner or Admin to set up the Facebook app on the server.')
            )}
          </Notice>
        ) : pages.length === 0 ? (
          <div className="flex items-center gap-3 text-body-sm text-text-secondary flex-wrap">
            <Badge tone={pageStateMeta.not_connected.tone} icon={pageStateMeta.not_connected.icon}>
              {t(pageStateMeta.not_connected.label)}
            </Badge>
            <span>
              {canManage
                ? t('No Facebook Page connected yet. Connect the Eko Page to see its numbers.')
                : t('No Facebook Page connected yet. Ask an owner or admin to connect it.')}
            </span>
          </div>
        ) : (
          <ul className="divide-y divide-border-subtle border border-border-strong rounded-lg bg-surface-card">
            {pages.map((p) => (
              <PageRow
                key={p.id}
                page={p}
                canManage={canManage}
                onDisconnect={() => setToDisconnect(p)}
                onReconnect={() => void connect()}
                reconnecting={connecting}
              />
            ))}
          </ul>
        )}
      </div>

      <Modal
        open={!!toDisconnect}
        onClose={() => setToDisconnect(null)}
        icon="link_off"
        size="sm"
        title={t('Disconnect {name}?', { name: toDisconnect?.name ?? '' })}
        footer={
          <>
            <Button onClick={() => setToDisconnect(null)}>{t('Cancel')}</Button>
            <Button variant="danger" icon="link_off" loading={disconnect.isPending} onClick={() => toDisconnect && void disconnect.mutate(toDisconnect.id)}>
              {t('Yes, disconnect')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">
          {t('SocialBoard stops reading this Page and deletes its saved login. Nothing changes on Facebook. You can connect it again later.')}
        </p>
      </Modal>
    </section>
  );
}
