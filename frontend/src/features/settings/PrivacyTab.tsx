import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { Modal } from '@/components/ui/Overlay';
import { useT } from '@/i18n/I18nContext';
import { apiClient } from '@/lib/api/client';
import { isDemoMode } from '@/lib/config';
import { labelCls, SectionTitle, SettingsCard } from './settingsUi';

/**
 * Settings → Privacy (P0-5, P0-6). Reads only from the API: the demo build shows no privacy data at all (nothing is
 * fabricated). The server enforces every permission; the buttons here only mirror what the server allows.
 */
type Policy = { action: string; retainDays: number | null; approvalReference: string | null; approvedBy: string | null; approvedAt: string | null; version: number };
type DataClass = { name: string; kind: 'mandatory' | 'configurable' | 'protected'; label: string; actions: string[]; purgeable: boolean; note: string; activeHolds: number; policy: Policy | null; effectiveAction: string };
type Hold = { id: string; dataClass: string | null; reason: string; note: string | null; placedBy: string | null; placedAt: string; releasedAt: string | null };
type Counts = { dataClass: string; label: string; deleted: number; anonymised: number; retained: number; reasons: string[] };
type Receipt = { provider: string; state: string; requestedAt: string; completedAt: string | null; classes: Counts[] };
type Overview = { purgeEnabled: boolean; holdReleaseEnabled: boolean; maxRowsPerRun: number; demoWorkspace: boolean; canManage: boolean; classes: DataClass[]; holds: Hold[]; deletionRequests: Receipt[] };
type PlanTable = { table: string; eligible: number; oldest: string | null; newest: string | null };
type Plan = { data_class: string; label: string; action: string; retain_days: number | null; status: string; cutoff: string | null; eligible: number; held: number; cap: number; over_cap: boolean; digest: string | null; tables: PlanTable[] };
type Preview = { generatedAt: string; purgeEnabled: boolean; classes: Plan[]; protected: Record<string, number> };

const REASONS = ['litigation', 'regulatory', 'investigation', 'customer_dispute', 'other'] as const;
const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const day = (iso: string | null) => (iso ? iso.slice(0, 10) : '—');

/** Every label shown here is a literal t() call, so the extractor finds it and all nine dictionaries carry it. */
function useLabels() {
  const t = useT();
  const classLabel: Record<string, string> = {
    provider_credentials: t('Meta access tokens'), provider_identity_links: t('Provider user identifiers'),
    provider_profile: t('Profile data received through the grant'), provider_webhook_payloads: t('Webhook payloads tied to the identity'),
    platform_content: t('Content ingested from Meta'), audience_content: t('Comments and commenter names'),
    lead_pii: t('Lead and signup contact details'), messages: t('Customer messages'), advertising_journal: t('Advertising operations and drafts'),
    credential_evidence: t('Revocation journal and credential health'), audit_security: t('Audit trail and sessions'),
    account_people: t('Staff accounts and notifications'), operational: t('Operational records and fixed windows'),
    business_records: t('Business analytics and catalogue'), agents_and_ai: t('Agent runs and AI jobs'),
    publishing: t('Posts NADIA published'), deletion_receipts: t('Deletion receipts'), privacy_controls: t('Policies and legal holds'),
  };
  const action: Record<string, string> = { retain: t('Keep'), delete: t('Delete'), anonymise: t('Anonymise') };
  const status: Record<string, string> = {
    retain: t('Kept (no policy)'), no_period: t('No period set'), held: t('Blocked by a legal hold'), ready: t('Ready'),
    nothing_due: t('Nothing due'), demo_excluded: t('Demo workspace: never purged'),
  };
  const receipt: Record<string, string> = {
    pending: t('Pending: no matching connection'), completed: t('Completed'), partially_retained: t('Partly kept'), failed: t('Needs investigation'),
  };
  const reason: Record<string, string> = {
    policy: t('workspace policy'), legal_hold: t('legal hold'), not_linked_to_identity: t('not linked to the person'),
    protected: t('protected'), dependency: t('kept with linked records'),
  };
  const hold: Record<string, string> = {
    litigation: t('Litigation'), regulatory: t('Regulatory'), investigation: t('Investigation'), customer_dispute: t('Customer dispute'), other: t('Other'),
  };
  const of = (map: Record<string, string>) => (key: string) => map[key] ?? key;
  return { classLabel: (name: string) => classLabel[name] ?? name, action: of(action), status: of(status), receipt: of(receipt), reason: of(reason), hold: of(hold) };
}

export function PrivacyTab() {
  const t = useT();
  if (isDemoMode) {
    return (
      <SettingsCard>
        <SectionTitle title={t('Privacy and retention')} />
        <p className="text-body-sm text-text-secondary">{t('Privacy controls need the live API. The demo shows no privacy data.')}</p>
      </SettingsCard>
    );
  }
  return <LivePrivacy />;
}

function LivePrivacy() {
  const t = useT();
  const L = useLabels();
  const [data, setData] = useState<Overview>();
  const [failed, setFailed] = useState<string>();
  const [preview, setPreview] = useState<Preview>();
  const [previewing, setPreviewing] = useState(false);
  const [editing, setEditing] = useState<DataClass>();
  const [running, setRunning] = useState<Plan>();
  const [notice, setNotice] = useState<string>();

  const load = useCallback(() => {
    apiClient.get<Overview>('/privacy').then((value) => { setData(value); setFailed(undefined); }).catch((e) => setFailed(errorText(e)));
  }, []);
  useEffect(load, [load]);

  if (failed) return <SettingsCard><p role="alert" className="text-body-sm text-status-error">{t('Privacy settings could not be loaded.')} {failed}</p></SettingsCard>;
  if (!data) return <SettingsCard><p role="status" className="text-body-sm">{t('Loading…')}</p></SettingsCard>;

  const configurable = data.classes.filter((c) => c.kind === 'configurable');
  const fixed = data.classes.filter((c) => c.kind !== 'configurable');
  const runPreview = () => {
    setPreviewing(true);
    apiClient.get<Preview>('/privacy/retention/preview').then(setPreview).catch((e) => setNotice(errorText(e))).finally(() => setPreviewing(false));
  };

  return (
    <div className="space-y-6">
      <div role="status" className="flex items-start gap-2 rounded-lg border border-border-subtle p-3 text-body-sm">
        <Icon name={data.purgeEnabled ? 'warning' : 'shield'} className="text-[1.1rem]" />
        <span>{data.purgeEnabled ? t('Retention purges are switched on for this server. A purge still needs an approved policy with a period.')
          : t('Retention purges are switched off. Only previews run; nothing is deleted on a schedule.')}</span>
      </div>
      {data.demoWorkspace && <p className="text-body-sm text-text-secondary">{t('This is a demo workspace. It is never purged.')}</p>}
      {notice && <p role="alert" className="text-body-sm text-status-error">{notice}</p>}

      <SettingsCard>
        <SectionTitle title={t('Retention policies')} subtitle={t('No retention period is set until Eko approves one. Without a policy, data is kept.')} />
        <table className="w-full text-body-sm">
          <thead><tr className="text-left text-text-tertiary"><th>{t('Data')}</th><th>{t('Policy')}</th><th>{t('Period')}</th><th>{t('Approved')}</th><th>{t('Legal holds')}</th><th /></tr></thead>
          <tbody>
            {configurable.map((c) => (
              <tr key={c.name} data-class={c.name}>
                <td>{L.classLabel(c.name)}</td>
                <td>{c.policy ? L.action(c.policy.action) : t('Not configured (kept)')}</td>
                <td>{c.policy?.retainDays ? t('{days} days', { days: c.policy.retainDays }) : t('No period')}</td>
                <td>{c.policy?.approvedBy ? `${c.policy.approvedBy} · ${day(c.policy.approvedAt)}` : '—'}</td>
                <td>{c.activeHolds}</td>
                <td>{data.canManage && <Button size="sm" onClick={() => setEditing(c)}>{t('Change')}</Button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </SettingsCard>

      <SettingsCard>
        <SectionTitle title={t('Dry run')} subtitle={t('A preview counts what a purge would remove now. It changes nothing and is not a guarantee.')}
          actions={<Button size="sm" icon="visibility" onClick={runPreview} loading={previewing}>{t('Preview')}</Button>} />
        {preview && (
          <div className="space-y-2 text-body-sm" aria-label={t('Preview results')}>
            <p>{t('Protected records kept')}: {t('unresolved ad changes')} {preview.protected.unresolved_advertising_operations ?? 0} · {t('open or unknown permission removals')} {preview.protected.open_or_unknown_revocations ?? 0}</p>
            {preview.classes.map((p) => (
              <div key={p.data_class} data-preview={p.data_class} className="rounded-lg border border-border-subtle p-2">
                <p><strong>{L.classLabel(p.data_class)}</strong> · {L.status(p.status)}{p.cutoff ? ` · ${t('older than')} ${day(p.cutoff)}` : ''}</p>
                <p>{t('Would remove')}: {p.eligible} · {t('Kept by a legal hold')}: {p.held}{p.over_cap ? ` · ${t('Over the per-run limit of {cap}: it will not run.', { cap: p.cap })}` : ''}</p>
                {data.canManage && data.purgeEnabled && p.status === 'ready' && !p.over_cap && (
                  <Button size="sm" variant="danger" onClick={() => setRunning(p)}>{t('Run this purge')}</Button>
                )}
              </div>
            ))}
          </div>
        )}
      </SettingsCard>

      <Holds data={data} reload={load} />

      <SettingsCard>
        <SectionTitle title={t('Deletion requests from Meta')} subtitle={t('Only what happened in this workspace. Backups and data held by Meta are not covered.')} />
        {data.deletionRequests.length === 0 ? <p className="text-body-sm text-text-secondary">{t('No deletion requests have reached this workspace.')}</p> : (
          <ul className="space-y-2 text-body-sm">
            {data.deletionRequests.map((r) => (
              <li key={`${r.provider}-${r.requestedAt}`} data-receipt-state={r.state}>
                {r.provider} · {L.receipt(r.state)} · {day(r.requestedAt)}
                <span className="block text-text-secondary">
                  {r.classes.filter((c) => c.deleted || c.retained).map((c) => `${L.classLabel(c.dataClass)}: ${t('deleted')} ${c.deleted}, ${t('kept')} ${c.retained}${c.reasons.length ? ` (${c.reasons.map(L.reason).join(', ')})` : ''}`).join(' · ')}
                </span>
              </li>
            ))}
          </ul>
        )}
      </SettingsCard>

      <SettingsCard>
        <SectionTitle title={t('Always handled the same way')} />
        <ul className="space-y-1 text-body-sm">
          {fixed.map((c) => <li key={c.name}><strong>{L.classLabel(c.name)}</strong> · {c.kind === 'mandatory' ? t('Deleted for the person on every valid Meta request') : t('Never deleted by a privacy policy')}</li>)}
        </ul>
      </SettingsCard>

      {editing && <PolicyDialog cls={editing} close={() => setEditing(undefined)} saved={() => { setEditing(undefined); setPreview(undefined); load(); }} />}
      {running && <RunDialog plan={running} close={() => setRunning(undefined)} done={(text) => { setRunning(undefined); setNotice(text); setPreview(undefined); load(); }} />}
    </div>
  );
}

function PolicyDialog({ cls, close, saved }: { cls: DataClass; close: () => void; saved: () => void }) {
  const t = useT();
  const L = useLabels();
  const [action, setAction] = useState(cls.policy?.action ?? 'retain');
  const [days, setDays] = useState(cls.policy?.retainDays ? String(cls.policy.retainDays) : '');
  const [reference, setReference] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const save = () => {
    const retainDays = action !== 'retain' && cls.purgeable && days.trim() ? Number(days) : null;
    if (retainDays !== null && (!Number.isInteger(retainDays) || retainDays < 1)) { setError(t('Enter a whole number of days, at least 1.')); return; }
    setBusy(true);
    apiClient.put(`/privacy/policies/${cls.name}`, { action, retainDays, approvalReference: reference || null, confirm: confirm || null, expectedVersion: cls.policy?.version ?? null })
      .then(saved).catch((e) => setError(errorText(e))).finally(() => setBusy(false));
  };
  return (
    <Modal open title={t('Change policy: {label}', { label: L.classLabel(cls.name) })} size="sm" icon="shield" onClose={close}
      footer={<><Button onClick={close}>{t('Cancel')}</Button><Button variant="primary" loading={busy} onClick={save}>{t('Save policy')}</Button></>}>
      <div className="space-y-3 text-body-sm">
        <label className={labelCls} htmlFor="privacy-action">{t('Policy')}</label>
        <Select id="privacy-action" value={action} onChange={(e) => setAction(e.target.value)}>
          {cls.actions.map((a) => <option key={a} value={a}>{L.action(a)}</option>)}
        </Select>
        {cls.purgeable && action !== 'retain' && (<>
          <label className={labelCls} htmlFor="privacy-days">{t('Remove after (days, empty = never by age)')}</label>
          <TextInput id="privacy-days" inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} />
        </>)}
        <label className={labelCls} htmlFor="privacy-reference">{t('Approval reference (required for a stricter policy)')}</label>
        <TextInput id="privacy-reference" value={reference} onChange={(e) => setReference(e.target.value)} maxLength={200} />
        <label className={labelCls} htmlFor="privacy-confirm">{t('Type {name} to confirm a stricter policy', { name: cls.name })}</label>
        <TextInput id="privacy-confirm" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
        {error && <p role="alert" className="text-status-error">{error}</p>}
      </div>
    </Modal>
  );
}

function RunDialog({ plan, close, done }: { plan: Plan; close: () => void; done: (text: string) => void }) {
  const t = useT();
  const L = useLabels();
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const run = () => {
    setBusy(true);
    apiClient.post<{ status: string; counts: Record<string, number> }>('/privacy/retention/run', { dataClass: plan.data_class, digest: plan.digest, cutoff: plan.cutoff, confirm })
      .then((r) => done(t('Purge result: {status}, {count} rows.', { status: r.status, count: Object.values(r.counts).reduce((a, b) => a + b, 0) })))
      .catch((e) => setError(errorText(e))).finally(() => setBusy(false));
  };
  return (
    <Modal open title={t('Run purge: {label}', { label: L.classLabel(plan.data_class) })} size="sm" icon="delete_sweep" onClose={close}
      footer={<><Button onClick={close}>{t('Cancel')}</Button><Button variant="danger" loading={busy} disabled={confirm !== plan.data_class} onClick={run}>{t('Delete permanently')}</Button></>}>
      <div className="space-y-3 text-body-sm">
        <p>{t('This permanently removes {count} rows. It cannot be undone, and copies in backups are not removed.', { count: plan.eligible })}</p>
        <label className={labelCls} htmlFor="privacy-run-confirm">{t('Type {name} to confirm', { name: plan.data_class })}</label>
        <TextInput id="privacy-run-confirm" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
        {error && <p role="alert" className="text-status-error">{error}</p>}
      </div>
    </Modal>
  );
}

function Holds({ data, reload }: { data: Overview; reload: () => void }) {
  const t = useT();
  const L = useLabels();
  const [scope, setScope] = useState('');
  const [reason, setReason] = useState<string>('litigation');
  const [note, setNote] = useState('');
  const [error, setError] = useState<string>();
  const place = () => {
    apiClient.post('/privacy/holds', { dataClass: scope || null, reason, note: note || null })
      .then(() => { setNote(''); setError(undefined); reload(); }).catch((e) => setError(errorText(e)));
  };
  const label = (name: string | null) => (name ? L.classLabel(name) : t('All configurable data'));
  return (
    <SettingsCard>
      <SectionTitle title={t('Legal holds')} subtitle={t('A hold stops purges and the optional part of deletion requests. Credentials are still removed.')} />
      <ul className="space-y-1 text-body-sm" aria-label={t('Legal holds')}>
        {data.holds.length === 0 && <li className="text-text-secondary">{t('No legal holds.')}</li>}
        {data.holds.map((h) => (
          <li key={h.id} data-hold={h.releasedAt ? 'released' : 'active'}>
            {label(h.dataClass)} · {L.hold(h.reason)} · {h.placedBy ?? '—'} · {day(h.placedAt)} · {h.releasedAt ? t('Released') : t('Active')}
          </li>
        ))}
      </ul>
      {!data.holdReleaseEnabled && data.holds.some((h) => !h.releasedAt) && (
        <p className="mt-2 text-body-sm text-text-secondary">{t('Releasing holds is switched off until Eko decides who may release them.')}</p>
      )}
      {data.canManage && (
        <div className="mt-3 grid gap-2 sm:grid-cols-4">
          <Select aria-label={t('Hold scope')} value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="">{t('All configurable data')}</option>
            {data.classes.filter((c) => c.kind === 'configurable').map((c) => <option key={c.name} value={c.name}>{L.classLabel(c.name)}</option>)}
          </Select>
          <Select aria-label={t('Hold reason')} value={reason} onChange={(e) => setReason(e.target.value)}>
            {REASONS.map((r) => <option key={r} value={r}>{L.hold(r)}</option>)}
          </Select>
          <TextInput aria-label={t('Internal note')} placeholder={t('Internal note')} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
          <Button size="sm" icon="gavel" onClick={place}>{t('Place hold')}</Button>
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-body-sm text-status-error">{error}</p>}
    </SettingsCard>
  );
}
