import { useRef, useState } from 'react';
import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { Notice, ProgressBar } from '@/components/ui/Misc';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { formatNumber } from '@/lib/format';
import { funnelService, type FunnelRow, type OutcomesUploadResult } from '@/services/agentsFunnel';
import type { AgentSettingsPanelProps } from './types';

const money = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `₹${Math.round(v).toLocaleString('en-IN')}`);
/** File → text (FileReader works everywhere, including older browsers and jsdom). */
function readText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error ?? new Error('read failed'));
    reader.readAsText(file);
  });
}

const PLATFORM_LABEL: Record<string, string> = { facebook: 'Facebook ads', instagram: 'Instagram ads', instagram_organic: 'Instagram (organic)' };

function FunnelTable({ title, rows, nameLabel }: { title: string; rows: FunnelRow[]; nameLabel: string }) {
  const t = useT();
  if (!rows.length) return null;
  return (
    <div className="overflow-x-auto">
      <p className="text-label-sm text-text-primary font-semibold mb-1">{title}</p>
      <table className="w-full text-left border-collapse text-[0.75rem]">
        <thead>
          <tr>
            <th className="py-1.5 px-2">{nameLabel}</th>
            <th className="py-1.5 px-2 text-right">{t('Applications')}</th>
            <th className="py-1.5 px-2 text-right">{t('CSPs')}</th>
            <th className="py-1.5 px-2 text-right">{t('Per application')}</th>
            <th className="py-1.5 px-2 text-right">{t('Per CSP')}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border-subtle">
          {rows.slice(0, 8).map((r) => (
            <tr key={r.name}>
              <td className="py-1.5 px-2 text-text-secondary">{t(PLATFORM_LABEL[r.name] ?? r.name)}</td>
              <td className="py-1.5 px-2 text-right tnum">{formatNumber(r.applications)}</td>
              <td className="py-1.5 px-2 text-right tnum">{formatNumber(r.onboarded)}</td>
              <td className="py-1.5 px-2 text-right tnum">{money(r.costPerApplication)}</td>
              <td className="py-1.5 px-2 text-right tnum font-semibold">{money(r.costPerOnboarded)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Funnel ROI: goal, Kiosk KAI window, outcome CSV upload (matched / unmatched) and the live funnel summary. */
export function FunnelRoiSettings({ value, onChange, readOnly }: AgentSettingsPanelProps) {
  const t = useT();
  const summary = useQuery('agents:funnel_roi:summary', funnelService.summary);
  const fileRef = useRef<HTMLInputElement>(null);
  const [mode, setMode] = useState<'replace' | 'append'>('replace');
  const [result, setResult] = useState<OutcomesUploadResult | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const upload = useMutation((csv: string, m: 'replace' | 'append') => funnelService.upload(csv, m), {
    invalidate: ['agents:funnel_roi:'],
    onSuccess: setResult,
  });
  const set = (patch: Record<string, unknown>) => onChange({ ...value, ...patch });
  const basis = value.goalBasis === 'csp_value' ? 'csp_value' : 'spend';

  const onFile = async (file: File | undefined) => {
    setFileError(null);
    setResult(null);
    if (!file) return;
    if (file.size > 2_000_000) {
      setFileError(t('The file is larger than 2 MB.'));
      return;
    }
    await upload.mutate(await readText(file), mode);
    if (fileRef.current) fileRef.current.value = '';
  };

  const s = summary.data;
  return (
    <fieldset className="space-y-4" data-testid="settings-funnel_roi">
      <legend className="text-label-sm text-text-primary font-semibold mb-1">{t('Funnel ROI')}</legend>
      <div className="grid grid-cols-2 gap-2">
        <Field label={t('Goal (₹)')} htmlFor="fr-goal" hint={t('₹1 crore = 10000000')}>
          <TextInput id="fr-goal" type="number" min={0} value={String(value.goalAmount ?? 10000000)} disabled={readOnly}
            onChange={(e) => set({ goalAmount: Math.max(0, Number(e.target.value) || 0) })} />
        </Field>
        <Field label={t('Goal measured as')} htmlFor="fr-basis">
          <Select id="fr-basis" value={basis} disabled={readOnly} onChange={(e) => set({ goalBasis: e.target.value })}>
            <option value="spend">{t('Meta ad spend so far')}</option>
            <option value="csp_value">{t('Onboarded CSPs × value per CSP')}</option>
          </Select>
        </Field>
        {basis === 'csp_value' && (
          <Field label={t('Value per onboarded CSP (₹)')} htmlFor="fr-value">
            <TextInput id="fr-value" type="number" min={0} value={value.valuePerCsp == null ? '' : String(value.valuePerCsp)} disabled={readOnly}
              onChange={(e) => set({ valuePerCsp: e.target.value === '' ? null : Math.max(0, Number(e.target.value) || 0) })} />
          </Field>
        )}
        <Field label={t('Goal starts')} htmlFor="fr-goal-start">
          <TextInput id="fr-goal-start" type="date" value={String(value.goalStart ?? '2026-10-01')} disabled={readOnly}
            onChange={(e) => set({ goalStart: e.target.value })} />
        </Field>
        <Field label={t('Goal ends')} htmlFor="fr-goal-end">
          <TextInput id="fr-goal-end" type="date" value={String(value.goalEnd ?? '2026-12-31')} disabled={readOnly}
            onChange={(e) => set({ goalEnd: e.target.value })} />
        </Field>
        <Field label={t('Alert when behind pace by (points)')} htmlFor="fr-margin" hint={t('One alert a week, only when the goal is off track.')}>
          <TextInput id="fr-margin" type="number" min={0} max={100} value={String(value.offTrackMarginPct ?? 10)} disabled={readOnly}
            onChange={(e) => set({ offTrackMarginPct: Math.min(100, Math.max(0, Number(e.target.value) || 0)) })} />
        </Field>
        <Field label={t('Kiosk KAI window (days)')} htmlFor="fr-kai-days">
          <TextInput id="fr-kai-days" type="number" min={1} max={365} value={String(value.kaiDays ?? 90)} disabled={readOnly}
            onChange={(e) => set({ kaiDays: Math.min(365, Math.max(1, Number(e.target.value) || 1)) })} />
        </Field>
      </div>

      <div className="space-y-2 rounded-lg border border-border-strong p-3">
        <p className="text-label-sm text-text-primary font-semibold">{t('Outcome CSV')}</p>
        <p className="text-[0.75rem] text-text-tertiary">
          {t('Columns: phone (or lead_id), application_date, onboarded_date, csp_id, district. Rows are matched on the phone number or the lead id; phone numbers are not stored.')}
        </p>
        {readOnly ? (
          <p className="text-body-sm text-text-tertiary">{t('Only Admins and the Owner can upload outcomes.')}</p>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label={t('Upload mode')} value={mode} onChange={(e) => setMode(e.target.value as 'replace' | 'append')} className="w-auto">
              <option value="replace">{t('Replace earlier rows')}</option>
              <option value="append">{t('Add to earlier rows')}</option>
            </Select>
            <input ref={fileRef} type="file" accept=".csv,text/csv" aria-label={t('Outcome CSV file')} className="hidden" onChange={(e) => void onFile(e.target.files?.[0])} />
            <Button size="sm" icon="upload_file" loading={upload.isPending} onClick={() => fileRef.current?.click()}>
              {t('Upload CSV')}
            </Button>
          </div>
        )}
        {fileError && <p role="alert" className="text-[0.75rem] text-error font-medium">{fileError}</p>}
        {result && (
          <div className="space-y-1" data-testid="fr-upload-result">
            <div className="flex flex-wrap gap-1.5">
              <Badge tone="neutral">{t('{n} rows', { n: result.rows })}</Badge>
              <Badge tone="active">{t('{n} matched', { n: result.matched })}</Badge>
              <Badge tone="amber">{t('{n} not matched', { n: result.unmatched })}</Badge>
              {result.rejected > 0 && <Badge tone="error">{t('{n} rejected', { n: result.rejected })}</Badge>}
            </div>
            {result.rejectedRows.length > 0 && (
              <ul className="text-[0.75rem] text-text-tertiary list-disc pl-4">
                {result.rejectedRows.slice(0, 5).map((r) => (
                  <li key={r.line}>{t('Line {line}: {reason}', { line: r.line, reason: r.reason })}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      <div className="space-y-3 rounded-lg border border-border-strong bg-surface-card-subtle p-3" data-testid="fr-summary">
        <div className="flex items-center gap-2">
          <p className="text-label-sm text-text-primary font-semibold">{t('Funnel summary')}</p>
          {isDemoMode && <DemoBadge />}
        </div>
        {summary.status === 'loading' && <p className="text-body-sm text-text-tertiary">{t('Loading…')}</p>}
        {summary.status === 'error' && <p className="text-body-sm text-error">{summary.error?.message}</p>}
        {s && (
          <>
            <div className="grid grid-cols-2 gap-2 text-body-sm">
              <div>{t('Meta spend')}: <strong className="tnum">{money(s.totals.spend)}</strong></div>
              <div>{t('Outcome rows')}: <strong className="tnum">{formatNumber(s.totals.outcomeRows)}</strong> ({t('{n} not matched', { n: s.totals.unmatchedRows })})</div>
              <div>{t('Applications')}: <strong className="tnum">{formatNumber(s.totals.applications)}</strong></div>
              <div>{t('Onboarded CSPs')}: <strong className="tnum">{formatNumber(s.totals.onboarded)}</strong></div>
              <div>{t('Cost per application')}: <strong className="tnum">{money(s.totals.costPerApplication)}</strong></div>
              <div>{t('Cost per CSP')}: <strong className="tnum">{money(s.totals.costPerOnboarded)}</strong></div>
            </div>
            <div>
              <div className="flex justify-between text-[0.75rem] text-text-secondary">
                <span>{t('Goal {amount}', { amount: money(s.goal.amount) })}</span>
                <span>{s.goal.progressPct === null ? t('Not computable yet') : `${s.goal.progressPct}%`}</span>
              </div>
              <ProgressBar value={s.goal.progressPct ?? 0} label={t('Goal progress')} />
            </div>
            <FunnelTable title={t('By campaign')} rows={s.byCampaign} nameLabel={t('Campaign')} />
            <FunnelTable title={t('By platform')} rows={s.byPlatform} nameLabel={t('Platform')} />
            <FunnelTable title={t('By district (no spend by district)')} rows={s.byDistrict} nameLabel={t('District')} />
            {s.kai.status === 'ok' ? (
              <Notice tone="info" title={t('Kiosk KAI')}>
                {t('{submitted} submitted applications in {days} days, {meta} from Meta sources. {joined} campaign(s) joined, {unjoined} cannot be joined.', {
                  submitted: s.kai.total?.submitted ?? 0,
                  days: s.kai.windowDays ?? 0,
                  meta: s.kai.metaSubmitted ?? 0,
                  joined: s.kai.joinedCampaigns ?? 0,
                  unjoined: s.kai.unjoinedCampaigns ?? 0,
                })}
                {(s.kai.caveats ?? []).slice(0, 3).map((c) => (
                  <span key={c} className="block text-[0.75rem] text-text-tertiary mt-1">{c}</span>
                ))}
              </Notice>
            ) : (
              <p className="text-[0.75rem] text-text-tertiary">
                {t('Kiosk KAI: {status}', { status: s.kai.status === 'not_configured' ? t('not configured (KIOSK_KAI_TOKEN is not set)') : s.kai.status === 'not_run' ? t('not read yet (run the agent)') : (s.kai.detail ?? t('error')) })}
              </p>
            )}
          </>
        )}
      </div>
    </fieldset>
  );
}
