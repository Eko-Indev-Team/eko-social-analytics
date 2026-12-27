import { useAuth } from '@/app/AuthContext';
import { LeadStatusBadge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { LeadPlatformChip, PlatformIcons } from '@/components/ui/Platform';
import { useToast } from '@/components/ui/Toast';
import { Pagination, TableShell, Td, Th, Tr } from '@/components/tables/DataTable';
import { QualificationBadge, qualificationLabel } from '@/features/ads/QualificationBadge';
import { formatDateTime } from '@/features/ads/adsFormat';
import { AttributionChip } from '@/features/leads/LeadAttribution';
import { useMutation } from '@/hooks/useMutation';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import { adsService } from '@/services/ads';
import { leadService } from '@/services/leads';
import type { LeadStatus } from '@/types/domain';
import { leadOrigin, splitUnifiedId, type LeadOrigin, type UnifiedLead } from '@/types/unifiedLeads';

const LEAD_STATUSES: LeadStatus[] = ['new', 'contacted', 'qualified', 'converted', 'lost'];
const isLeadStatus = (v: unknown): v is LeadStatus => LEAD_STATUSES.includes(v as LeadStatus);

/**
 * "Pitch ESAF" Yes / No for either kind of lead: an ad lead saves `PATCH /ads/leads/{id}`, an Instagram lead
 * `PATCH /leads/{id}`; the server recomputes the status either way. Shown when ESAF is worth pitching or was answered.
 */
export function UnifiedEsafPitch({ lead }: { lead: UnifiedLead }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const { kind, rawId } = splitUnifiedId(lead.id);
  const save = useMutation(
    async (value: 'yes' | 'no' | null) => {
      if (kind === 'ad') return (await adsService.updateLead(rawId, { esafResponse: value })).qualificationStatus;
      return (await leadService.updateQualification(rawId, { esafResponse: value })).qualificationStatus ?? null;
    },
    {
      invalidate: ['leads:', 'ads:'],
      onSuccess: (status) =>
        toast({
          tone: isDemoMode ? 'demo' : 'success',
          title: t('ESAF answer saved'),
          description: status
            ? t('Status is now: {status}', {
                status: t(qualificationLabel(status)),
              })
            : undefined,
        }),
      onError: (e) =>
        toast({
          tone: 'error',
          title: t('Could not save the ESAF answer'),
          description: e.message,
        }),
    },
  );
  const current = lead.esafResponse ?? null;
  // Below 12th fails ESAF, so there is nothing to pitch; an unknown education (null) is not treated as "no".
  if (!current && lead.educationOk === false) return <span className="text-[0.75rem] text-text-tertiary">{t('No ESAF pitch (below 12th)')}</span>;
  if (!current && lead.qualificationStatus !== 'esaf_pitch') return <span className="text-[0.75rem] text-text-tertiary">—</span>;
  const text = current === 'yes' ? t('Said yes to ESAF') : current === 'no' ? t('Said no to ESAF') : t('ESAF not pitched yet');
  if (!can('write')) return <span className="text-[0.75rem] text-text-tertiary">{text}</span>;

  const option = (value: 'yes' | 'no', label: string, icon: string) => {
    const active = current === value;
    return (
      <button
        type="button"
        aria-pressed={active}
        disabled={save.isPending}
        title={active ? t('Click again to clear') : undefined}
        onClick={(e) => {
          e.stopPropagation();
          void save.mutate(active ? null : value);
        }}
        className={cn(
          'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[0.75rem] font-semibold transition-colors disabled:opacity-60',
          active
            ? value === 'yes'
              ? 'bg-status-active-subtle border-status-active/50 text-status-active'
              : 'bg-error-container border-error/40 text-error'
            : 'border-border-strong text-text-secondary hover:text-text-primary hover:bg-surface-canvas',
        )}
      >
        <Icon name={icon} className="text-[0.875rem]" />
        {label}
      </button>
    );
  };
  return (
    <div
      className="flex items-center gap-1.5 flex-nowrap"
      role="group"
      aria-label={t('ESAF answer for {name}', { name: lead.name ?? lead.id })}
      onClick={(e) => e.stopPropagation()}
    >
      {option('yes', t('Yes'), 'thumb_up')}
      {option('no', t('No'), 'thumb_down')}
    </div>
  );
}

/** English labels (msg-marked); translate with t() where shown. */
export const LEAD_ORIGIN_LABEL: Record<LeadOrigin, string> = {
  ad_form: msg('Ad form'),
  website: msg('Website'),
  comment: msg('Comment'),
  dm: msg('DM'),
  other: msg('Other'),
};
const ORIGIN_ICON: Record<LeadOrigin, string> = { ad_form: 'assignment', website: 'language', comment: 'chat_bubble', dm: 'mail', other: 'more_horiz' };

/** Secondary chip: where the lead came from (after its platform). */
export function LeadOriginChip({ origin }: { origin: LeadOrigin }) {
  const t = useT();
  return (
    <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-medium text-text-tertiary bg-surface-canvas whitespace-nowrap" data-testid="lead-origin-chip">
      <Icon name={ORIGIN_ICON[origin]} className="text-[0.8125rem]" />
      {t(LEAD_ORIGIN_LABEL[origin])}
    </span>
  );
}

export interface UnifiedLeadsTableModel {
  rows: UnifiedLead[];
  page: number;
  pageCount: number;
  setPage: (p: number) => void;
  pageSize: number;
  setPageSize: (n: number) => void;
  total: number;
}

/** One table for both kinds of lead: platform icon, who, source, where, when, pipeline status, SBI / ESAF fit and the ESAF pitch. */
export function UnifiedLeadsTable({ table, onOpen, selectedId }: { table: UnifiedLeadsTableModel; onOpen: (lead: UnifiedLead) => void; selectedId?: string | null }) {
  const t = useT();
  const rangeStart = table.total === 0 ? 0 : (table.page - 1) * table.pageSize + 1;
  const rangeEnd = Math.min(table.total, table.page * table.pageSize);
  return (
    <>
      <TableShell>
        <thead>
          <tr>
            <Th>{t('Lead')}</Th>
            <Th>{t('Source')}</Th>
            <Th>{t('Where')}</Th>
            <Th>{t('Date')}</Th>
            <Th>{t('Status')}</Th>
            <Th>{t('SBI / ESAF fit')}</Th>
            <Th>{t('ESAF pitch')}</Th>
            <Th className="w-8 px-2">
              <span className="sr-only">{t('Open')}</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {table.rows.map((l) => {
            const kiosk = l.kind === 'kiosk';
            const platformName = kiosk ? t('Kiosk Application Form') : l.platform === 'facebook' ? t('Facebook') : l.platform === 'instagram' ? t('Instagram') : t('Platform not known');
            return (
              <Tr key={l.id} onClick={() => onOpen(l)} selected={selectedId === l.id} className="group" label={t('Open lead {name}', { name: l.name ?? t('Hidden') })}>
                <Td>
                  <div className="flex items-center gap-2.5 min-w-[11rem]">
                    <span title={platformName} className="shrink-0 flex">
                      {kiosk ? (
                        <Icon name="storefront" className="text-[1.25rem] text-gold" />
                      ) : l.platform ? (
                        <PlatformIcons platform={l.platform} className="h-5 w-5" />
                      ) : (
                        <Icon name="help" className="text-[1.25rem] text-text-tertiary" />
                      )}
                      <span className="sr-only">{platformName}</span>
                    </span>
                    <span className="min-w-0">
                      <span className="block font-semibold group-hover:text-primary-container transition-colors">{l.name ?? t('Hidden')}</span>
                      <span className="block text-[0.75rem] text-text-tertiary tnum">{l.phoneMasked ?? '—'}</span>
                    </span>
                  </div>
                </Td>
                <Td>
                  <span className="flex flex-wrap items-center gap-1 mb-1">
                    {l.attribution ? <AttributionChip attribution={l.attribution} /> : !kiosk && <LeadPlatformChip platform={l.platform} />}
                    <LeadOriginChip origin={leadOrigin(l)} />
                  </span>
                  <span className="block text-body-sm text-text-primary whitespace-nowrap">{l.sourceLabel}</span>
                  <span className="block max-w-[14rem] truncate text-[0.75rem] text-text-tertiary">{[l.campaignName, l.adName].filter(Boolean).join(' · ') || '—'}</span>
                </Td>
                <Td className="text-text-secondary">
                  <span className="block max-w-[10rem] truncate">{l.location ?? '—'}</span>
                  {l.pincode && <span className="block text-[0.75rem] text-text-tertiary tnum">{t('PIN {code}', { code: l.pincode })}</span>}
                </Td>
                <Td className="whitespace-nowrap text-text-secondary">{l.createdAt ? formatDateTime(l.createdAt) : '—'}</Td>
                <Td>
                  {isLeadStatus(l.status) ? <LeadStatusBadge status={l.status} /> : <span className="text-[0.75rem] text-text-tertiary">{kiosk ? t('Applied') : t('Form lead')}</span>}
                  {l.assigneeName && (
                    <span className="mt-1 flex items-center gap-1 text-[0.75rem] text-text-tertiary whitespace-nowrap">
                      <Icon name="person" className="text-[0.875rem]" />
                      {l.assigneeName}
                    </span>
                  )}
                </Td>
                <Td>
                  <QualificationBadge status={l.qualificationStatus} />
                </Td>
                <Td>
                  <UnifiedEsafPitch lead={l} />
                </Td>
                <Td align="right" className="px-2 text-text-tertiary group-hover:text-text-primary">
                  <Icon name="chevron_right" className="text-[1.125rem]" />
                </Td>
              </Tr>
            );
          })}
        </tbody>
      </TableShell>
      <Pagination
        page={table.page}
        pageCount={table.pageCount}
        onPage={table.setPage}
        rangeStart={rangeStart}
        rangeEnd={rangeEnd}
        total={table.total}
        pageSize={table.pageSize}
        onPageSize={table.setPageSize}
        pageSizes={[10, 25, 50]}
      />
    </>
  );
}
