import { useEffect, useRef, useState } from 'react';
import { CredentialHealthLine, PageSyncLine } from '@/features/connections/CredentialHealthLine';
import { Link, useSearchParams } from 'react-router-dom';
import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { useIntegrationReadOnly } from '@/components/layout/IntegrationModeBanner';
import { Avatar, Notice } from '@/components/ui/Misc';
import { DisconnectDialog, GrantHistory, refreshGrants } from '@/features/accounts/GrantRemoval';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { invalidateQueries } from '@/hooks/useQuery';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { formatNumber } from '@/lib/format';
import { FACEBOOK_QUERY_PREFIX, facebookService } from '@/services/facebook';
import type { FacebookPage } from '@/types/facebook';
import { LeadFormsPanel } from './LeadFormsPanel';
import { SelectedAdAccounts } from './SelectedAdAccounts';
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
          <CredentialHealthLine health={page.credentialHealth} />
          <PageSyncLine sync={page.sync} />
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
const PAGE_ONLY = 'page-only';
const WEBHOOK_LABELS: Record<string, string> = {
  subscribed: 'Subscribed', resubscribe_required: 'Renew after reauthorization', unsubscribed: 'Not subscribed', failed: 'Subscription failed',
};

export function FacebookConnectSection() {
  const t = useT();
  const toast = useToast();
  const { status, state } = useFacebookPage();
  const canManage = useCanManageFacebook(status.data);
  const readOnly = useIntegrationReadOnly(); // Wave 0 B5: the server refuses webhook (un)subscription; say so here
  const { connect, connecting } = useFacebookConnect();
  const callback = useFacebookCallback();
  const [toDisconnect, setToDisconnect] = useState<FacebookPage | null>(null);
  const pages = (status.data?.pages ?? []).filter((p) => p.status !== 'disconnected');

  const disconnect = useMutation((id: string, suffix: string) => facebookService.disconnect(id, suffix), {
    invalidate: [FACEBOOK_QUERY_PREFIX],
    onSuccess: () => {
      setToDisconnect(null);
      refreshGrants();
      toast({
        tone: isDemoMode ? 'demo' : 'success',
        title: t('Facebook Page disconnected'),
        description: isDemoMode ? t('Sample data only. Reload the page to bring the sample Page back.') : t('Its saved login was deleted.'),
      });
    },
    onError: (e) => {
      setToDisconnect(null);
      refreshGrants();
      toast({
        tone: 'error',
        title: t('Could not disconnect the Page'),
        description: e.message,
      });
    },
  });

  const business = status.data?.business;
  const businessMode = status.data?.authTokenType === 'system_user';
  const [pageChoice, setPageChoice] = useState('');
  const [adChoice, setAdChoice] = useState('');
  const [confirmBusinessDisconnect, setConfirmBusinessDisconnect] = useState(false);
  const pageId = pageChoice || business?.pageId || '';
  // PAGE_ONLY: organic features without an ad account (Page-only Meta configurations grant no ads permission).
  const adAccountId = adChoice || business?.adAccountId || (business?.pageId ? PAGE_ONLY : '');
  const [identityChoice, setIdentityChoice] = useState<string | null>(null);
  const identityId = identityChoice ?? business?.instagramActorId ?? '';
  const [pixelChoice, setPixelChoice] = useState<string | null>(null);
  const pixelId = pixelChoice ?? business?.pixelId ?? '';
  const onBusinessError = (error: Error) => toast({ tone: 'error', title: t('Facebook business connection'), description: error.message });
  const saveAssets = useMutation(
    () => facebookService.selectBusinessAssets(pageId, adAccountId === PAGE_ONLY ? null : adAccountId), {
      invalidate: [FACEBOOK_QUERY_PREFIX], onSuccess: () => { setPageChoice(''); setAdChoice(''); }, onError: onBusinessError,
    });
  const addPage = useMutation((id: string) => facebookService.addBusinessPage(id), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onError: onBusinessError,
  });
  const refreshIdentities = useMutation(() => facebookService.instagramIdentities(), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onError: onBusinessError,
  });
  const saveIdentity = useMutation(() => facebookService.selectInstagramIdentity(identityId || null), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onSuccess: () => setIdentityChoice(null), onError: onBusinessError,
  });
  const refreshPixels = useMutation(() => facebookService.pixels(), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onError: onBusinessError,
  });
  const savePixel = useMutation(() => facebookService.selectPixel(pixelId || null), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onSuccess: () => setPixelChoice(null), onError: onBusinessError,
  });
  const unsubscribe = useMutation(() => facebookService.unsubscribeBusinessPage(), {
    invalidate: [FACEBOOK_QUERY_PREFIX],
    onSuccess: () => toast({ tone: 'success', title: t('Facebook webhook subscription removed') }), onError: onBusinessError,
  });
  const disconnectBusiness = useMutation((suffix: string) => facebookService.disconnectBusiness(suffix), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onSuccess: () => { setConfirmBusinessDisconnect(false); refreshGrants(); }, onError: onBusinessError,
  });
  const validateBusiness = useMutation(() => facebookService.validateBusiness(), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onError: onBusinessError,
  });
  const subscribe = useMutation(() => facebookService.subscribeBusinessPage(), {
    invalidate: [FACEBOOK_QUERY_PREFIX],
    onSuccess: () => toast({ tone: 'success', title: t('Facebook webhook subscription saved') }), onError: onBusinessError,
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
            {businessMode ? t(business ? 'Reauthorize Facebook business' : 'Connect Facebook business')
              : pages.length ? t('Connect another Page') : t('Connect Facebook Page')}
          </Button>
        )}
      </div>

      <div className="p-5 space-y-4">
        {business && (
          <section className="space-y-3 rounded-lg border border-border-strong bg-surface-card p-4" aria-label={t('Facebook business connection')}>
            <h3 className="font-semibold">{t('Facebook business connection')}</h3>
            <p className="text-body-sm text-text-secondary">{business.businessId} · {business.status}</p>
            <CredentialHealthLine health={business.credentialHealth} />
            {business.missingScopes.length > 0 && business.status === 'connected' && (
              <p className="text-body-sm text-text-secondary">{t('Missing permissions')}: {business.missingScopes.join(', ')}</p>
            )}
            {business.status === 'connected' && canManage && (
              <>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="text-body-sm">{t('Facebook Page')}
                    <select className="mt-1 w-full rounded-md border-border-strong bg-surface-canvas" value={pageId}
                      onChange={(event) => setPageChoice(event.target.value)}>
                      <option value="">{t('Select a Page')}</option>
                      {business.pages.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                    </select>
                  </label>
                  <label className="text-body-sm">{t('Ad account')}
                    <select className="mt-1 w-full rounded-md border-border-strong bg-surface-canvas" value={adAccountId}
                      onChange={(event) => setAdChoice(event.target.value)}>
                      <option value="">{t('Select an ad account')}</option>
                      <option value={PAGE_ONLY}>{t('No ad account (Page only)')}</option>
                      {business.adAccounts.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                    </select>
                  </label>
                </div>
                {business.pageId && !business.adsAvailable && (
                  <p className="text-body-sm text-text-secondary" data-testid="facebook-page-only">
                    {t('Page only: posts, comments and insights work; Ads need an authorized ad account.')}
                  </p>
                )}
                <SelectedAdAccounts business={business} canManage={canManage} />
                <div className="space-y-2 rounded-md border border-border-strong p-3" aria-label={t('Selected Pages')}>
                  <p className="text-body-sm font-medium">{t('Selected Pages')}</p>
                  {business.pages.map((asset) => {
                    const selected = business.selectedPages?.some((page) => page.id === asset.id) ?? asset.id === business.pageId;
                    return (
                      <div key={asset.id} className="flex items-center justify-between gap-3 text-body-sm">
                        <span>{asset.name}{selected ? ` · ${t('Selected')}` : ''}</span>
                        {!selected && <Button size="sm" variant="ghost" loading={addPage.isPending}
                          onClick={() => void addPage.mutate(asset.id)}>{t('Add Page')}</Button>}
                      </div>
                    );
                  })}
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button variant="primary" disabled={!pageId || !adAccountId} loading={saveAssets.isPending}
                    onClick={() => void saveAssets.mutate()}>{t('Save assets')}</Button>
                  <Button variant="ghost" loading={validateBusiness.isPending}
                    onClick={() => void validateBusiness.mutate()}>{t('Check Facebook authorization')}</Button>
                  {business.pageId && business.scopes.includes('pages_manage_metadata') && (
                    <Button variant="ghost" loading={subscribe.isPending} disabled={readOnly}
                      onClick={() => void subscribe.mutate()}>
                      {t(business.pageWebhookStatus === 'resubscribe_required' ? 'Renew Page webhook subscription' : 'Subscribe Page to webhooks')}
                    </Button>
                  )}
                  {business.pageWebhookStatus === 'subscribed' && (
                    <Button variant="ghost" loading={unsubscribe.isPending} disabled={readOnly}
                      onClick={() => void unsubscribe.mutate()}>{t('Remove Page webhook subscription')}</Button>
                  )}
                </div>
                {(business.pageWebhookStatus || readOnly) && (
                  <p className="text-body-sm text-text-secondary" data-testid="facebook-webhook-status">
                    {t('Page webhooks')}: {business.pageWebhookStatus
                      ? t(WEBHOOK_LABELS[business.pageWebhookStatus] ?? business.pageWebhookStatus)
                      : t('Not subscribed by NADIA')}
                  </p>
                )}
                {business.pageId && readOnly && (
                  <p className="text-body-sm text-text-secondary" data-testid="facebook-webhook-read-only">
                    {t('Read-only mode: NADIA does not subscribe or unsubscribe webhooks. A subscription already set up at Meta stays as it is.')}
                  </p>
                )}
                {business.adsAvailable && business.scopes.includes('ads_management') && (
                  <div className="flex flex-wrap items-end gap-2">
                    <label className="text-body-sm">{t('Instagram account for ads')}
                      <select className="mt-1 w-full rounded-md border-border-strong bg-surface-canvas" value={identityId}
                        onChange={(event) => setIdentityChoice(event.target.value)}>
                        <option value="">{t('None (ads name only the Page)')}</option>
                        {(business.instagramIdentities ?? []).map((identity) => (
                          <option key={identity.id} value={identity.id}>{identity.username ? `@${identity.username}` : identity.id}</option>
                        ))}
                      </select>
                    </label>
                    <Button variant="ghost" loading={refreshIdentities.isPending}
                      onClick={() => void refreshIdentities.mutate()}>{t('Find linked Instagram account')}</Button>
                    <Button variant="primary" disabled={identityId === (business.instagramActorId ?? '')} loading={saveIdentity.isPending}
                      onClick={() => void saveIdentity.mutate()}>{t('Save Instagram identity')}</Button>
                  </div>
                )}
                {business.adsAvailable && canManage && (
                  <div className="flex flex-wrap items-end gap-2" data-testid="facebook-pixel">
                    <label className="text-body-sm">{t('Pixel for website-conversion ads')}
                      <select className="mt-1 w-full rounded-md border-border-strong bg-surface-canvas" value={pixelId}
                        onChange={(event) => setPixelChoice(event.target.value)}>
                        <option value="">{t('None (website-conversion ads unavailable; lead-form ads still work)')}</option>
                        {(business.pixels ?? []).map((pixel) => (
                          <option key={pixel.id} value={pixel.id}>{pixel.name}</option>
                        ))}
                      </select>
                    </label>
                    <Button variant="ghost" loading={refreshPixels.isPending}
                      onClick={() => void refreshPixels.mutate()}>{t('Find Pixels of this ad account')}</Button>
                    <Button variant="primary" disabled={pixelId === (business.pixelId ?? '')} loading={savePixel.isPending}
                      onClick={() => void savePixel.mutate()}>{t('Save Pixel')}</Button>
                  </div>
                )}
              </>
            )}
            <LeadFormsPanel business={business} canManage={canManage} demo={isDemoMode} />
            {canManage && business.status !== 'disconnected' && (
              confirmBusinessDisconnect ? <DisconnectDialog kind="facebook_business" id="current"
                title={t('Disconnect Facebook business')} close={() => setConfirmBusinessDisconnect(false)}
                busy={disconnectBusiness.isPending} confirm={suffix => void disconnectBusiness.mutate(suffix)} />
              : <Button variant="ghost" onClick={() => setConfirmBusinessDisconnect(true)}>{t('Disconnect Facebook business')}</Button>
            )}
          </section>
        )}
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

      {canManage && <GrantHistory />}
      {toDisconnect && <DisconnectDialog kind="facebook_page" id={toDisconnect.id}
        title={t('Disconnect {name}?', { name: toDisconnect.name })} close={() => setToDisconnect(null)}
        busy={disconnect.isPending} confirm={suffix => void disconnect.mutate(toDisconnect.id, suffix)} />}
    </section>
  );
}
