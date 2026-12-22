import { useEffect, useState } from 'react';
import { Modal } from '@/components/ui/Overlay';
import { Button } from '@/components/ui/Button';
import { useT } from '@/i18n/I18nContext';
import { apiClient } from '@/lib/api/client';
import { isDemoMode } from '@/lib/config';

type Plan = { generation: number; canRevoke: boolean; shared: boolean; contract: string };
type Preview = { revocation: Plan; ads: { openOperations: {id: string; state: string; operation: string}[]; adsMayContinue: boolean; runningAds: number; runningDailyBudget: number } };
type Entry = { evidenceKind?: 'provider' | 'human' | null; errorClass?: string; id: string; label: string; state: string; contract: string; canRecord: boolean; canCheck: boolean; canRetry?: boolean };
const changed = 'nadia-grant-change';
export const refreshGrants = () => window.dispatchEvent(new Event(changed));

function Instructions({ contract }: { contract: string }) {
  const t = useT();
  return <p>{t('Remove NADIA manually')} · {contract === 'instagram_login' ? t('Instagram settings → Apps and websites')
    : contract === 'business_integration' ? t('Business settings → Connected apps')
    : contract === 'facebook_user_permissions' ? t('Facebook settings → Apps and websites') : t('Check the original login')}</p>;
}

export function DisconnectDialog({ kind, id, title, close, busy, confirm }: {
  kind: string; id: string; title: string; close: () => void; busy: boolean; confirm: (suffix: string) => void;
}) {
  const t = useT();
  const [preview, setPreview] = useState<Preview>();
  const [failed, setFailed] = useState(false);
  const [revoke, setRevoke] = useState(false);
  const [ack, setAck] = useState(false);
  useEffect(() => {
    if (isDemoMode) return;
    let active = true;
    apiClient.get<Preview>(`/revocations/preview/${kind}/${encodeURIComponent(id)}`)
      .then(value => { if (active) setPreview(value); }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [id, kind]);
  const ads = preview?.ads;
  const risk = !!(ads?.adsMayContinue || ads?.openOperations.length);
  const params = new URLSearchParams();
  if (risk && ack) params.set('acknowledge_ads', 'true');
  if (revoke && preview?.revocation.canRevoke) {
    params.set('revoke', 'true');
    params.set('generation', String(preview.revocation.generation));
  }
  return <Modal open title={title} size="sm" icon="link_off" onClose={close} footer={<>
    <Button onClick={close}>{t('Cancel')}</Button>
    {(isDemoMode || preview) && <Button variant="danger" disabled={risk && !ack} loading={busy}
      onClick={() => confirm(params.size ? '?' + params.toString() : '')}>{kind === 'instagram' ? t('Disconnect account') : t('Yes, disconnect')}</Button>}
  </>}>
    <div className="space-y-3 text-body-sm">
      {kind === 'instagram' && <p>{t('NADIA will delete the encrypted access token and all posts, numbers and comments it fetched for this account.')}</p>}
      {!revoke && <p>{t('Disconnect in NADIA only')}</p>}
      {!isDemoMode && !preview && <p role="status">{failed ? t('Access check failed') : t('Loading…')}</p>}
      {preview && <>
        {preview.revocation.shared ? <p>{t('Another connection uses this login')}</p>
          : preview.revocation.canRevoke ? <label><input type="checkbox" checked={revoke} onChange={e => setRevoke(e.target.checked)} /> {t('Also remove all permissions at Meta')}</label>
          : <Instructions contract={preview.revocation.contract} />}
        <p>{t('Ads may continue running at Meta')}</p>
        {risk && ads && <div className="space-y-2 rounded-lg border p-3">
          <p>{t('Ads')} · {ads.runningAds} · {t('Daily budget')} {ads.runningDailyBudget}</p>
          {ads.openOperations.map(op => <p key={op.id}>{t('Unresolved change')} · {op.id}</p>)}
          <label><input type="checkbox" checked={ack} onChange={e => setAck(e.target.checked)} /> {t('I understand the risk')}</label>
        </div>}
      </>}
    </div>
  </Modal>;
}

export function GrantStatus({ entry }: {entry: Entry}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const states: Record<string, string> = {
    confirmed: t('Meta confirmed removal'), failed: t('Meta refused removal'), unknown: t('Removal unconfirmed. Reconnect blocked.'),
    pending: t('Pending'), in_progress: t('Pending'), manually_resolved: t('Manually recorded'),
    skipped_shared: t('Another connection uses this login'),
  };
  const [confirmRetry, setConfirmRetry] = useState(false);
  // X-6: 'retry' asks Meta again to remove access (POST /revocations/{id}/retry, confirm required; failed or not-sent removals only).
  async function act(action: 'resolve' | 'check' | 'retry') {
    setBusy(true);
    setError(false);
    try {
      await apiClient.post('/revocations/' + entry.id + '/' + action, action === 'resolve' ? {confirm: true, statement: 'provider_settings'} : action === 'retry' ? {confirm: true} : {});
      refreshGrants();
      setConfirm(false);
      setConfirmRetry(false);
    } catch { setError(true); } finally { setBusy(false); }
  }
  return <div className="space-y-2 rounded-lg border p-3 text-body-sm">
    <strong>{entry.label} · {t('Disconnected in NADIA')}</strong>
    <p>{states[entry.state] ?? t('No removal request sent')}</p>
    {['pending', 'in_progress'].includes(entry.state) && <p>{t('Removal unconfirmed. Reconnect blocked.')}</p>}
    {entry.state === 'unknown' && entry.evidenceKind === 'human' && <p>{t('Manually recorded')}</p>}
    {entry.state === 'failed' && entry.errorClass && <code>{entry.errorClass}</code>}
    {entry.canRecord && <Instructions contract={entry.contract} />}
    {entry.canCheck && <Button disabled={busy} loading={busy} onClick={() => void act('check')}>{t('Check again')}</Button>}
    {entry.canRecord && <Button disabled={busy} loading={busy} onClick={() => confirm ? void act('resolve') : setConfirm(true)}>
      {confirm ? t('I removed NADIA at Meta') : t('Record removal')}</Button>}
    {confirm && <Button onClick={() => setConfirm(false)}>{t('Cancel')}</Button>}
    {entry.canRetry && <Button disabled={busy} loading={busy} data-testid="revocation-retry" onClick={() => confirmRetry ? void act('retry') : setConfirmRetry(true)}>
      {confirmRetry ? t('Yes, ask Meta again') : t('Send removal again')}</Button>}
    {confirmRetry && <Button onClick={() => setConfirmRetry(false)}>{t('Cancel')}</Button>}
    {error && <p role="alert">{t('Access check failed')}</p>}
  </div>;
}

export function GrantHistory() {
  const t = useT();
  const [entries, setEntries] = useState<Entry[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (isDemoMode) return;
    let seq = 0;
    const load = () => {
      const request = ++seq;
      apiClient.get<Entry[]>('/revocations').then(data => {
        if (request === seq) { setEntries(data); setFailed(false); }
      }).catch(() => { if (request === seq) setFailed(true); });
    };
    load();
    window.addEventListener(changed, load);
    return () => { seq++; window.removeEventListener(changed, load); };
  }, []);
  useEffect(() => {
    if (!entries.some(e => ['pending', 'in_progress'].includes(e.state))) return;
    const timer = window.setInterval(refreshGrants, 15000);
    return () => window.clearInterval(timer);
  }, [entries]);
  if (failed) return <p role="status">{t('Access check failed')} <Button onClick={() => refreshGrants()}>{t('Refresh')}</Button></p>;
  if (!entries.length) return null;
  return <details open className="space-y-2"><summary>{t('Disconnected in NADIA')} ({entries.length})</summary>
    <Button onClick={() => refreshGrants()}>{t('Refresh')}</Button>
    <div className="max-h-96 space-y-2 overflow-auto">
      {entries.map(entry => <GrantStatus entry={entry} key={entry.id} />)}
    </div>
  </details>;
}
