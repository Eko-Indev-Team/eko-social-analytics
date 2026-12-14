import { useAppUi } from '@/app/AppUiContext';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { connectionsService } from '@/services/connections';

/**
 * X-9: one "sync" for the whole workspace. Queues a real sync of every live Instagram account and Facebook Page
 * (POST /connections/sync-all) and says plainly what happened: nothing connected, queued, or skipped and why.
 * Sample accounts are never synced and no sample data is "refreshed".
 */
export function useSyncAllConnections() {
  const t = useT();
  const toast = useToast();
  const { setLastSyncedLabel } = useAppUi();
  return useMutation(connectionsService.syncAll, {
    invalidate: ['connections', 'instagram', 'facebook'],
    onSuccess: (r) => {
      if (r.noConnections) {
        toast({ tone: 'warning', title: t('No connected accounts'), description: t('Connect an Instagram account or Facebook Page first. Nothing was synced.') });
        return;
      }
      if (r.queuedCount === 0) {
        toast({ tone: 'warning', title: t('Nothing was synced'), description: r.skipped[0]?.message ?? t('None of your connected accounts can sync right now.') });
        return;
      }
      setLastSyncedLabel('Sync queued');
      toast({
        tone: 'success',
        title: t('Sync queued'),
        description:
          r.skipped.length === 0
            ? t('{count} of {total} connected accounts are syncing. The numbers update when it finishes.', { count: r.queuedCount, total: r.total })
            : t('{count} of {total} connected accounts are syncing. {skipped} could not sync: {reason}', {
                count: r.queuedCount,
                total: r.total,
                skipped: r.skipped.length,
                reason: r.skipped[0]?.message ?? '',
              }),
      });
    },
    onError: (e) => toast({ tone: 'error', title: t('Could not start the sync'), description: e.message }),
  });
}
