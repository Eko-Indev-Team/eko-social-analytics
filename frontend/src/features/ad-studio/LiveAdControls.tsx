import { Card, CardHeader } from '@/components/ui/Card';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { DraftSummary } from '@/types/adStudio';
import { CampaignChangeControls, CopyOnMetaControl, LiveEditControls, DeliveryControls, OperationPanel } from './MetaControls';

/** Live drafts whose Meta objects exist: the only ones NADIA can change on Meta. */
const CHANGEABLE = ['built', 'active', 'unresolved'];

/** Pause / resume, rename and daily budget for one live draft: the same controls (and server checks) as the draft page. */
function DraftControls({ summary }: { summary: DraftSummary }) {
  const t = useT();
  const draft = useQuery(`ads:studio:draft:${summary.id}`, () => adStudioService.draft(summary.id));
  if (draft.status === 'loading' && !draft.data) return <Skeleton className="h-24" />;
  if (draft.error && !draft.data) return <ErrorState title={t('Could not load the ad’s Meta controls')} error={draft.error} onRetry={draft.refetch} />;
  if (!draft.data) return null;
  return (
    <div className="space-y-4" data-testid="live-ad-controls">
      <DeliveryControls draft={draft.data} />
      <CampaignChangeControls draft={draft.data} />
      <LiveEditControls draft={draft.data} />
      <CopyOnMetaControl draft={draft.data} />
      <OperationPanel draft={draft.data} />
    </div>
  );
}

/**
 * P1-6: Meta controls where people look at results: campaign detail (by NADIA campaign) and the Ads table's ad drawer (by
 * Meta ad id). Only ads published from NADIA's Ad Studio can be changed here; the role, demonstration-workspace and
 * open-operation rules and the budget-increase confirmation are those of the draft controls and the server.
 */
export function LiveAdControls(props: { campaignId: string } | { metaAdId: string }) {
  const t = useT();
  const link = 'campaignId' in props ? { campaignId: props.campaignId } : { metaAdId: props.metaAdId };
  const key = 'campaignId' in link ? `campaign:${link.campaignId}` : `ad:${link.metaAdId}`;
  const list = useQuery(`ads:studio:drafts-for:${key}`, () => adStudioService.draftsFor(link), { isEmpty: () => false });
  if (list.status === 'loading' && !list.data) return <Skeleton className="h-24" />;
  if (list.error && !list.data) return <ErrorState title={t('Could not check whether NADIA manages this ad')} error={list.error} onRetry={list.refetch} />;
  const live = (list.data ?? []).filter((d) => d.mode === 'live' && CHANGEABLE.includes(d.status));
  if (live.length === 0) {
    // Campaign detail stays quiet for campaigns without a live ad; the ad drawer says why there are no controls.
    if ('campaignId' in link) return null;
    return (
      <p className="text-body-sm text-text-secondary" data-testid="live-ad-controls-none">
        {t('This ad was not published from NADIA, so it can be changed only in Meta Ads Manager.')}
      </p>
    );
  }
  return (
    <Card className="p-5 space-y-4">
      <CardHeader
        title={t('Change on Meta')}
        subtitle={t('Changes go to Meta; NADIA shows them only after Meta confirms.')}
      />
      {live.map((d) => (
        <div key={d.id} className="space-y-2">
          {live.length > 1 && <p className="font-semibold text-text-primary">{d.headline}</p>}
          <DraftControls summary={d} />
        </div>
      ))}
    </Card>
  );
}
