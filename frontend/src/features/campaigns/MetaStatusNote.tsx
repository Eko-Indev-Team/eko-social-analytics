import { Badge } from '@/components/ui/Badge';
import { useT } from '@/i18n/I18nContext';
import type { Campaign } from '@/types/domain';

/** For a campaign whose ad is on Meta: the status Meta confirmed (never assumed) and any change still unconfirmed. */
export function MetaStatusNote({ campaign }: { campaign: Campaign }) {
  const t = useT();
  const meta = campaign.meta;
  if (!meta?.managedByMeta) return null;
  const pending = meta.operation && ['pending', 'in_progress'].includes(meta.operation.state);
  const unresolved = meta.operation && ['unknown', 'reconciliation_required'].includes(meta.operation.state);
  return (
    <span className="inline-flex items-center gap-1" title={t('Status on Meta, as last confirmed')}>
      <Badge tone={unresolved ? 'amber' : 'neutral'} icon={unresolved ? 'report' : pending ? 'hourglass_top' : 'cloud_done'}>
        {unresolved
          ? t('Meta: not confirmed')
          : pending
            ? t('Meta: change in progress')
            : t('Meta: {status}', { status: meta.configuredStatus ?? t('unknown') })}
      </Badge>
    </span>
  );
}
