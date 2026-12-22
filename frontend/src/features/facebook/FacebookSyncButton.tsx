import { useEffect } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Button } from '@/components/ui/Button';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { invalidateQueries } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { ApiError } from '@/lib/api/client';
import { isDemoMode } from '@/lib/config';
import { facebookService } from '@/services/facebook';
import type { FacebookPage } from '@/types/facebook';

/** How often the Page (and its `sync.active` job) is re-read while a sync is queued or running. */
export const FB_SYNC_POLL_MS = 5000;

/**
 * P2-7: "Sync now" for the Facebook Page. It queues the server's durable sync job (`POST /facebook/pages/{id}/sync`),
 * which needs `facebook:publish`; a Page that already has a job returns that job (deduplicated). While the Page has an
 * active job the status query is re-read every few seconds, so the button shows "Syncing…" until the job ends, and the
 * Page numbers refresh. Never a toast-only control: demo mode and members without the permission see it disabled with
 * the reason, and a server without background jobs (503 `sync_unavailable`) says so.
 */
export function FacebookSyncButton({ page, canPublish }: { page: FacebookPage; canPublish?: boolean }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const allowed = canPublish ?? can('facebook:publish');
  const active = page.sync?.active ?? null;

  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => invalidateQueries('facebook:'), FB_SYNC_POLL_MS);
    return () => clearInterval(timer);
  }, [active]);

  const sync = useMutation(() => facebookService.syncPage(page.id), {
    invalidate: ['facebook:'],
    onSuccess: (r) =>
      toast({
        tone: 'info',
        title: r.deduplicated ? t('A sync is already in progress') : t('Sync queued'),
        description: t('The Page, its posts, comments and insights are being refreshed. The numbers update when it finishes.'),
      }),
    onError: (err) =>
      toast({
        tone: 'error',
        title: t('Could not start a sync'),
        description:
          err instanceof ApiError && err.code === 'sync_unavailable'
            ? t('Background jobs are not set up on the server, so a sync cannot be queued.')
            : err.message,
      }),
  });

  const reason = isDemoMode
    ? t('The sample Page has nothing to sync.')
    : !allowed
      ? t('You need permission to publish on Facebook to sync the Page.')
      : undefined;
  const running = !!active || sync.isPending;
  return (
    <Button
      icon="sync"
      onClick={() => void sync.mutate()}
      disabled={!!reason || running}
      loading={sync.isPending}
      title={reason}
      aria-describedby={reason ? 'fb-sync-reason' : undefined}
      data-testid="fb-sync-now"
    >
      {active ? (active.status === 'running' ? t('Syncing…') : t('Sync queued…')) : t('Sync now')}
      {reason && (
        <span id="fb-sync-reason" className="sr-only">
          {reason}
        </span>
      )}
    </Button>
  );
}
