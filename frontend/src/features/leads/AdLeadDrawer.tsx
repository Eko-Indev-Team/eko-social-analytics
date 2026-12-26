import type { ReactNode } from 'react';
import { Icon } from '@/components/ui/Icon';
import { Drawer } from '@/components/ui/Overlay';
import { LeadPlatformChip } from '@/components/ui/Platform';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { EsafPitchControl } from '@/features/ads/EsafPitch';
import { QualificationBadge, ReasonList } from '@/features/ads/QualificationBadge';
import { formatDateTime } from '@/features/ads/adsFormat';
import { AdLeadWorkflow, useAttribution } from './AdLeadWorkflow';
import { LeadOriginChip } from './UnifiedLeadsTable';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { adsService } from '@/services/ads';
import type { AdLead } from '@/types/ads';

const yesNo = (v: boolean | null, yes: string, no: string, unknown: string) => (v === null ? unknown : v ? yes : no);

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-3 py-1.5 border-b border-border-subtle last:border-b-0">
      <dt className="text-[0.75rem] text-text-tertiary w-36 shrink-0">{label}</dt>
      <dd className="text-body-sm text-text-primary min-w-0 break-words">{children}</dd>
    </div>
  );
}

function Attribution({ lead }: { lead: AdLead }) {
  const t = useT();
  const ids = useAttribution(lead);
  return (
    <>
      <Row label={t('Meta campaign ID')}>{ids.campaign}</Row>
      <Row label={t('Meta ad set ID')}>{ids.adset}</Row>
    </>
  );
}

/**
 * Details of one Meta lead-form lead (the expanded row of the old Ad leads page, as a drawer): follow-up (status,
 * assignee, notes), form answers, SBI / ESAF fit with reasons, the ESAF pitch answer and the campaign / ad set it is
 * attributed to. Names, answers and notes are hidden without `ads:leads`.
 */
export function AdLeadDrawer({ open, leadId, onClose }: { open: boolean; leadId: string | null; onClose: () => void }) {
  const t = useT();
  // Same query as the ads module, so an ESAF answer saved here refreshes there too ("ads:" is invalidated).
  const leads = useQuery('ads:leads:all:', () => adsService.leads({}), {
    enabled: open,
    isEmpty: () => false,
  });
  const lead = leads.data?.find((l) => l.id === leadId);
  return (
    <Drawer
      open={open}
      onClose={onClose}
      width="w-full sm:max-w-md"
      title={
        <span className="flex items-center gap-2">
          <Icon name="assignment" className="text-primary-container" />
          {t('Lead form lead')}
        </span>
      }
    >
      <QueryState
        query={leads}
        loading={
          <div className="space-y-3">
            <Skeleton className="h-10" />
            <Skeleton className="h-28" />
          </div>
        }
        error={(err, retry) => <ErrorState title={t('Could not load this lead')} error={err} onRetry={retry} />}
      >
        {() =>
          !lead ? (
            <EmptyState
              icon="person_search"
              title={t('Lead not found')}
              description={t('No lead with id "{id}" was found.', {
                id: leadId ?? '',
              })}
            />
          ) : (
            <div className="space-y-5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="font-heading text-[1.25rem] font-bold text-text-primary">{lead.name ?? t('Hidden')}</p>
                  <p className="text-body-sm text-text-secondary tnum">{lead.phone ?? '—'}</p>
                </div>
                <span className="flex flex-col items-end gap-1">
                  <LeadPlatformChip platform={lead.platform ?? null} />
                  <LeadOriginChip origin="ad_form" />
                </span>
              </div>
              <section aria-label={t('SBI / ESAF fit')} className="rounded-xl border border-border-strong p-4 space-y-2">
                <QualificationBadge status={lead.qualificationStatus} />
                <ReasonList status={lead.qualificationStatus} reasons={lead.sbiReasons} className="block" />
                <EsafPitchControl lead={lead} />
              </section>
              <AdLeadWorkflow lead={lead} />
              <dl>
                <Row label={t('Ad')}>{lead.adName ?? '—'}</Row>
                <Row label={t('Campaign')}>{lead.campaignName ?? '—'}</Row>
                <Attribution lead={lead} />
                <Row label={t('Date')}>{formatDateTime(lead.createdTime)}</Row>
                <Row label={t('Pincode')}>
                  {lead.submittedPincode ?? '—'}
                  {lead.pincodeMatch !== null && (
                    <span className={cn('ml-2 text-[0.75rem]', lead.pincodeMatch ? 'text-status-active' : 'text-text-tertiary')}>
                      {lead.pincodeMatch ? t('In the SBI area') : t('Outside the SBI area')}
                    </span>
                  )}
                </Row>
                <Row label={t('Education')}>{lead.educationLevel ?? t('Not known')}</Row>
                <Row label={t('Can invest')}>{yesNo(lead.canInvest, t('Yes'), t('No'), t('Not known'))}</Row>
              </dl>
              <div>
                <h3 className="text-label-md font-semibold text-text-primary mb-1">{t('Form answers')}</h3>
                {lead.answers ? (
                  <dl>
                    {lead.answers.map((a, i) => (
                      <Row key={`${a.question}-${i}`} label={a.question}>
                        {a.answer || '—'}
                      </Row>
                    ))}
                  </dl>
                ) : (
                  <p className="text-text-tertiary text-[0.75rem] flex items-center gap-1">
                    <Icon name="lock" className="text-[0.875rem]" />
                    {t('Names, phone numbers and answers are visible to editors and admins only.')}
                  </p>
                )}
              </div>
            </div>
          )
        }
      </QueryState>
    </Drawer>
  );
}
