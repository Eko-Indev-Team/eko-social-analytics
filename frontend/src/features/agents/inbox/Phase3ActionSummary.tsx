import { Link } from 'react-router-dom';
import { Badge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { useT } from '@/i18n/I18nContext';
import { Box, inr, Row, type ActionSummaryProps } from './AdsActionSummary';
import { formatIst } from './ContentActionSummary';

/** Inbox summaries for the phase 3 kinds: send_dm_reply (DM Responder) and launch_campaign_draft (Ad Launcher).
 *  write_post_caption (Creative studio) uses the scheduled-post summary. */
const str = (v: unknown): string => (v === null || v === undefined ? '' : String(v));
const LANGUAGE: Record<string, string> = { en: 'English', hinglish: 'Hinglish', hi: 'Hindi' };

/** The DM being answered (from the evidence), the platform, the language and when Meta's reply window closes. */
export function DmReplySummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const incoming = action.evidence?.find((e) => e.label === 'Message')?.value;
  const facebook = payload.platform === 'facebook';
  return (
    <Box testId={`summary-send_dm_reply-${action.id}`} title={payload.title}>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={facebook ? 'neutral' : 'ai'} icon={facebook ? 'chat' : 'photo_camera'}>
          {facebook ? t('Messenger') : t('Instagram DM')}
        </Badge>
        {typeof payload.language === 'string' && <Badge tone="neutral" icon="translate">{t(LANGUAGE[payload.language] ?? payload.language)}</Badge>}
        {payload.faqKey ? <Badge tone="active">{t('FAQ: {key}', { key: str(payload.faqKey) })}</Badge> : <Badge tone="amber">{t('Fallback reply')}</Badge>}
      </div>
      {incoming !== undefined && incoming !== null && (
        <blockquote className="border-l-2 border-sky-500/60 pl-2.5 text-body-sm text-text-secondary italic" data-testid="dm-incoming">
          {String(incoming)}
        </blockquote>
      )}
      {action.expiresAt && <Row label={t('Reply by')}>{formatIst(action.expiresAt)}</Row>}
      <p className="text-[0.75rem] text-text-tertiary flex items-center gap-1">
        <Icon name="schedule" className="text-[0.9rem]" />
        {t('Meta allows a reply only within 24 hours of the person’s last message. The reply text is editable below.')}
      </p>
    </Box>
  );
}

/** Launch of an approved Campaign planner draft on Meta, always PAUSED. */
export function LaunchDraftSummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const draftId = str(payload.draftId);
  const result = action.result ?? {};
  const href = typeof result.href === 'string' ? result.href : null;
  return (
    <Box testId={`summary-launch_campaign_draft-${action.id}`} title={payload.title}>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="amber" icon="pause_circle">{t('Created paused')}</Badge>
        <Badge tone="neutral" icon="block">{t('Spends nothing until started')}</Badge>
      </div>
      {payload.dailyBudget !== undefined && payload.dailyBudget !== null && <Row label={t('Daily budget')}>{inr(payload.dailyBudget)}</Row>}
      {payload.days ? <Row label={t('Days')}>{str(payload.days)}</Row> : null}
      {payload.headline ? <Row label={t('Headline')}>{str(payload.headline)}</Row> : null}
      <div className="flex flex-wrap gap-3 pt-1">
        {draftId && (
          <Link to={`/campaigns/new?draft=${encodeURIComponent(draftId)}`} className="inline-flex items-center gap-1 text-label-md font-semibold text-sky-400 hover:underline">
            <Icon name="edit_note" className="text-[1rem]" />
            {t('Open the draft')}
          </Link>
        )}
        {href && (
          <Link to={href} className="inline-flex items-center gap-1 text-label-md font-semibold text-sky-400 hover:underline">
            <Icon name="campaign" className="text-[1rem]" />
            {t('Open the campaign')}
          </Link>
        )}
      </div>
    </Box>
  );
}
