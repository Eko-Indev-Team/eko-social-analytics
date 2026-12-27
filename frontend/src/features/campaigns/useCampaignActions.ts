import { useNavigate } from 'react-router-dom';
import { useMutation } from '@/hooks/useMutation';
import { useToast } from '@/components/ui/Toast';
import { useT } from '@/i18n/I18nContext';
import { newIdempotencyKey } from '@/services/adStudio';
import { campaignService } from '@/services/campaigns';
import type { Campaign, CampaignStatus } from '@/types/domain';

/** Pause / resume / duplicate actions shared by the campaigns table, quick-view drawer and detail page. */
export function useCampaignActions() {
  const t = useT();
  const toast = useToast();
  const navigate = useNavigate();

  const statusMutation = useMutation((ids: string[], status: CampaignStatus) => Promise.all(ids.map((id) => campaignService.setStatus(id, status))), {
    invalidate: ['campaigns', 'activity'],
    onError: (e) => toast({ tone: 'error', title: t('Could not change the status'), description: e.message }),
  });

  // Campaigns whose ad is on Meta are paused through Meta; NADIA's status follows Meta's confirmation (P0-1).
  const metaMutation = useMutation(
    (ids: string[]) => Promise.all(ids.map((id) => campaignService.metaStatus(id, 'paused', newIdempotencyKey()))),
    { invalidate: ['campaigns', 'activity', 'ads:studio:'], onError: (e) => toast({ tone: 'error', title: t('Meta did not pause the campaign'), description: e.message }) },
  );

  const duplicateMutation = useMutation((c: Campaign) => campaignService.duplicate(c), {
    invalidate: ['campaigns', 'activity', 'ads:studio:'],
    onError: (e) => toast({ tone: 'error', title: t('Could not copy the campaign'), description: e.message }),
  });

  /** Pauses the Meta-managed campaigns through Meta and reports what Meta confirmed (never assumed). */
  const pauseOnMeta = async (targets: Campaign[]) => {
    const results = await metaMutation.mutate(targets.map((c) => c.id));
    if (!results) return false;
    const unconfirmed = results.filter((c) => c.meta?.operation && ['unknown', 'reconciliation_required'].includes(c.meta.operation.state));
    if (unconfirmed.length)
      toast({ tone: 'warning', title: t('Meta did not confirm the change'), description: t('NADIA will not resend it. Check it with Meta in Ad Studio.') });
    else toast({ tone: 'success', title: t('Meta confirmed: paused ({count})', { count: results.length }) });
    return true;
  };

  /** Toggles active ⇄ paused for one or many campaigns; others are skipped. */
  const setStatus = async (targets: Campaign[], status: 'active' | 'paused') => {
    const onMeta = targets.filter((c) => c.meta?.managedByMeta);
    if (onMeta.length) {
      if (status === 'active') {
        // Starting delivery spends money: it is confirmed (with the eligibility checks) on the ad itself, never in bulk.
        toast({ tone: 'info', title: t('Resume it from its ad'), description: t('Open the ad in Ad Studio to check spending eligibility and confirm the daily budget.') });
        return false;
      }
      const runningOnMeta = onMeta.filter((c) => c.status === 'active');
      if (runningOnMeta.length && !(await pauseOnMeta(runningOnMeta))) return false;
      targets = targets.filter((c) => !c.meta?.managedByMeta);
      if (targets.length === 0) return true;
    }
    const from: CampaignStatus = status === 'paused' ? 'active' : 'paused';
    const eligible = targets.filter((c) => c.status === from);
    if (eligible.length === 0) {
      toast({
        tone: 'info',
        title: status === 'paused' ? t('Nothing to pause') : t('Nothing to resume'),
        description: status === 'paused' ? t('Only running campaigns can be paused.') : t('Only paused campaigns can be resumed.'),
      });
      return false;
    }
    const result = await statusMutation.mutate(
      eligible.map((c) => c.id),
      status,
    );
    if (!result) return false; // the error toast (with the server's reason) was already shown
    const skipped = targets.length - eligible.length;
    const one = eligible.length === 1;
    const title =
      status === 'paused'
        ? one
          ? t('"{name}" paused', { name: eligible[0].name })
          : t('Campaigns paused: {count}', { count: eligible.length })
        : one
          ? t('"{name}" resumed', { name: eligible[0].name })
          : t('Campaigns resumed: {count}', { count: eligible.length });
    const note = t('Changed in NADIA only, not on Instagram.');
    toast({
      tone: 'demo',
      title,
      description: skipped > 0 ? `${note} ${t('Skipped: {count}', { count: skipped })}` : note,
    });
    return true;
  };

  const duplicate = async (c: Campaign, opts: { open?: boolean } = {}) => {
    const created = await duplicateMutation.mutate(c);
    if (!created) return;
    toast({ tone: 'demo', title: t('Draft "{name}" created', { name: created.name }), description: t('Saved in NADIA only. Nothing was created on Meta.') });
    if (opts.open) navigate(`/campaigns/${created.id}`);
    return created;
  };

  return { setStatus, duplicate, statusPending: statusMutation.isPending || metaMutation.isPending, duplicatePending: duplicateMutation.isPending };
}
