import { useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { Badge, type Tone } from '@/components/ui/Badge';
import { Button, LinkButton } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { ErrorState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { formatSyncTime } from '@/features/synced/syncedMeta';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { reportsLiveService } from '@/services/reportsLive';
import type { AttachmentFormat, LiveSchedule, ReportRun, RunEmail, SavedLiveReport, SavedLiveReportInput } from '@/types/reportsLive';
import { ReportFigures } from './ReportFigures';

const PERIODS = [7, 28, 30, 90] as const;
const TONES: Record<SavedLiveReport['status'], Tone> = {
  ready: 'active', no_data: 'neutral', failed: 'error', queued: 'scheduled', generating: 'scheduled', scheduled: 'draft',
};

function useStatusLabel() {
  const t = useT();
  return (s: SavedLiveReport['status']) =>
    ({
      ready: t('Ready'),
      no_data: t('No synced data'),
      failed: t('Failed'),
      queued: t('Queued'),
      generating: t('Generating'),
      scheduled: t('Waiting for the first period'),
    })[s];
}

function useScheduleLabel() {
  const t = useT();
  return (s: LiveSchedule) => ({ none: t('Not scheduled'), weekly: t('Weekly (last complete Monday to Sunday)'), monthly: t('Monthly (last complete month)') })[s];
}

function useAttachmentLabel() {
  const t = useT();
  return (a: AttachmentFormat) => ({ none: t('None (link only)'), csv: t('CSV'), xlsx: t('Excel (XLSX)'), both: t('CSV and Excel') })[a];
}

/** What the outbox recorded: "sent" only counts e-mails the mail server accepted. */
function RunEmailStatus({ email }: { email: RunEmail }) {
  const t = useT();
  const leftOut = Object.values(email.attachmentsLeftOut).reduce((a, b) => a + b, 0);
  return (
    <p className="text-body-sm text-text-secondary" data-testid="run-email-status">
      {t('E-mail: {sent} accepted by the mail server ({files} with files), {pending} waiting, {failed} not sent.',
        { sent: email.sent, files: email.attachmentsSent, pending: email.pending, failed: email.failed })}
      {leftOut > 0 && ` ${t('{n} sent without files (too large or not verifiable).', { n: leftOut })}`}
    </p>
  );
}

export function StatusBadge({ status }: { status: SavedLiveReport['status'] }) {
  const label = useStatusLabel();
  return <Badge tone={TONES[status]} dot>{label(status)}</Badge>;
}

const errorText = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback);

/** Create or change a saved live report. Recipients must be members of this workspace; e-mail follows each member's own opt-in. */
function SavedReportForm({ initial, onSaved, onCancel }: { initial?: SavedLiveReport; onSaved: (r: SavedLiveReport) => void; onCancel?: () => void }) {
  const t = useT();
  const toast = useToast();
  const scheduleLabel = useScheduleLabel();
  const attachmentLabel = useAttachmentLabel();
  const [title, setTitle] = useState(initial?.title ?? '');
  const [periodDays, setPeriodDays] = useState<SavedLiveReportInput['periodDays']>((initial?.periodDays as SavedLiveReportInput['periodDays']) ?? 28);
  const [schedule, setSchedule] = useState<LiveSchedule>(initial?.schedule ?? 'none');
  const [recipients, setRecipients] = useState((initial?.recipients ?? []).join(', '));
  const [attachments, setAttachments] = useState<AttachmentFormat>(initial?.attachments ?? 'none');
  const [saving, setSaving] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const body: SavedLiveReportInput = {
      title: title.trim(), periodDays, schedule, recipients: recipients.split(/[,\s;]+/).map((x) => x.trim()).filter(Boolean), attachments,
    };
    setSaving(true);
    try {
      const saved = initial ? await reportsLiveService.updateSaved(initial.id, body) : await reportsLiveService.createSaved(body);
      onSaved(saved);
    } catch (err) {
      toast({ tone: 'error', title: errorText(err, t('Could not save the report')) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="grid grid-cols-1 md:grid-cols-2 gap-4" data-testid="saved-report-form">
      <Field label={t('Report name')} htmlFor="srf-title" required>
        <TextInput id="srf-title" value={title} maxLength={120} required onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label={t('Period for "Generate now"')} htmlFor="srf-period">
        <Select id="srf-period" value={periodDays} onChange={(e) => setPeriodDays(Number(e.target.value) as SavedLiveReportInput['periodDays'])}>
          {PERIODS.map((d) => <option key={d} value={d}>{t('Last {days} complete days', { days: d })}</option>)}
        </Select>
      </Field>
      <Field label={t('Schedule')} htmlFor="srf-schedule" hint={t('A scheduled report is generated once per completed period and sent as a notification.')}>
        <Select id="srf-schedule" value={schedule} onChange={(e) => setSchedule(e.target.value as LiveSchedule)}>
          {(['none', 'weekly', 'monthly'] as const).map((s) => <option key={s} value={s}>{scheduleLabel(s)}</option>)}
        </Select>
      </Field>
      <Field label={t('Recipients')} htmlFor="srf-recipients"
        hint={t('E-mails of members of this workspace, separated by commas. Empty: Admins and Owners. E-mail is sent only to members who switched it on.')}>
        <TextInput id="srf-recipients" value={recipients} onChange={(e) => setRecipients(e.target.value)} placeholder="name@company.com" />
      </Field>
      <Field label={t('Attach to scheduled e-mails')} htmlFor="srf-attachments"
        hint={t('The stored figures of the run, never a recalculation. Files too large to attach are left out and the e-mail links to the report.')}>
        <Select id="srf-attachments" value={attachments} onChange={(e) => setAttachments(e.target.value as AttachmentFormat)}>
          {(['none', 'csv', 'xlsx', 'both'] as const).map((a) => <option key={a} value={a}>{attachmentLabel(a)}</option>)}
        </Select>
      </Field>
      <div className="md:col-span-2 flex gap-2">
        <Button type="submit" variant="primary" loading={saving} icon="save">{initial ? t('Save changes') : t('Save and generate')}</Button>
        {onCancel && <Button type="button" onClick={onCancel}>{t('Cancel')}</Button>}
      </div>
    </form>
  );
}

/** P2-3: the saved live reports of a live workspace (list + create). */
export function SavedLiveReports() {
  const t = useT();
  const navigate = useNavigate();
  const { can } = useAuth();
  const scheduleLabel = useScheduleLabel();
  const [creating, setCreating] = useState(false);
  const q = useQuery('reports:saved-live', () => reportsLiveService.listSaved(), { isEmpty: () => false });
  const canWrite = can('write');

  return (
    <section className="space-y-3" data-testid="saved-live-reports">
      <div className="flex items-center justify-between gap-2">
        <h2 className="font-heading text-lg font-semibold text-text-primary">{t('Saved reports')}</h2>
        {canWrite && !creating && <Button icon="add" onClick={() => setCreating(true)}>{t('New saved report')}</Button>}
      </div>
      {creating && (
        <Card className="p-4">
          <SavedReportForm onCancel={() => setCreating(false)} onSaved={(r) => navigate(`/reports/saved/${encodeURIComponent(r.id)}`)} />
        </Card>
      )}
      {q.status === 'loading' && <Skeleton className="h-24" />}
      {q.status === 'error' && <ErrorState error={q.error ?? undefined} onRetry={q.refetch} />}
      {q.data && q.data.length === 0 && !creating && (
        <p className="text-body-sm text-text-tertiary">{t('No saved reports yet. Save one to keep its figures and schedule delivery.')}</p>
      )}
      {q.data && q.data.length > 0 && (
        <Card className="divide-y divide-slate-800">
          {q.data.map((r) => (
            <Link key={r.id} to={`/reports/saved/${encodeURIComponent(r.id)}`} className="flex flex-wrap items-center gap-3 p-4 hover:bg-slate-800/40"
              data-testid="saved-live-report-row">
              <span className="font-semibold text-text-primary">{r.title}</span>
              <StatusBadge status={r.status} />
              <span className="text-body-sm text-text-tertiary">{scheduleLabel(r.schedule)}</span>
              {r.latestRun && <span className="text-body-sm text-text-tertiary ml-auto">{r.latestRun.periodFrom} – {r.latestRun.periodTo}</span>}
            </Link>
          ))}
        </Card>
      )}
    </section>
  );
}

function RunRow({ run, active, to }: { run: ReportRun; active: boolean; to: string }) {
  const t = useT();
  return (
    <Link to={to} className={`flex flex-wrap items-center gap-3 p-3 hover:bg-slate-800/40 ${active ? 'bg-slate-800/60' : ''}`} data-testid="report-run-row">
      <StatusBadge status={run.status} />
      <span className="text-body-sm text-text-primary">{run.periodFrom} – {run.periodTo}</span>
      <span className="text-body-sm text-text-tertiary">{run.trigger === 'schedule' ? t('Scheduled') : t('Generated by {name}', { name: run.requestedBy ?? '' })}</span>
      {run.notifiedAt && <span className="text-body-sm text-text-tertiary ml-auto">{t('Sent {time}', { time: formatSyncTime(run.notifiedAt) })}</span>}
    </Link>
  );
}

/** One saved live report: its settings, runs, the selected run's stored figures, CSV export, Generate now. */
export function SavedLiveReportDetail() {
  const t = useT();
  const toast = useToast();
  const navigate = useNavigate();
  const { can } = useAuth();
  const scheduleLabel = useScheduleLabel();
  const attachmentLabel = useAttachmentLabel();
  const { savedId = '' } = useParams();
  const [params] = useSearchParams();
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<'generate' | 'csv' | 'xlsx' | 'delete' | null>(null);
  const q = useQuery(`reports:saved-live:${savedId}`, () => reportsLiveService.getSaved(savedId), { enabled: !!savedId, isEmpty: () => false });
  const r = q.data;
  const runId = params.get('run') ?? r?.latestRun?.id ?? '';
  const run = useQuery(`reports:saved-live:${savedId}:run:${runId}`, () => reportsLiveService.getRun(savedId, runId), {
    enabled: !!savedId && !!runId, isEmpty: () => false,
  });
  useDocumentTitle(r?.title ?? t('Saved report'));
  if (!savedId) return <Navigate to="/reports" replace />;
  const canWrite = can('write');
  const base = `/reports/saved/${encodeURIComponent(savedId)}`;

  const act = async (kind: 'generate' | 'csv' | 'xlsx' | 'delete') => {
    setBusy(kind);
    try {
      if (kind === 'generate') {
        const created = await reportsLiveService.generateNow(savedId);
        q.refetch();
        navigate(`${base}?run=${encodeURIComponent(created.id)}`);
      } else if (kind === 'csv') {
        await reportsLiveService.downloadRunCsv(savedId, runId);
      } else if (kind === 'xlsx') {
        await reportsLiveService.downloadRunXlsx(savedId, runId);
      } else if (window.confirm(t('Delete this saved report and all its runs?'))) {
        await reportsLiveService.deleteSaved(savedId);
        navigate('/reports');
      }
    } catch (e) {
      toast({ tone: 'error', title: errorText(e, t('Something went wrong')) });
    } finally {
      setBusy(null);
    }
  };
  const detail = run.data;

  return (
    <div className="space-y-6" data-testid="saved-live-report">
      <PageHeader
        title={r?.title ?? t('Saved report')}
        description={r ? `${r.code} · ${scheduleLabel(r.schedule)}` : undefined}
        actions={
          <div className="flex flex-wrap gap-2">
            <LinkButton to="/reports" icon="arrow_back">{t('Reports')}</LinkButton>
            {detail?.figures && <Button icon="download" onClick={() => act('csv')} loading={busy === 'csv'}>{t('Download CSV')}</Button>}
            {detail?.figures && <Button icon="table_view" onClick={() => act('xlsx')} loading={busy === 'xlsx'}>{t('Download Excel')}</Button>}
            {canWrite && r && <Button icon="refresh" onClick={() => act('generate')} loading={busy === 'generate'}>{t('Generate now')}</Button>}
            {canWrite && r && !editing && <Button icon="edit" onClick={() => setEditing(true)}>{t('Edit')}</Button>}
            {canWrite && r && <Button variant="danger" icon="delete" onClick={() => act('delete')} loading={busy === 'delete'}>{t('Delete')}</Button>}
          </div>
        }
      />
      {q.status === 'loading' && <Skeleton className="h-64" />}
      {q.status === 'error' && <ErrorState error={q.error ?? undefined} onRetry={q.refetch} />}
      {r && editing && (
        <Card className="p-4">
          <SavedReportForm initial={r} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); q.refetch(); }} />
        </Card>
      )}
      {r && (
        <>
          <Notice tone="info">
            {r.schedule === 'none'
              ? t('Not scheduled: generate it when you need it.')
              : `${t('Each completed period is generated once and sent as a notification to {who}. E-mail goes only to members who switched it on, when e-mail is set up.',
                { who: r.recipients.length ? r.recipients.join(', ') : t('Admins and Owners') })} ${t('E-mail attachments: {what}.', { what: attachmentLabel(r.attachments) })}`}
          </Notice>
          <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_20rem] gap-6">
            <div className="space-y-6 min-w-0">
              {run.status === 'loading' && <Skeleton className="h-48" />}
              {run.status === 'error' && <ErrorState error={run.error ?? undefined} onRetry={run.refetch} />}
              {!runId && <p className="text-body-sm text-text-tertiary">{t('No run yet. The first scheduled period is generated when it completes.')}</p>}
              {detail && (
                <>
                  <div className="flex flex-wrap items-center gap-3">
                    <StatusBadge status={detail.status} />
                    <span className="text-body-sm text-text-primary">{detail.periodFrom} – {detail.periodTo}</span>
                    {detail.finishedAt && detail.figures && (
                      <span className="text-body-sm text-text-tertiary" data-testid="run-generated">
                        {t('Computed {time} from synced data', { time: formatSyncTime(detail.finishedAt) })}
                      </span>
                    )}
                  </div>
                  {detail.status === 'failed' && <Notice tone="warning">{t('The figures could not be computed after {n} attempts. Generate it again.', { n: detail.attempts })}</Notice>}
                  {(detail.status === 'queued' || detail.status === 'generating') && <Notice tone="info">{t('Being generated. Figures appear when it is done.')}</Notice>}
                  {detail.email && <RunEmailStatus email={detail.email} />}
                  {detail.figures && <ReportFigures r={detail.figures} />}
                </>
              )}
            </div>
            <Card className="self-start">
              <CardHeader title={t('Runs')} subtitle={t('Newest first')} />
              <div className="divide-y divide-slate-800">
                {r.runs.map((x) => <RunRow key={x.id} run={x} active={x.id === runId} to={`${base}?run=${encodeURIComponent(x.id)}`} />)}
              </div>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
