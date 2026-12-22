import { useState } from 'react';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { invalidateQueries } from '@/hooks/useQuery';
import { msg, useT, type Translate } from '@/i18n/I18nContext';
import { ApiError } from '@/lib/api/client';
import { messagingService } from '@/services/messaging';
import type { InstagramWebhookChange } from '@/types/instagram';

/** AC-P1-23b: the server refuses to unsubscribe an account another workspace also uses; say why instead of "conflict". */
export const SHARED_ACCOUNT_TEXT = msg(
  'Another NADIA workspace also receives this Instagram account’s events. Meta keeps one subscription per app and account, so NADIA leaves it in place for them.',
);

export function webhookErrorText(err: Error, t: Translate): string {
  if (err instanceof ApiError && err.status === 409) {
    const details = (err.body as { error?: { details?: { reason?: string } } } | undefined)?.error?.details;
    if (details?.reason === 'shared_with_another_workspace') return t(SHARED_ACCOUNT_TEXT);
  }
  if (err instanceof ApiError && err.status === 403) return t('Only an Owner or Admin can change subscriptions.');
  return err.message;
}

/**
 * P1-23: subscribe / unsubscribe one Unified-login Instagram account at Meta. The toast repeats Meta's answer (the
 * fields it confirmed); a refusal stays on screen next to the buttons, with the shared-account case explained.
 */
export function useInstagramWebhook(accountId: string) {
  const t = useT();
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);
  const done = (r: InstagramWebhookChange) => {
    setError(null);
    invalidateQueries(`instagram:account:${accountId}`);
    toast(
      r.webhookStatus === 'subscribed'
        ? { tone: 'success', title: t('Meta confirmed the subscription'), description: t('Subscribed fields: {fields}', { fields: r.subscribedFields.join(', ') || '—' }) }
        : { tone: 'success', title: t('Meta stopped delivering events for this account') },
    );
  };
  const opts = { invalidate: ['webhooks:', 'instagram:'], onSuccess: done, onError: (e: Error) => setError(webhookErrorText(e, t)) };
  const subscribe = useMutation(() => messagingService.subscribeInstagram(accountId), opts);
  const unsubscribe = useMutation(() => messagingService.unsubscribeInstagram(accountId), opts);
  return { subscribe, unsubscribe, error, pending: subscribe.isPending || unsubscribe.isPending };
}
