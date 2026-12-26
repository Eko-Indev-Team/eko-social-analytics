import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import type { InstagramConnection } from '@/types/instagram';
import { useInstagramWebhook } from './useInstagramWebhook';

/**
 * P1-23: the account's webhook subscription, shown on its own page. Buttons only for Owners and Admins of a connected
 * Unified-login account; every other case says why there is no button (AC-P1-23b/c).
 */
export function InstagramWebhookPanel({ account }: { account: InstagramConnection }) {
  const t = useT();
  const { can } = useAuth();
  const hook = useInstagramWebhook(account.id);
  const status = account.webhookStatus ?? null;
  const fields = account.webhookFields ?? [];
  const statusText =
    status === 'subscribed'
      ? t('Subscribed fields: {fields}', { fields: fields.join(', ') || '—' })
      : status === 'resubscribe_required'
        ? t('The account was connected again: subscribe again so Meta keeps delivering its events.')
        : status === 'failed'
          ? t('Meta refused the last subscription attempt.')
          : status === 'unsubscribed'
            ? t('Not subscribed: Meta does not deliver this account’s events.')
            : t('No subscription recorded by NADIA');
  const reason = isDemoMode
    ? t('The demonstration workspace never changes subscriptions at Meta.')
    : account.authMode === 'instagram_login'
      ? t("Accounts connected with Instagram Login receive webhooks through the Meta app dashboard's subscription, not from NADIA.")
      : account.status !== 'connected'
        ? t('Reconnect the account before changing its subscription.')
        : !can('accounts:manage')
          ? t('Only an Owner or Admin can change subscriptions.')
          : null;
  return (
    <div className="space-y-2 text-body-sm" data-testid="ig-webhook-card">
        <p className="text-text-secondary" data-testid="ig-webhook-status">{statusText}</p>
        {reason ? (
          <p className="text-text-tertiary" data-testid="ig-webhook-reason">{reason}</p>
        ) : (
          <div className="flex gap-2">
            <Button size="xs" variant="primary" loading={hook.subscribe.isPending} disabled={hook.pending} onClick={() => void hook.subscribe.mutate()} data-testid="ig-webhook-subscribe">
              {status === 'subscribed' ? t('Subscribe again') : t('Subscribe')}
            </Button>
            {status === 'subscribed' && (
              <Button size="xs" variant="secondary" loading={hook.unsubscribe.isPending} disabled={hook.pending} onClick={() => void hook.unsubscribe.mutate()} data-testid="ig-webhook-unsubscribe">
                {t('Unsubscribe')}
              </Button>
            )}
          </div>
        )}
        {hook.error && <p role="alert" className="text-amber-800" data-testid="ig-webhook-error">{hook.error}</p>}
    </div>
  );
}
