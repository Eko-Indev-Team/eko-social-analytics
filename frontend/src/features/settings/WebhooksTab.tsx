import { useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Select } from '@/components/ui/Controls';
import { PlatformBadge } from '@/components/ui/Platform';
import { EmptyState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { messagingService, type WebhookEventFilters } from '@/services/messaging';
import type { MessagingPlatform, WebhookEventStatus, WebhookSubscription } from '@/types/messaging';

const STATUSES: WebhookEventStatus[] = ['queued', 'processing', 'retrying', 'processed', 'ignored', 'failed'];
const STATUS_LABEL: Record<WebhookEventStatus, string> = {
  queued: msg('Queued'),
  processing: msg('Processing'),
  retrying: msg('Retrying'),
  processed: msg('Processed'),
  ignored: msg('Ignored'),
  failed: msg('Failed'),
};
const FIELDS = ['messages', 'comments', 'feed', 'leadgen', 'mentions'];

/** Subscription refusal codes from `/webhooks/status` → a translated explanation. */
const REFUSAL: Record<string, string> = {
  endpoint_not_configured: msg('This server has no webhook verify token or app secret for this Meta app, so Meta cannot deliver events.'),
  demo_workspace: msg('The demonstration workspace never changes subscriptions at Meta.'),
  integration_read_only: msg('NADIA is in read-only integration mode: subscriptions are not changed from here.'),
  connection_unavailable: msg('Reconnect the account before changing its subscription.'),
  permission: msg('Only an Owner or Admin can change subscriptions.'),
  instagram_login_dashboard: msg("Accounts connected with Instagram Login receive webhooks through the Meta app dashboard's subscription, not from NADIA."),
};

function when(iso: string | null) {
  return iso ? new Date(iso).toLocaleString() : '—';
}

function SubscriptionRow({ s }: { s: WebhookSubscription }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const opts = { invalidate: ['webhooks:'], onSuccess: () => toast({ tone: 'success' as const, title: t('Subscription updated') }) };
  const subscribe = useMutation(() => messagingService.subscribeInstagram(s.account ?? ''), opts);
  const unsubscribe = useMutation(() => messagingService.unsubscribeInstagram(s.account ?? ''), opts);
  const subscribed = s.subscribedFields.length > 0;
  return (
    <li className="py-3 flex flex-wrap items-start gap-3 border-b border-border-subtle last:border-0">
      <PlatformBadge platform={s.source} iconOnly />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="text-body-sm font-semibold text-text-primary">{s.accountLabel || t('Unnamed account')}</p>
        <p className="text-label-sm text-text-secondary">
          {subscribed ? t('Subscribed fields: {fields}', { fields: s.subscribedFields.join(', ') }) : t('No subscription recorded by NADIA')}
          {' · '}
          {s.messagingFieldSubscribed ? t('Messages are delivered') : t('Messages are not delivered')}
        </p>
        {s.refusal && <p className="text-label-sm text-amber-800">{t(REFUSAL[s.refusal] ?? REFUSAL.connection_unavailable)}</p>}
        {s.source === 'facebook' && !s.refusal && <p className="text-label-sm text-text-tertiary">{t('Change the Page subscription on the Facebook Page screen.')}</p>}
      </div>
      {s.source === 'instagram' && s.canSubscribe && can('accounts:manage') && (
        <div className="flex gap-2">
          <Button size="xs" variant="primary" disabled={subscribe.isPending} onClick={() => subscribe.mutate()}>
            {t('Subscribe')}
          </Button>
          {subscribed && (
            <Button size="xs" variant="secondary" disabled={unsubscribe.isPending} onClick={() => unsubscribe.mutate()}>
              {t('Unsubscribe')}
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

/** P1-23: Owner / Admin view of this workspace's webhook deliveries, subscriptions and background worker health. */
export function WebhooksTab() {
  const t = useT();
  const { can } = useAuth();
  const [filters, setFilters] = useState<WebhookEventFilters>({ source: '', field: '', status: '', page: 1 });
  const key = `webhooks:events:${filters.source}:${filters.field}:${filters.status}:${filters.page}`;
  const events = useQuery(key, () => messagingService.webhookEvents(filters), { isEmpty: (p) => p.items.length === 0 });
  const status = useQuery('webhooks:status', messagingService.webhookStatus);
  const ops = useQuery('webhooks:ops', messagingService.opsStatus, { enabled: can('settings:manage') });
  const set = (patch: Partial<WebhookEventFilters>) => setFilters((f) => ({ ...f, ...patch, page: patch.page ?? 1 }));

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader title={t('Subscriptions')} />
        <div className="px-5 pb-4">
          <QueryState query={status} loading={<Skeleton className="h-24" />}>
            {(s) => (
              <>
                {!s.messagingEnabled && <p className="text-body-sm text-text-secondary mb-2">{t('Messaging is switched off on this server: message events are recorded but not fetched.')}</p>}
                {s.subscriptions.length === 0 ? (
                  <p className="text-body-sm text-text-secondary">{t('No connected Page or Instagram account.')}</p>
                ) : (
                  <ul>
                    {s.subscriptions.map((sub) => (
                      <SubscriptionRow key={`${sub.source}:${sub.account}`} s={sub} />
                    ))}
                  </ul>
                )}
              </>
            )}
          </QueryState>
        </div>
      </Card>

      {can('settings:manage') && (
        <Card>
          <CardHeader title={t('Background processing')} />
          <div className="px-5 pb-4">
            <QueryState query={ops} loading={<Skeleton className="h-16" />}>
              {(o) => (
                <dl className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-body-sm">
                  <div>
                    <dt className="text-text-tertiary">{t('Worker last seen')}</dt>
                    <dd>{o.background.configured ? when(o.background.workerLastSeen) : t('Not configured')}</dd>
                  </div>
                  <div>
                    <dt className="text-text-tertiary">{t('Scheduler last seen')}</dt>
                    <dd>{o.background.configured ? when(o.background.schedulerLastSeen) : t('Not configured')}</dd>
                  </div>
                  <div>
                    <dt className="text-text-tertiary">{t('Meta rate-limit pause until')}</dt>
                    <dd>{when(o.background.appRateLimitPausedUntil)}</dd>
                  </div>
                </dl>
              )}
            </QueryState>
          </div>
        </Card>
      )}

      <Card>
        <CardHeader title={t('Webhook events')} />
        <div className="px-5 pb-4 space-y-3">
          <div className="flex flex-wrap gap-2">
            <Select aria-label={t('Source')} className="w-auto h-8 text-xs" value={filters.source} onChange={(e) => set({ source: e.target.value as MessagingPlatform | '' })}>
              <option value="">{t('All sources')}</option>
              <option value="facebook">{t('Facebook')}</option>
              <option value="instagram">{t('Instagram')}</option>
            </Select>
            <Select aria-label={t('Field')} className="w-auto h-8 text-xs" value={filters.field} onChange={(e) => set({ field: e.target.value })}>
              <option value="">{t('All fields')}</option>
              {FIELDS.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </Select>
            <Select aria-label={t('Status')} className="w-auto h-8 text-xs" value={filters.status} onChange={(e) => set({ status: e.target.value as WebhookEventStatus | '' })}>
              <option value="">{t('All statuses')}</option>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {t(STATUS_LABEL[s])}
                </option>
              ))}
            </Select>
          </div>
          <QueryState
            query={events}
            loading={<Skeleton className="h-40" />}
            empty={<EmptyState icon="webhook" title={t('No webhook events')} description={t('Events Meta delivers for this workspace appear here. Message text is never stored in this log.')} />}
          >
            {(page) => (
              <>
                <p className="text-label-sm text-text-secondary">
                  {STATUSES.filter((s) => page.counts[s]).map((s) => `${t(STATUS_LABEL[s])}: ${page.counts[s]}`).join(' · ')}
                  {' · '}
                  {t('Kept for {days} days', { days: page.retentionDays })}
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full text-body-sm">
                    <thead>
                      <tr className="text-left text-text-tertiary">
                        <th className="py-1 pr-3">{t('Received')}</th>
                        <th className="py-1 pr-3">{t('Source')}</th>
                        <th className="py-1 pr-3">{t('Field')}</th>
                        <th className="py-1 pr-3">{t('Status')}</th>
                        <th className="py-1 pr-3">{t('Attempts')}</th>
                        <th className="py-1">{t('Result')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((e) => (
                        <tr key={e.id} className="border-t border-border-subtle">
                          <td className="py-1.5 pr-3 whitespace-nowrap">{when(e.receivedAt)}</td>
                          <td className="py-1.5 pr-3">{e.source}</td>
                          <td className="py-1.5 pr-3">{e.field}</td>
                          <td className="py-1.5 pr-3">{t(STATUS_LABEL[e.status])}</td>
                          <td className="py-1.5 pr-3 tnum">{e.attempts}</td>
                          <td className="py-1.5 font-mono-code text-[0.75rem]">{e.resultCode ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {page.total > page.pageSize && (
                  <div className="flex items-center gap-2 justify-end">
                    <Button size="xs" variant="secondary" disabled={page.page <= 1} onClick={() => set({ page: page.page - 1 })}>
                      {t('Previous')}
                    </Button>
                    <Button size="xs" variant="secondary" disabled={page.page * page.pageSize >= page.total} onClick={() => set({ page: page.page + 1 })}>
                      {t('Next')}
                    </Button>
                  </div>
                )}
              </>
            )}
          </QueryState>
        </div>
      </Card>
    </div>
  );
}
