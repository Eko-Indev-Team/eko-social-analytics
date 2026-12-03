import { Badge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { ComplianceFindingsList } from '@/features/compliance/ComplianceFindings';
import { msg, useT } from '@/i18n/I18nContext';
import type { ComplianceFinding } from '@/types/compliance';
import type { ActionSummaryProps } from './AdsActionSummary';

/** Inbox summaries for the engagement_responder and compliance_guard agents (Team B). */

export const ENGAGEMENT_FIELD_LABELS: Record<string, string> = { message: msg('Reply') };

const str = (v: unknown): string => (v === null || v === undefined ? '' : String(v));
const PLATFORM: Record<string, { label: string; icon: string }> = {
  instagram: { label: msg('Instagram'), icon: 'photo_camera' },
  facebook: { label: msg('Facebook'), icon: 'thumb_up' },
  nadia: { label: msg('Comments Intelligence'), icon: 'forum' },
};
const INTENT: Record<string, string> = {
  application: msg('Application / interest'),
  eligibility: msg('Eligibility question'),
  product: msg('Product / commission question'),
  location: msg('Location question'),
  positive_feedback: msg('Positive feedback'),
};

/** The original comment (shown above the editable reply), its platform and the detected intent / template. */
export function CommentSummary({ payload }: ActionSummaryProps) {
  const t = useT();
  const original = payload.originalComment as Record<string, unknown> | undefined;
  if (!original || typeof original !== 'object') return null;
  const platform = PLATFORM[str(original.platform)] ?? PLATFORM.nadia;
  const author = str(original.author);
  const permalink = str(original.permalink);
  return (
    <div className="rounded-lg border border-border-strong bg-surface-card-subtle p-3 space-y-1.5" data-testid="original-comment">
      <div className="flex flex-wrap items-center gap-2 text-[0.75rem] text-text-tertiary">
        <Icon name={platform.icon} className="text-[1rem]" />
        <span className="font-semibold text-text-secondary">{t(platform.label)}</span>
        {original.account ? <span>· {str(original.account)}</span> : null}
        {author && <span>· {str(original.platform) === 'facebook' ? author : `@${author}`}</span>}
        {typeof payload.intent === 'string' && INTENT[payload.intent] && <Badge tone="ai">{t(INTENT[payload.intent])}</Badge>}
        {typeof payload.template === 'string' && <Badge tone="neutral">{t('Template {name}', { name: payload.template })}</Badge>}
        {permalink.startsWith('https://') && (
          <a href={permalink} target="_blank" rel="noreferrer" className="ml-auto text-sky-400 hover:underline">
            {t('Open post')}
          </a>
        )}
      </div>
      <blockquote className="border-l-2 border-sky-400 pl-3 text-body-sm text-text-primary whitespace-pre-line">{str(original.text)}</blockquote>
      {typeof payload.draftReply === 'string' && payload.draftReply && (
        <p className="text-[0.75rem] text-text-secondary">
          <span className="font-semibold">{t('Suggested reply')}:</span> {payload.draftReply}
        </p>
      )}
    </div>
  );
}

/** compliance_guard flags and blocks: the findings. */
export function ComplianceSummary({ payload }: ActionSummaryProps) {
  const findings = Array.isArray(payload.findings) ? (payload.findings as ComplianceFinding[]) : [];
  if (!findings.length) return null;
  return (
    <div className="rounded-lg border border-border-strong bg-surface-card-subtle p-3" data-testid="compliance-summary">
      <ComplianceFindingsList findings={findings} />
    </div>
  );
}
