import { Badge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { msg, useT } from '@/i18n/I18nContext';
import type { ActionSummaryProps } from './AdsActionSummary';

/** Inbox summaries for the content_scheduler and reporter agents (Team D). */

const str = (v: unknown): string => (v === null || v === undefined ? '' : String(v));

export const CONTENT_FIELD_LABELS: Record<string, string> = {
  caption: msg('Caption'),
  scheduledAt: msg('Scheduled at (ISO time)'),
  subject: msg('Subject'),
  note: msg('Note at the top of the email'),
};

/** "Wed 09 Dec, 19:00 IST" from an ISO time (always shown in IST, the team's time zone). */
export function formatIst(iso: unknown): string {
  const d = new Date(str(iso));
  if (Number.isNaN(d.getTime())) return '—';
  return `${new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }).format(d)} IST`;
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-2">
      <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold min-w-[110px]">{label}</span>
      <span className="text-body-sm text-text-primary font-semibold">{children}</span>
    </div>
  );
}

/** Scheduled Instagram / Facebook post: platform, time and a caption preview (the caption itself is editable below). */
export function ScheduledPostSummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const platform = action.kind === 'schedule_facebook_post' || payload.platform === 'facebook' ? 'facebook' : 'instagram';
  const caption = str(payload.caption);
  const where = platform === 'facebook' ? str(payload.pageName) : str(payload.account);
  return (
    <div className="rounded-lg border border-border-strong bg-surface-card-subtle p-3 space-y-1.5" data-testid="scheduled-post-summary">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={platform === 'facebook' ? 'neutral' : 'ai'} icon={platform === 'facebook' ? 'thumb_up' : 'photo_camera'}>
          {platform === 'facebook' ? t('Facebook Page') : t('Instagram')}
        </Badge>
        {action.kind === 'create_task' && <Badge tone="amber">{t('Team task')}</Badge>}
        {payload.slotSource === 'defaults' && <Badge tone="neutral">{t('Default slot')}</Badge>}
      </div>
      <Row label={t('When')}>{formatIst(payload.scheduledAt)}</Row>
      {where && <Row label={platform === 'facebook' ? t('Page') : t('Account')}>{where}</Row>}
      {typeof payload.link === 'string' && payload.link && (
        <Row label={t('Link')}>
          <a href={payload.link} target="_blank" rel="noreferrer" className="text-sky-500 hover:underline break-all">
            {payload.link}
          </a>
        </Row>
      )}
      {typeof payload.mediaUrl === 'string' && payload.mediaUrl && <Row label={t('Media')}>{payload.mediaUrl}</Row>}
      {payload.imageAssetId ? <Row label={t('Media')}>{t('Picture reused from NADIA uploads')}</Row> : null}
      {caption && (
        <div className="pt-1">
          <p className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t('Caption preview')}</p>
          <p className="text-body-sm text-text-secondary whitespace-pre-line line-clamp-4" data-testid="caption-preview">
            {caption}
          </p>
        </div>
      )}
    </div>
  );
}

/** Report email / tracker sheet row. */
export function ReportSummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const recipients = Array.isArray(payload.recipients) ? (payload.recipients as string[]) : [];
  return (
    <div className="rounded-lg border border-border-strong bg-surface-card-subtle p-3 space-y-1.5" data-testid="report-summary">
      <div className="flex items-center gap-2 text-label-md font-semibold text-text-primary">
        <Icon name={action.kind === 'update_tracker_sheet' ? 'table_view' : 'mail'} className="text-[1rem] text-sky-500" />
        {str(payload.title)}
      </div>
      {action.kind === 'send_email_report' ? (
        <>
          <Row label={t('Report')}>{str(payload.kind)}</Row>
          <Row label={t('To')}>{recipients.join(', ') || '—'}</Row>
          {typeof payload.text === 'string' && (
            <details>
              <summary className="text-[0.75rem] text-text-secondary cursor-pointer">{t('Show the report text')}</summary>
              <pre className="mt-1 text-[0.75rem] whitespace-pre-wrap max-h-64 overflow-y-auto">{payload.text}</pre>
            </details>
          )}
        </>
      ) : (
        <>
          <Row label={t('Sheet tab')}>{str(payload.tab)}</Row>
          <Row label={t('Row key')}>{str(payload.key)}</Row>
        </>
      )}
    </div>
  );
}
