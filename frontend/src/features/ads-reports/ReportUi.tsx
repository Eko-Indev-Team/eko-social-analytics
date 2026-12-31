import type { ReactNode } from 'react';
import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Card, CardHeader } from '@/components/ui/Card';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { TableShell, Td, Th, Tr } from '@/components/tables/DataTable';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import type { MissingInsights } from '@/types/ads';
import type { Confidence, ExperimentVerdict, ReportCell, ReportColumn, StatusCounts } from '@/types/adsReports';
import { CONFIDENCE_LABEL, formatCell, STATUS_LABEL, STATUS_ORDER, VERDICT_ICON, VERDICT_TONE } from './reportFormat';

const VERDICT_LABEL: Record<ExperimentVerdict, string> = {
  worked: msg('Clear result'),
  didnt: msg("Didn't work"),
  mixed: msg('Mixed result'),
  unclear: msg("Can't tell yet"),
  notyet: msg('Not tried yet'),
  problem: msg('Problem found'),
};

/** Section card with a title row and padded body. */
export function ReportSection({
  title,
  subtitle,
  icon,
  actions,
  children,
  className,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  icon?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <Card className={cn('p-5 space-y-4', className)}>
      <CardHeader title={title} subtitle={subtitle} actions={actions} icon={icon ? <Icon name={icon} className="text-[1.25rem] text-primary" /> : undefined} />
      {children}
    </Card>
  );
}

/**
 * Honest data-source hints: demo data, "not connected" (data from the last sync/import), signups not connected.
 * Renders nothing when everything is connected.
 */
/** M-18: ads whose insights the sync could not read are named here; the report leaves their figures out instead of counting 0. */
export function InsightsMissingNotice({ missing }: { missing?: MissingInsights[] }) {
  const t = useT();
  const list = missing ?? [];
  if (list.length === 0) return null;
  return (
    <Notice tone="warning" icon="warning" title={t('Numbers for {count} ads could not be read from Meta', { count: list.length })}>
      {t('These ads are left out of the comparison until the next successful refresh: {names}', {
        names: list.map((m) => m.adName ?? m.adId).join(', '),
      })}
    </Notice>
  );
}

export function SourceNotice({ configured, hasData, signupsConfigured, needsSignups }: { configured: boolean; hasData: boolean; signupsConfigured?: boolean; needsSignups?: boolean }) {
  const t = useT();
  if (isDemoMode)
    return (
      <Notice tone="demo" title={t('Sample data')}>
        {t('Made-up ads and people to show how this page works. Nothing here comes from Meta or the signup site.')}
      </Notice>
    );
  return (
    <>
      {!configured && hasData && (
        <Notice tone="warning" title={t('Meta Ads is not connected')}>
          {t('These numbers are from the last import or sync and will not refresh. An admin connects Meta Ads on the Facebook page.')}
        </Notice>
      )}
      {needsSignups && !signupsConfigured && (
        <Notice tone="info" title={t('Website signups are not connected')}>
          {t('Website ads show 0 results until the signup admin is set up (EKO_SIGNUP_ADMIN_BASE_URL, user and password in backend/.env).')}
        </Notice>
      )}
    </>
  );
}

/** Small "Sample data" badge for page headers in demo mode. */
export function DemoTitleBadge() {
  return isDemoMode ? <DemoBadge /> : null;
}

export function VerdictBadge({ verdict, label }: { verdict: ExperimentVerdict; label?: string }) {
  const t = useT();
  return (
    <Badge tone={VERDICT_TONE[verdict] ?? 'neutral'} icon={VERDICT_ICON[verdict] ?? 'help'}>
      {VERDICT_LABEL[verdict] ? t(VERDICT_LABEL[verdict]) : label}
    </Badge>
  );
}

export function ConfidenceBadge({ confidence, why }: { confidence: Confidence; why?: string }) {
  const t = useT();
  return (
    <span className="inline-flex items-center gap-1.5 text-[0.75rem] text-text-secondary" title={why}>
      <Badge tone={confidence === 'High' ? 'active' : confidence === 'Medium' ? 'amber' : 'neutral'}>{t(CONFIDENCE_LABEL[confidence] ?? confidence)}</Badge>
      {why && <span className="text-text-tertiary">({why})</span>}
    </span>
  );
}

/** Bar colour per status in the progress-tiles look (mint, sky, amber, pink, slate). */
const STATUS_BAR: Record<keyof StatusCounts, string> = {
  sbiStrong: '#6ee7b7',
  esafStrong: '#7dd3fc',
  esafPitch: '#fbbf24',
  needsInfo: '#f472b6',
  notQualified: '#cbd5e1',
};

/**
 * The five lead statuses as a progress panel (sample 1 look): glass tiles on a deep-teal panel, each with its share of
 * all leads and a thin bar. "Strongly qualified" = SBI + ESAF.
 */
export function StatusCountsStrip({ counts, className }: { counts: StatusCounts; className?: string }) {
  const t = useT();
  const total = STATUS_ORDER.reduce((a, k) => a + (counts[k] ?? 0), 0);
  return (
    <ProgressPanel count={5} className={className}>
      {STATUS_ORDER.map((k) => {
        const n = counts[k] ?? 0;
        return <ProgressTile key={k} label={STATUS_LABEL[k]} value={n} color={STATUS_BAR[k]} share={shareOf(n, total)} caption={t('Share of all leads')} />;
      })}
    </ProgressPanel>
  );
}

/** Compact "SBI 3 · ESAF 4 · Pitch 26 · Check 3 · No 4" text for table cells. */
export function StatusCountsInline({ counts }: { counts: StatusCounts }) {
  const t = useT();
  const short: Record<keyof StatusCounts, string> = {
    sbiStrong: t('SBI'),
    esafStrong: t('ESAF'),
    esafPitch: t('Pitch'),
    needsInfo: t('Check'),
    notQualified: t('No'),
  };
  return (
    <span className="whitespace-nowrap text-[0.75rem] text-text-secondary tnum" title={STATUS_ORDER.map((k) => `${t(STATUS_LABEL[k])}: ${counts[k]}`).join('\n')}>
      {STATUS_ORDER.map((k, i) => (
        <span key={k}>
          {i > 0 && ' · '}
          {short[k]} <b className="text-text-primary">{counts[k]}</b>
        </span>
      ))}
    </span>
  );
}

/** Table defined by API columns (label + kind); every cell is formatted by its column kind. */
export function KindTable({ columns, rows, bestRow, caption }: { columns: ReportColumn[]; rows: ReportCell[][]; bestRow?: number | null; caption?: string }) {
  const t = useT();
  return (
    <TableShell className="rounded-lg border border-border-strong">
      {caption && <caption className="sr-only">{caption}</caption>}
      <thead>
        <tr>
          {columns.map((c, i) => (
            <Th key={`${c.label}-${i}`} align={c.kind === 'text' ? 'left' : 'right'}>
              {t(c.label)}
            </Th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, ri) => (
          <Tr key={ri} className={cn(bestRow === ri && 'bg-status-active-subtle')}>
            {columns.map((c, ci) => (
              <Td key={ci} align={c.kind === 'text' ? 'left' : 'right'} className={cn(ci === 0 && 'font-medium')}>
                {ci === 0 && bestRow === ri && <Icon name="star" filled className="text-[0.875rem] text-status-active mr-1 align-[-2px]" label={t('Best')} />}
                {formatCell(row[ci] ?? null, c.kind)}
              </Td>
            ))}
          </Tr>
        ))}
      </tbody>
    </TableShell>
  );
}
