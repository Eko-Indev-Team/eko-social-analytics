import { useState } from 'react';
import { DemoBadge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Field, Select, TextInput, Toggle } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { reporterService, type ReporterPreview, type ReportKind } from '@/services/agentsReporter';
import { SettingsSection } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

/** Defaults mirror `backend/app/agents/reporter.py` (the server fills in any key that is missing). */
const SECTIONS: { key: string; label: string }[] = [
  { key: 'leads', label: 'Leads by platform and origin' },
  { key: 'qualified', label: 'Qualified leads (SBI / ESAF strong)' },
  { key: 'spend', label: 'Total spent and cost per lead' },
  { key: 'topAds', label: 'Top ads' },
  { key: 'topPosts', label: 'Top posts' },
  { key: 'agentActions', label: 'Agent actions approved and pending' },
  { key: 'issues', label: 'Issues from the Ops watchdog' },
  { key: 'facebookPage', label: 'Facebook Page growth' },
];
const DAYS = [
  { key: 'mon', label: 'Monday' },
  { key: 'tue', label: 'Tuesday' },
  { key: 'wed', label: 'Wednesday' },
  { key: 'thu', label: 'Thursday' },
  { key: 'fri', label: 'Friday' },
  { key: 'sat', label: 'Saturday' },
  { key: 'sun', label: 'Sunday' },
];
const AREA = 'w-full px-3 py-2 bg-surface-card border border-border-strong rounded-lg text-sm text-text-primary focus:outline-none focus:border-border-focused';

export function parseRecipients(text: string): string[] {
  return [...new Set(text.split(/[,;\s]+/).map((s) => s.trim().toLowerCase()).filter((s) => /^[^@\s]+@[^@\s]+\.[a-z]{2,}$/.test(s)))];
}

/** The report as it would be sent now, rendered in a sandboxed frame (nothing is sent). */
export function ReportPreviewPanel() {
  const t = useT();
  const [kind, setKind] = useState<ReportKind>('daily');
  const [preview, setPreview] = useState<ReporterPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async (k: ReportKind) => {
    setKind(k);
    setLoading(true);
    setError(null);
    try {
      setPreview(await reporterService.preview(k));
    } catch (e) {
      setError(e instanceof Error ? e.message : t('The preview could not be loaded.'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <SettingsSection title="Report preview">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" icon="visibility" loading={loading && kind === 'daily'} onClick={() => void load('daily')}>
          {t('Preview daily report')}
        </Button>
        <Button size="sm" icon="date_range" loading={loading && kind === 'weekly'} onClick={() => void load('weekly')}>
          {t('Preview weekly report')}
        </Button>
        {isDemoMode && <DemoBadge />}
      </div>
      <p className="text-[0.75rem] text-text-tertiary">{t('Shows the saved settings with the numbers as of now. Nothing is sent.')}</p>
      {error && (
        <p role="alert" className="text-[0.75rem] text-error font-medium">
          {error}
        </p>
      )}
      {preview && (
        <div className="space-y-2" data-testid="report-preview">
          <p className="text-label-md font-semibold text-text-primary">{preview.subject}</p>
          <p className="text-[0.75rem] text-text-secondary">
            {preview.recipients.length
              ? t('To: {list}', { list: preview.recipients.join(', ') })
              : t('No recipients: add team emails above (default: active Owners and Admins).')}
          </p>
          {!preview.smtpConfigured && <Notice tone="warning">{t('SMTP is not configured, so the report cannot be emailed.')}</Notice>}
          {preview.smtpConfigured && preview.emailEnabled === false && (
            <Notice tone="warning">{t('Email is switched off for NADIA, so the report cannot be emailed.')}</Notice>
          )}
          {!!preview.notOptedIn?.length && (
            <p className="text-[0.75rem] text-text-tertiary">
              {t('Left out: {list}. They have not switched on email in their notification settings.', { list: preview.notOptedIn.join(', ') })}
            </p>
          )}
          {preview.notes.map((n) => (
            <p key={n} className="text-[0.75rem] text-text-tertiary">
              {n}
            </p>
          ))}
          <iframe
            title={t('Report preview')}
            sandbox=""
            srcDoc={preview.html}
            className="w-full h-[420px] rounded-lg border border-border-strong bg-white"
          />
          <p className="text-[0.75rem] text-text-tertiary">
            {preview.sheet.configured ? t('The tracker sheet will be updated after approval.') : t('Tracker sheet: {detail}', { detail: preview.sheet.detail })}
          </p>
        </div>
      )}
    </SettingsSection>
  );
}

/** Reporter: recipients, schedule, sections on/off, templates, tracker sheet, and the report preview. */
export function ReporterSettings({ value, onChange, readOnly }: AgentSettingsPanelProps) {
  const t = useT();
  const set = (patch: Record<string, unknown>) => onChange({ ...value, ...patch });
  const sections = { ...Object.fromEntries(SECTIONS.map((s) => [s.key, true])), ...((value.sections as Record<string, boolean>) ?? {}) };
  const recipients = Array.isArray(value.recipients) ? (value.recipients as string[]) : [];
  const area = (key: string, label: string, hint: string, fallback: string, rows = 3) => (
    <Field label={t(label)} htmlFor={`rep-${key}`} hint={t(hint)}>
      <textarea id={`rep-${key}`} value={String(value[key] ?? fallback)} disabled={readOnly} rows={rows} onChange={(e) => set({ [key]: e.target.value })} className={AREA} />
    </Field>
  );

  return (
    <div className="space-y-3" data-testid="settings-reporter">
      <SettingsSection title="Recipients">
        <Field label={t('Team emails')} htmlFor="rep-recipients" hint={t('Comma or line separated. Empty = active Owners and Admins. Only addresses in the allowed email domain receive it.')}>
          <textarea
            id="rep-recipients"
            defaultValue={recipients.join('\n')}
            disabled={readOnly}
            rows={2}
            onBlur={(e) => set({ recipients: parseRecipients(e.target.value) })}
            className={AREA}
          />
        </Field>
      </SettingsSection>

      <SettingsSection title="Schedule (IST)">
        <Toggle checked={value.dailyEnabled !== false} disabled={readOnly} onChange={(v) => set({ dailyEnabled: v })} label={t('Daily report')} />
        <Field label={t('Daily at')} htmlFor="rep-daily-at">
          <TextInput id="rep-daily-at" type="time" value={String(value.dailyAt ?? '19:00')} disabled={readOnly} onChange={(e) => set({ dailyAt: e.target.value })} />
        </Field>
        <Toggle checked={value.weeklyEnabled !== false} disabled={readOnly} onChange={(v) => set({ weeklyEnabled: v })} label={t('Weekly report (with week-over-week and the Friday win)')} />
        <div className="grid grid-cols-2 gap-2">
          <Field label={t('Weekly on')} htmlFor="rep-weekly-day">
            <Select id="rep-weekly-day" value={String(value.weeklyDay ?? 'fri')} disabled={readOnly} onChange={(e) => set({ weeklyDay: e.target.value })}>
              {DAYS.map((d) => (
                <option key={d.key} value={d.key}>
                  {t(d.label)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('Weekly at')} htmlFor="rep-weekly-at">
            <TextInput id="rep-weekly-at" type="time" value={String(value.weeklyAt ?? '17:00')} disabled={readOnly} onChange={(e) => set({ weeklyAt: e.target.value })} />
          </Field>
        </div>
        <p className="text-[0.75rem] text-text-tertiary">{t('The agent schedule above should stay "every 30m" so it can catch these times and track spend.')}</p>
      </SettingsSection>

      <SettingsSection title="Sections">
        {SECTIONS.map((s) => (
          <Toggle
            key={s.key}
            checked={sections[s.key] !== false}
            disabled={readOnly}
            onChange={(v) => set({ sections: { ...sections, [s.key]: v } })}
            label={t(s.label)}
          />
        ))}
      </SettingsSection>

      <SettingsSection title="Template">
        <Field label={t('Subject')} htmlFor="rep-subject" hint={t('Placeholders: {report}, {period}, {date}.')}>
          <TextInput id="rep-subject" value={String(value.subjectTemplate ?? 'NADIA {report} report: {period}')} disabled={readOnly} onChange={(e) => set({ subjectTemplate: e.target.value })} />
        </Field>
        {area('template', 'Email body', 'Placeholders: {sections} (the numbers), {report}, {period}, {friday_win}, {meta_synced}, {leads}, {qualified}.', '', 6)}
        {area('fridayWinTemplate', 'Friday win line (English)', 'Placeholders: {leads}, {leads_delta}, {qualified}, {top_ad}, {spend}.', '', 2)}
        {area('fridayWinTemplateHi', 'Friday win line (Hindi)', 'Same placeholders as the English line.', '', 2)}
        <Field label={t('Friday win language')} htmlFor="rep-language">
          <Select id="rep-language" value={String(value.language ?? 'en')} disabled={readOnly} onChange={(e) => set({ language: e.target.value })}>
            <option value="en">{t('English')}</option>
            <option value="hi">{t('Hindi')}</option>
            <option value="both">{t('Both')}</option>
          </Select>
        </Field>
      </SettingsSection>

      <SettingsSection title="Tracker Google Sheet (optional)">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          <Field label={t('Sheet id')} htmlFor="rep-sheet-id" hint={t('From the sheet link: docs.google.com/spreadsheets/d/<id>/. Needs GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON on the server.')}>
            <TextInput id="rep-sheet-id" value={String(value.sheetId ?? '')} disabled={readOnly} onChange={(e) => set({ sheetId: e.target.value.trim() })} />
          </Field>
          <Field label={t('Tab name')} htmlFor="rep-sheet-tab">
            <TextInput id="rep-sheet-tab" value={String(value.sheetTab ?? 'NADIA tracker')} disabled={readOnly} onChange={(e) => set({ sheetTab: e.target.value })} />
          </Field>
        </div>
      </SettingsSection>

      <ReportPreviewPanel />
    </div>
  );
}
