import { Link } from 'react-router-dom';
import { Badge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { msg, useT } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import type { AgentAction } from '@/types/agents';

/** Kind-specific summaries for the ads agents' inbox cards (Team C: ads_watchdog, campaign_planner, creative_studio). */
export interface ActionSummaryProps {
  action: AgentAction;
  payload: Record<string, unknown>;
}

const num = (v: unknown): number | null => {
  const n = typeof v === 'number' ? v : typeof v === 'string' && v.trim() !== '' ? Number(v.replace(/[₹,\s]/g, '')) : NaN;
  return Number.isFinite(n) ? n : null;
};
export const inr = (v: unknown): string => {
  const n = num(v);
  return n === null ? '—' : `₹${n.toLocaleString('en-IN', { maximumFractionDigits: n % 1 ? 2 : 0 })}`;
};
const str = (v: unknown): string => (v === null || v === undefined ? '' : Array.isArray(v) ? v.join(', ') : String(v));

const PLATFORM: Record<string, string> = { facebook: msg('Facebook'), instagram: msg('Instagram'), both: msg('Facebook + Instagram') };

export function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-2">
      <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold min-w-[110px]">{label}</span>
      <span className="text-body-sm text-text-primary font-semibold tnum">{children}</span>
    </div>
  );
}

export function Box({ children, testId, title }: { children: React.ReactNode; testId: string; title?: unknown }) {
  return (
    <div className="space-y-2">
      {typeof title === 'string' && title && <h3 className="font-heading text-[1.0625rem] leading-6 font-semibold text-text-primary">{title}</h3>}
      <div className="rounded-lg border border-border-strong bg-surface-card-subtle p-3 space-y-1.5" data-testid={testId}>
        {children}
      </div>
    </div>
  );
}

export function ChangeBudgetSummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const before = num(payload.previousDailyBudget);
  const after = num(payload.newDailyBudget);
  const pct = before && after ? Math.round((after / before - 1) * 1000) / 10 : null;
  return (
    <Box testId={`summary-change_budget-${action.id}`} title={payload.title}>
      <Row label={t('Ad set')}>{str(payload.campaignName) || str(payload.campaignId)}</Row>
      <Row label={t('Daily budget')}>
        <span className="text-text-secondary line-through decoration-1">{inr(before)}</span>
        <Icon name="arrow_forward" className="mx-1 text-[0.875rem] text-text-tertiary align-middle" />
        <span>{inr(after)}</span>
        {pct !== null && (
          <Badge tone={pct >= 0 ? 'active' : 'amber'} className="ml-2">
            {pct > 0 ? '+' : ''}
            {pct}%
          </Badge>
        )}
      </Row>
      {payload.cpl !== undefined && (
        <Row label={t('Cost per lead')}>
          {inr(payload.cpl)} <span className="text-text-tertiary font-normal">{t('median {value}', { value: inr(payload.medianCpl) })}</span>
        </Row>
      )}
      <p className="text-[0.75rem] text-text-tertiary">{t('Capped at ±20% a day. Undo restores the previous budget.')}</p>
    </Box>
  );
}

export function PauseAdSummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const resume = action.kind === 'resume_ad';
  const external = payload.external === true;
  return (
    <Box testId={`summary-${action.kind}-${action.id}`} title={payload.title}>
      {external && (
        <Badge tone="amber">
          {t('External campaign created in Ads Manager')}
        </Badge>
      )}
      <Row label={t('Ad')}>{str(payload.adName) || str(payload.adId)}</Row>
      {payload.campaignName !== undefined && <Row label={t('Campaign')}>{str(payload.campaignName)}</Row>}
      {!resume && (
        <Row label={t('Cost per lead')}>
          {payload.cpl === null ? t('No lead for {spend}', { spend: inr(payload.spend) }) : inr(payload.cpl)}{' '}
          <span className="text-text-tertiary font-normal">
            {t('median {value}', { value: inr(payload.medianCpl) })}
            {payload.basis ? ` · ${str(payload.basis)}` : ''}
          </span>
        </Row>
      )}
      <p className="text-[0.75rem] text-text-tertiary">
        {resume
          ? t('Undo pauses the ad again.')
          : external
            ? t('NADIA does not resume external ads: resume it in Ads Manager if needed.')
            : t('Undo resumes the ad.')}
      </p>
    </Box>
  );
}

export function CampaignDraftSummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const result = action.result ?? {};
  const draftHref = typeof result.draftHref === 'string' ? result.draftHref : null;
  const campaignHref = typeof result.href === 'string' ? result.href : null;
  return (
    <Box testId={`summary-create_campaign_draft-${action.id}`} title={payload.title}>
      <Row label={t('Platform')}>{t(PLATFORM[str(payload.platform)] ?? str(payload.platform))}</Row>
      <Row label={t('Districts')}>{str(payload.districts)}</Row>
      <Row label={t('Daily budget')}>{inr(payload.dailyBudget)}</Row>
      <Row label={t('Dates')}>
        {formatDate(str(payload.startDate))} – {formatDate(str(payload.endDate))}
      </Row>
      <Row label={t('Lead goal')}>{str(payload.leadGoal)}</Row>
      {draftHref ? (
        <div className="flex flex-wrap gap-3 pt-1">
          <Link to={draftHref} className="inline-flex items-center gap-1 text-label-md font-semibold text-sky-400 hover:underline">
            <Icon name="edit_note" className="text-[1rem]" />
            {t('Open the draft')}
          </Link>
          {campaignHref && (
            <Link to={campaignHref} className="inline-flex items-center gap-1 text-label-md font-semibold text-sky-400 hover:underline">
              <Icon name="campaign" className="text-[1rem]" />
              {t('Open the campaign')}
            </Link>
          )}
        </div>
      ) : (
        <p className="text-[0.75rem] text-text-tertiary">{t('Approving creates a draft campaign and a dry-run Ad Studio draft. Nothing is published.')}</p>
      )}
    </Box>
  );
}

export function DraftVariantSummary({ action, payload }: ActionSummaryProps) {
  const t = useT();
  const result = action.result ?? {};
  const href = typeof result.href === 'string' ? result.href : null;
  return (
    <Box testId={`summary-add_draft_variant-${action.id}`} title={payload.title}>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="ai">{str(payload.angle).replace(/_/g, ' ')}</Badge>
        <Badge tone="neutral">{str(payload.language)}</Badge>
        <span className="text-[0.75rem] text-text-tertiary">{str(payload.campaignName)}</span>
      </div>
      <div className="rounded-md border border-border-subtle bg-surface-card p-2 space-y-1">
        <p className="font-semibold text-text-primary">{str(payload.headline)}</p>
        <p className="text-body-sm text-text-secondary">{str(payload.primaryText)}</p>
        {payload.description ? <p className="text-[0.75rem] text-text-tertiary">{str(payload.description)}</p> : null}
        <Badge tone="scheduled">{str(payload.ctaText)}</Badge>
      </div>
      {href && (
        <Link to={href} className="inline-flex items-center gap-1 text-label-md font-semibold text-sky-400 hover:underline">
          <Icon name="edit_note" className="text-[1rem]" />
          {t('Open the draft')}
        </Link>
      )}
    </Box>
  );
}

/** Labels for the editable payload fields of these tools (the inbox editor shows them). */
export const ADS_FIELD_LABELS: Record<string, string> = {
  newDailyBudget: msg('New daily budget (₹)'),
  name: msg('Campaign name'),
  platform: msg('Platform (facebook, instagram or both)'),
  districts: msg('Districts (comma-separated)'),
  dailyBudget: msg('Daily budget (₹)'),
  startDate: msg('Start date (YYYY-MM-DD)'),
  endDate: msg('End date (YYYY-MM-DD)'),
  leadGoal: msg('Lead goal'),
  headline: msg('Headline'),
  primaryText: msg('Primary text'),
  description: msg('Description'),
};
