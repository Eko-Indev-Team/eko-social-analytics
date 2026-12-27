import { useRef, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Checkbox, Field, Select, TextInput } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { Modal } from '@/components/ui/Overlay';
import { ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatDate } from '@/lib/format';
import { ApiError } from '@/lib/api/client';
import { adStudioService, eligibilityFromError, newIdempotencyKey } from '@/services/adStudio';
import type { AdsOperation, Draft, Eligibility, LiveEdit, StudioOptions } from '@/types/adStudio';
import { categoryConflicts } from './specialCategory';
import { inr } from './studioUi';

const OPEN = ['pending', 'in_progress', 'unknown', 'reconciliation_required'];
const UNRESOLVED = ['unknown', 'reconciliation_required'];

const OPERATION_LABEL: Record<string, string> = {
  publish: msg('Publish'),
  activate: msg('Start'),
  resume: msg('Resume'),
  pause: msg('Pause'),
  budget: msg('Budget change'),
  rename: msg('Rename'),
  edit: msg('Edit'),
  copy: msg('Copy'),
};
const STATE_LABEL: Record<string, { label: string; tone: 'active' | 'amber' | 'error' | 'neutral' | 'completed' }> = {
  pending: { label: msg('Sending to Meta'), tone: 'neutral' },
  in_progress: { label: msg('Sending to Meta'), tone: 'neutral' },
  confirmed: { label: msg('Confirmed by Meta'), tone: 'active' },
  rejected: { label: msg('Not applied'), tone: 'error' },
  unknown: { label: msg('Not confirmed by Meta'), tone: 'amber' },
  reconciliation_required: { label: msg('Needs a person to check'), tone: 'amber' },
  manually_resolved: { label: msg('Resolved by a person'), tone: 'completed' },
};
const OUTCOME_LABEL: Record<string, string> = {
  applied: msg('The change was applied'),
  not_applied: msg('The change was not applied'),
  created_paused: msg('The ad exists and is paused'),
  nothing_created: msg('The publish did not complete'),
};

/** A checkbox with its statement visible next to it (an explicit confirmation must be readable, not only announced). */
function Confirmation({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <label className="flex items-start gap-2 cursor-pointer text-body-sm text-text-primary">
      <Checkbox checked={checked} onChange={onChange} label={label} className="mt-0.5" />
      <span aria-hidden>{label}</span>
    </label>
  );
}

/** One key per user intent: a double click or a retried request never sends a change twice. */
function useIntentKey() {
  const key = useRef<string | null>(null);
  return {
    get: () => (key.current ??= newIdempotencyKey()),
    /** Forget the key once the outcome is definite (a network error keeps it, so a retry replays the same intent). */
    settle: (err?: unknown) => {
      if (!(err instanceof ApiError) || err.status !== 0) key.current = null;
    },
  };
}

/** Status of the latest Meta operation, and what to do when Meta did not confirm it. */
export function OperationPanel({ draft }: { draft: Draft }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const op = draft.operation;
  const [resolving, setResolving] = useState(false);
  const reconcile = useMutation(adStudioService.reconcile, {
    invalidate: ['ads:studio:'],
    onSuccess: (r) =>
      toast(
        r.decided
          ? { tone: 'success', title: t('Meta answered'), description: t(STATE_LABEL[r.operation.state]?.label ?? r.operation.state) }
          : { tone: 'info', title: t('Still not confirmed'), description: t('Meta did not give enough evidence yet. NADIA will not resend the change.') },
      ),
    onError: (e) => toast({ tone: 'error', title: t('Could not check with Meta'), description: e.message }),
  });
  if (!op) return null;
  const state = STATE_LABEL[op.state] ?? { label: op.state, tone: 'neutral' as const };
  const unresolved = UNRESOLVED.includes(op.state);
  return (
    <Card className="p-5 space-y-3" aria-live="polite">
      <CardHeader
        title={t('Last change sent to Meta')}
        actions={
          <Badge tone={state.tone} dot>
            {t(state.label)}
          </Badge>
        }
      />
      <p className="text-body-sm text-text-secondary">
        {t(OPERATION_LABEL[op.operation] ?? op.operation)}
        {op.attemptStartedAt && ` · ${formatDate(op.attemptStartedAt)}`}
        {op.initiatedByName && ` · ${op.initiatedByName}`}
        {op.initiatedBy.startsWith('agent:') && ` · ${t('Agent')}`}
      </p>
      {unresolved && (
        <Notice tone="warning" title={t('Meta did not confirm this change')}>
          {t('It may or may not have been applied. NADIA will not resend it, and nothing else can be changed for this ad until the outcome is known.')}
        </Notice>
      )}
      {op.state === 'manually_resolved' && op.resolution && (
        <Notice tone="info" icon="person" title={t('Resolved by a person, not confirmed by Meta')}>
          {t('{name} recorded: {outcome}.', { name: op.resolution.by, outcome: t(OUTCOME_LABEL[op.resolution.outcome] ?? op.resolution.outcome) })}{' '}
          <span className="text-text-tertiary">“{op.resolution.statement}”</span>
        </Notice>
      )}
      {op.state === 'rejected' && op.errorMessage && <p className="text-body-sm text-error">{op.errorMessage}</p>}
      {unresolved && can('ads:manage') && (
        <div className="flex flex-wrap gap-2">
          <Button size="xs" icon="travel_explore" loading={reconcile.isPending} disabled={reconcile.isPending} onClick={() => void reconcile.mutate(op.id)}>
            {t('Check with Meta')}
          </Button>
          {draft.canResolve && (
            <Button size="xs" variant="ghost" icon="fact_check" onClick={() => setResolving(true)}>
              {t('Record what Ads Manager shows')}
            </Button>
          )}
        </div>
      )}
      {op.lastReconciledAt && <p className="text-[0.6875rem] text-text-tertiary">{t('Last checked with Meta: {date}', { date: formatDate(op.lastReconciledAt) })}</p>}
      {resolving && <ResolveModal op={op} onClose={() => setResolving(false)} />}
    </Card>
  );
}

function ResolveModal({ op, onClose }: { op: AdsOperation; onClose: () => void }) {
  const t = useT();
  const toast = useToast();
  const [outcome, setOutcome] = useState(op.allowedOutcomes[0] ?? '');
  const [statement, setStatement] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [ids, setIds] = useState<Record<string, string>>({});
  const [external, setExternal] = useState(false);
  const resolve = useMutation((o: string, s: string, p: Record<string, string>) => adStudioService.resolve(op.id, o, s, p, external), {
    invalidate: ['ads:studio:'],
    onSuccess: () => {
      onClose();
      toast({ tone: 'success', title: t('Outcome recorded'), description: t('Shown as resolved by a person, not as confirmed by Meta.') });
    },
    onError: (e) => toast({ tone: 'error', title: t('Could not record the outcome'), description: e.message }),
  });
  const needsIds = op.operation === 'publish' && outcome === 'created_paused';
  const ready = outcome && statement.trim().length >= 10 && confirmed && (!needsIds || ['campaign_id', 'ad_set_id', 'ad_id'].every((k) => /^\d+$/.test(ids[k] ?? op.providerIds[k] ?? '')));
  return (
    <Modal
      open
      onClose={onClose}
      icon="fact_check"
      title={t('Record what Meta Ads Manager shows')}
      footer={
        <>
          <Button onClick={onClose}>{t('Cancel')}</Button>
          <Button variant="primary" loading={resolve.isPending} disabled={!ready || resolve.isPending} onClick={() => void resolve.mutate(outcome, statement, ids)}>
            {t('Record outcome')}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-body-sm">
        <p className="text-text-secondary">{t('Check the ad in Meta Ads Manager first. NADIA sends nothing to Meta here; it records what you saw, with your name.')}</p>
        <Field label={t('What did you find?')} htmlFor={`outcome-${op.id}`}>
          <Select id={`outcome-${op.id}`} value={outcome} onChange={(e) => setOutcome(e.target.value)} className="w-full">
            {op.allowedOutcomes.map((o) => (
              <option key={o} value={o}>
                {t(OUTCOME_LABEL[o] ?? o)}
              </option>
            ))}
          </Select>
        </Field>
        {needsIds &&
          ['campaign_id', 'ad_set_id', 'ad_id'].map((k) => (
            <Field key={k} label={t('Meta id: {kind}', { kind: k.replace('_id', '').replace('_', ' ') })} htmlFor={`id-${op.id}-${k}`}>
              <TextInput id={`id-${op.id}-${k}`} inputMode="numeric" value={ids[k] ?? op.providerIds[k] ?? ''} onChange={(e) => setIds({ ...ids, [k]: e.target.value.trim() })} />
            </Field>
          ))}
        {needsIds && (
          <>
            <p className="text-text-secondary">
              {t('NADIA reads these ids from Meta (read only) and checks the ad account, the campaign / ad set / ad order and the reference in their names before recording them.')}
            </p>
            <Confirmation
              checked={external}
              onChange={setExternal}
              label={t('These objects were created in Ads Manager, not by this operation (external)')}
            />
          </>
        )}
        <Field label={t('What you checked')} htmlFor={`statement-${op.id}`} hint={t('At least 10 characters.')}>
          <textarea
            id={`statement-${op.id}`}
            className="w-full rounded-lg border border-border-strong bg-surface-card p-2 text-body-sm"
            rows={3}
            value={statement}
            onChange={(e) => setStatement(e.target.value)}
          />
        </Field>
        <Confirmation checked={confirmed} onChange={setConfirmed} label={t('I checked this in Meta Ads Manager myself')} />
      </div>
    </Modal>
  );
}

/** Special ad category declaration (Meta requires one; Eko's classification is decision D-12, still pending). */
export function ComplianceCard({ draft, options }: { draft: Draft; options: StudioOptions }) {
  const t = useT();
  const toast = useToast();
  const decl = draft.specialAdCategory;
  const [open, setOpen] = useState(false);
  const [categories, setCategories] = useState<string[]>(decl?.categories ?? []);
  const [statement, setStatement] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const declare = useMutation((c: string[], s: string) => adStudioService.declareCategory(draft.id, c, s), {
    invalidate: ['ads:studio:'],
    onSuccess: () => {
      setOpen(false);
      toast({ tone: 'success', title: t('Special ad category recorded') });
    },
    onError: (e) => toast({ tone: 'error', title: t('Could not record the category'), description: e.message }),
  });
  if (!decl) return null;
  const all = options.specialAdCategories ?? ['NONE', 'FINANCIAL_PRODUCTS_SERVICES', 'EMPLOYMENT', 'HOUSING'];
  // The server's verdict on the declared category (authoritative); a preview of the chosen one before recording.
  const violations = decl.status === 'declared' ? (draft.payload.review.special_ad_category_violations ?? []) : [];
  const preview = categories.flatMap((c) =>
    categoryConflicts(options.specialAdCategoryRules, c, {
      ageMin: draft.targeting.ageMin,
      ageMax: draft.targeting.ageMax,
      gender: draft.targeting.gender,
      pincodeCount: draft.targeting.pincodes.length,
      radiiKm: draft.targeting.anchors.map((a) => a.radiusKm),
    }),
  );
  const toggle = (c: string, on: boolean) => setCategories(on ? (c === 'NONE' ? ['NONE'] : [...categories.filter((x) => x !== 'NONE' && x !== c), c]) : categories.filter((x) => x !== c));
  return (
    <Card className="p-5 space-y-3">
      <CardHeader title={t('Special ad category')} subtitle={t('Meta requires a declaration for every ad. Restricted categories limit targeting.')} />
      {decl.status === 'declared' ? (
        <p className="text-body-sm text-text-primary">
          <Badge tone="completed">{(decl.categories ?? []).join(', ')}</Badge>{' '}
          <span className="text-text-tertiary">{t('Declared by {name}', { name: decl.declared_by ?? '-' })}</span>
        </p>
      ) : (
        <Notice tone="warning" title={t('Not declared yet')}>
          {t('Eko has not yet decided the category for its kiosk recruitment ads (decision D-12). An Owner or Admin must declare it before this ad can be published.')}
        </Notice>
      )}
      {violations.length > 0 && (
        <Notice tone="warning" title={t('This ad’s targeting breaks the declared category’s restrictions')}>
          <ul className="list-disc pl-5">
            {violations.map((v) => (
              <li key={v.rule}>{v.message}</li>
            ))}
          </ul>
          <p className="mt-1">{t('Publishing stays blocked. The targeting is not changed for you: duplicate the draft and adjust it, or change the declaration.')}</p>
        </Notice>
      )}
      {draft.canDeclareCategory && (
        <Button size="xs" icon="policy" onClick={() => setOpen(true)}>
          {decl.status === 'declared' ? t('Change declaration') : t('Declare category')}
        </Button>
      )}
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        icon="policy"
        title={t('Declare the special ad category')}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>{t('Cancel')}</Button>
            <Button
              variant="primary"
              loading={declare.isPending}
              disabled={!categories.length || statement.trim().length < 10 || !confirmed || declare.isPending}
              onClick={() => void declare.mutate(categories, statement)}
            >
              {t('Record declaration')}
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-body-sm">
          <p className="text-text-secondary">{t('Follow Eko’s compliance guidance. NADIA does not decide the category for you.')}</p>
          {all.map((c) => (
            <Confirmation key={c} checked={categories.includes(c)} onChange={(on) => toggle(c, on)} label={c} />
          ))}
          <Field label={t('Basis for this declaration')} htmlFor={`basis-${draft.id}`} hint={t('At least 10 characters.')}>
            <textarea
              id={`basis-${draft.id}`}
              className="w-full rounded-lg border border-border-strong bg-surface-card p-2 text-body-sm"
              rows={3}
              value={statement}
              onChange={(e) => setStatement(e.target.value)}
            />
          </Field>
          {preview.length > 0 && (
            <Notice tone="warning" title={t('With this category, the current targeting would block publishing:')}>
              <ul className="list-disc pl-5">
                {preview.map((c) => (
                  <li key={c.rule}>{t(c.message, c.vars)}</li>
                ))}
              </ul>
            </Notice>
          )}
          <Confirmation checked={confirmed} onChange={setConfirmed} label={t('I confirm this follows Eko’s compliance decision')} />
        </div>
      </Modal>
    </Card>
  );
}

function EligibilityList({ eligibility }: { eligibility: Eligibility }) {
  const t = useT();
  return (
    <ul className="space-y-1">
      {eligibility.checks.map((c) => (
        <li key={c.key} className="flex gap-2 text-body-sm">
          <span aria-hidden className={c.status === 'ok' ? 'text-status-active' : c.status === 'not_applicable' ? 'text-text-tertiary' : 'text-error'}>
            {c.status === 'ok' ? '✓' : c.status === 'not_applicable' ? '–' : c.status === 'unknown' ? '?' : '✕'}
          </span>
          <span className={c.status === 'ok' || c.status === 'not_applicable' ? 'text-text-secondary' : 'text-text-primary'}>
            {c.status === 'unknown' && <strong>{t('Unknown')}: </strong>}
            {c.message}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Meta's real statuses (desired in NADIA, configured and effective on Meta), pause / start / resume. */
export function DeliveryControls({ draft }: { draft: Draft }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const [confirm, setConfirm] = useState<'start' | 'pause' | null>(null);
  const key = useIntentKey();
  const starting = draft.canActivate ? 'activate' : 'resume';
  const eligibility = useQuery(`ads:studio:eligibility:${draft.id}:${starting}`, () => adStudioService.eligibility(draft.id, starting), {
    enabled: confirm === 'start',
    isEmpty: () => false,
  });
  const after = (d: Draft) => {
    setConfirm(null);
    key.settle();
    const state = d.operation?.state;
    if (state === 'confirmed') toast({ tone: 'success', title: d.status === 'active' ? t('Meta confirmed: the ad is running') : t('Meta confirmed: the ad is paused') });
    else if (state && UNRESOLVED.includes(state)) toast({ tone: 'warning', title: t('Meta did not confirm the change'), description: d.error ?? undefined });
    else toast({ tone: 'error', title: t('Meta did not apply the change'), description: d.operation?.errorMessage ?? undefined });
  };
  const onError = (e: Error) => {
    key.settle(e);
    const blocked = eligibilityFromError(e);
    toast({ tone: 'error', title: blocked ? t('Spending is blocked') : t('Could not change the ad'), description: e.message });
  };
  const activate = useMutation((budget: number) => adStudioService.activate(draft.id, budget, key.get()), { invalidate: ['ads:studio:', 'campaigns'], onSuccess: after, onError });
  const resume = useMutation((budget: number) => adStudioService.delivery(draft.id, 'active', budget, key.get()), { invalidate: ['ads:studio:', 'campaigns'], onSuccess: after, onError });
  const pause = useMutation(() => adStudioService.delivery(draft.id, 'paused', undefined, key.get()), { invalidate: ['ads:studio:', 'campaigns'], onSuccess: after, onError });
  const busy = activate.isPending || resume.isPending || pause.isPending;
  if (draft.mode !== 'live') return null;
  const objects = draft.providerState?.objects ?? {};
  const open = draft.operation && OPEN.includes(draft.operation.state);
  const manage = can('ads:manage');
  let reason: string | null = null;
  if (draft.workspaceDemo) reason = t('Demonstration workspace: nothing is sent to Meta from here.');
  else if (!manage) reason = t('Only an Admin or Owner can start or pause ads.');
  else if (open) reason = t('Wait until Meta confirms the last change (or check it with Meta).');
  const eligible = eligibility.data?.eligible === true;
  return (
    <div className="space-y-3">
      <dl className="grid grid-cols-3 gap-2 text-[0.75rem]">
        <div>
          <dt className="text-text-tertiary">{t('In NADIA')}</dt>
          <dd className="text-text-primary">{draft.status === 'active' ? t('Running') : draft.status === 'built' ? t('Paused') : draft.status === 'unresolved' ? t('Unconfirmed') : t('Failed')}</dd>
        </div>
        <div>
          <dt className="text-text-tertiary">{t('On Meta (set)')}</dt>
          <dd className="font-mono-code text-text-primary">{objects.campaign?.status ?? t('Not confirmed')}</dd>
        </div>
        <div>
          <dt className="text-text-tertiary">{t('On Meta (delivering)')}</dt>
          <dd className="font-mono-code text-text-primary">{objects.campaign?.effective_status ?? t('Not confirmed')}</dd>
        </div>
      </dl>
      {draft.providerState?.read_at && <p className="text-[0.6875rem] text-text-tertiary">{t('Read from Meta: {date}', { date: formatDate(draft.providerState.read_at) })}</p>}
      <div className="flex flex-wrap gap-2">
        {draft.status === 'active' ? (
          <Button icon="pause" disabled={!draft.canPause || busy} onClick={() => setConfirm('pause')}>
            {t('Pause on Meta')}
          </Button>
        ) : (
          <Button variant="primary" icon="play_arrow" disabled={!(draft.canActivate || draft.canResume) || busy} onClick={() => setConfirm('start')}>
            {draft.canResume ? t('Resume on Meta') : t('Start the ad')}
          </Button>
        )}
      </div>
      {reason && <p className="text-body-sm text-text-secondary">{reason}</p>}
      <Modal
        open={confirm === 'pause'}
        onClose={() => setConfirm(null)}
        icon="pause"
        title={t('Pause this ad on Meta?')}
        footer={
          <>
            <Button onClick={() => setConfirm(null)}>{t('Cancel')}</Button>
            <Button variant="primary" loading={pause.isPending} disabled={busy} onClick={() => void pause.mutate()}>
              {t('Pause on Meta')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">{t('The campaign is set to PAUSED on Meta. NADIA shows it as paused only after Meta confirms.')}</p>
      </Modal>
      <Modal
        open={confirm === 'start'}
        onClose={() => setConfirm(null)}
        icon="play_arrow"
        title={t('Start spending money?')}
        footer={
          <>
            <Button onClick={() => setConfirm(null)}>{t('Cancel')}</Button>
            <Button
              variant="danger"
              loading={activate.isPending || resume.isPending}
              disabled={!eligible || busy}
              onClick={() => void (draft.canResume ? resume.mutate(draft.dailyBudget) : activate.mutate(draft.dailyBudget))}
            >
              {t('Yes, spend up to {amount}/day', { amount: inr(draft.dailyBudget) })}
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <p className="text-body-sm text-text-secondary">
            {draft.payload.review.max_total_spend != null ? (
              <span data-testid="start-total-spend">
                {t('This will start the ad on Meta. It can spend at most {total} in total (a lifetime budget, about {amount} per day), ending {end}.', {
                  total: inr(draft.payload.review.max_total_spend),
                  amount: inr(draft.dailyBudget),
                  end: draft.payload.review.end_time ? new Date(draft.payload.review.end_time).toLocaleString() : '-',
                })}
              </span>
            ) : draft.payload.review.end_time ? (
              t('This will start the ad on Meta and spend up to {amount} per day until {end} or until you pause it.', {
                amount: inr(draft.dailyBudget),
                end: new Date(draft.payload.review.end_time).toLocaleString(),
              })
            ) : (
              t('This will start the ad on Meta and spend up to {amount} per day until you pause it. There is no end date.', { amount: inr(draft.dailyBudget) })
            )}
          </p>
          <QueryState query={eligibility} loading={<Skeleton className="h-20" />} error={(err, retry) => <ErrorState error={err} onRetry={retry} />}>
            {(e) => (
              <>
                {!e.eligible && (
                  <Notice tone="warning" title={t('Spending is blocked')}>
                    {t('Every check must pass. Unknown information blocks spending.')}
                  </Notice>
                )}
                <EligibilityList eligibility={e} />
              </>
            )}
          </QueryState>
        </div>
      </Modal>
    </div>
  );
}

const EXTERNAL_OPTIONS = [
  { value: 'off', label: msg('Off: NADIA never changes them') },
  { value: 'pause_only', label: msg('Pause only: NADIA may pause them for safety') },
  { value: 'full', label: msg('Full: pause, resume, budget and name (spending checks still apply)') },
] as const;

/** Wave 0 B3: may NADIA change campaigns created in Ads Manager? Shown to everyone; only the Owner changes it. */
export function ExternalControlCard({ options }: { options: StudioOptions }) {
  const t = useT();
  const toast = useToast();
  const q = useQuery('ads:studio:external-control', () => adStudioService.externalControl());
  const [value, setValue] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const save = useMutation((v: 'off' | 'pause_only' | 'full') => adStudioService.setExternalControl(v), {
    invalidate: ['ads:studio:'],
    onSuccess: () => {
      setConfirmed(false);
      toast({ tone: 'success', title: t('Setting saved') });
    },
    onError: (e) => toast({ tone: 'error', title: t('Could not save the setting'), description: e.message }),
  });
  return (
    <Card className="p-5 space-y-3">
      <CardHeader
        title={t('Campaigns created in Ads Manager')}
        subtitle={t('Whether NADIA may change campaigns that were not created in NADIA. Checked again when each change is sent. NADIA never deletes ads.')}
      />
      <QueryState query={q} loading={<Skeleton className="h-10" />} error={(err, retry) => <ErrorState error={err} onRetry={retry} />}>
        {(c) => {
          const current = value ?? c.externalAdsControl;
          const label = EXTERNAL_OPTIONS.find((o) => o.value === c.externalAdsControl)?.label;
          return c.canChange && !options.workspaceDemo ? (
            <div className="space-y-2">
              <Field label={t('Setting')} htmlFor="external-ads-control">
                <Select id="external-ads-control" value={current} onChange={(e) => setValue(e.target.value)} className="w-full">
                  {EXTERNAL_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {t(o.label)}
                    </option>
                  ))}
                </Select>
              </Field>
              <Confirmation checked={confirmed} onChange={setConfirmed} label={t('I am the Owner and I approve this setting')} />
              <Button
                size="xs"
                loading={save.isPending}
                disabled={!confirmed || save.isPending || current === c.externalAdsControl}
                onClick={() => void save.mutate(current as 'off' | 'pause_only' | 'full')}
              >
                {t('Save setting')}
              </Button>
            </div>
          ) : (
            <p className="text-body-sm text-text-primary">{label ? t(label) : c.externalAdsControl}</p>
          );
        }}
      </QueryState>
    </Card>
  );
}

/** D-11: the workspace's own daily spending limit (unset ⇒ nothing can start spending). Owner/Admin only. */
export function SpendingLimitCard({ options }: { options: StudioOptions }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const policy = options.spendingPolicy;
  const [value, setValue] = useState(policy?.maxDailyBudget ? String(policy.maxDailyBudget) : '');
  const [confirmed, setConfirmed] = useState(false);
  const save = useMutation((v: number | null) => adStudioService.setSpendingPolicy(v), {
    invalidate: ['ads:studio:'],
    onSuccess: () => {
      setConfirmed(false);
      toast({ tone: 'success', title: t('Spending limit saved') });
    },
    onError: (e) => toast({ tone: 'error', title: t('Could not save the spending limit'), description: e.message }),
  });
  if (!policy) return null;
  const amount = Number(value);
  return (
    <Card className="p-5 space-y-3">
      <CardHeader
        title={t('Workspace spending limit')}
        subtitle={t('The configured daily budgets of NADIA’s running ads, added together, may not exceed this amount.')}
      />
      <p className="text-body-sm text-text-secondary">
        {t('Lowering it does not pause ads that are already running. Ads created in Ads Manager and Meta’s actual spend are not counted.')}
      </p>
      <p className="text-body-sm text-text-primary">
        {policy.configured ? t('{amount} per day', { amount: inr(policy.maxDailyBudget) }) : t('Not set: nothing can start spending.')}
      </p>
      {can('ads:manage') && !options.workspaceDemo && (
        <div className="space-y-2">
          <Field label={t('Daily limit (₹)')} htmlFor="spending-limit">
            <TextInput id="spending-limit" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} />
          </Field>
          <Confirmation checked={confirmed} onChange={setConfirmed} label={t('This limit was approved for this workspace')} />
          <Button size="xs" loading={save.isPending} disabled={!confirmed || save.isPending || !(amount > 0)} onClick={() => void save.mutate(amount)}>
            {t('Save limit')}
          </Button>
        </div>
      )}
    </Card>
  );
}

/**
 * P1-6: rename the campaign or change the ad set's daily budget on Meta (`PATCH …/business-campaign`). Each result is
 * what Meta confirmed (AC-P1-6a); a budget increase is confirmed in a dialog and repeated to the server, which refuses
 * an unconfirmed increase and requires `ads:manage` (AC-P1-6b).
 */
export function CampaignChangeControls({ draft }: { draft: Draft }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const currentName = typeof draft.payload.campaign?.name === 'string' ? (draft.payload.campaign.name as string) : '';
  const [name, setName] = useState(currentName);
  const [budget, setBudget] = useState(String(draft.dailyBudget));
  const [confirmIncrease, setConfirmIncrease] = useState(false);
  const renameKey = useIntentKey();
  const budgetKey = useIntentKey();
  const after = (key: ReturnType<typeof useIntentKey>, what: 'name' | 'budget') => (d: Draft) => {
    setConfirmIncrease(false);
    key.settle();
    const state = d.operation?.state;
    if (state === 'confirmed') toast({ tone: 'success', title: what === 'name' ? t('Meta confirmed the new campaign name') : t('Meta confirmed the new daily budget') });
    else if (state && UNRESOLVED.includes(state)) toast({ tone: 'warning', title: t('Meta did not confirm the change'), description: d.error ?? undefined });
    else toast({ tone: 'error', title: t('Meta did not apply the change'), description: d.operation?.errorMessage ?? undefined });
  };
  const failed = (key: ReturnType<typeof useIntentKey>) => (e: Error) => {
    key.settle(e);
    setConfirmIncrease(false);
    const blocked = eligibilityFromError(e);
    toast({ tone: 'error', title: blocked ? t('Spending is blocked') : t('Could not change the ad'), description: e.message });
  };
  const rename = useMutation((n: string) => adStudioService.updateCampaign(draft.id, { name: n }, renameKey.get()), {
    invalidate: ['ads:studio:', 'campaigns'], onSuccess: after(renameKey, 'name'), onError: failed(renameKey),
  });
  const rebudget = useMutation((b: number, confirmed: boolean) =>
    adStudioService.updateCampaign(draft.id, confirmed ? { dailyBudget: b, confirmDailyBudget: b } : { dailyBudget: b }, budgetKey.get()), {
    invalidate: ['ads:studio:', 'campaigns'], onSuccess: after(budgetKey, 'budget'), onError: failed(budgetKey),
  });
  if (draft.mode !== 'live' || !['built', 'active'].includes(draft.status)) return null;
  const busy = rename.isPending || rebudget.isPending;
  const open = draft.operation && OPEN.includes(draft.operation.state);
  const lifetime = draft.payload.review.budget_type === 'lifetime';
  let reason: string | null = null;
  if (draft.workspaceDemo) reason = t('Demonstration workspace: names and budgets are not changed on Meta from here.');
  else if (!can('ads:manage')) reason = t('Only an Admin or Owner can change ads on Meta.');
  else if (open) reason = t('Rename or change the budget after Meta confirms the last change.');
  const locked = reason !== null || busy;
  const amount = Number(budget);
  const validBudget = Number.isFinite(amount) && amount > 0 && Math.abs(amount - draft.dailyBudget) > 0.005;
  const increase = validBudget && amount > draft.dailyBudget;
  const newName = name.trim();
  return (
    <div className="space-y-3" data-testid="campaign-change-controls">
      <div className="flex flex-wrap items-end gap-2">
        <Field label={t('Campaign name')} htmlFor={`rename-${draft.id}`}>
          <TextInput id={`rename-${draft.id}`} value={name} maxLength={200} disabled={locked} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Button icon="edit" disabled={locked || !newName || newName === currentName} loading={rename.isPending} onClick={() => void rename.mutate(newName)}>
          {t('Rename on Meta')}
        </Button>
      </div>
      {lifetime ? (
        <p className="text-body-sm text-text-secondary">{t('This ad has a lifetime budget. Change it in Ads Manager; NADIA edits only daily budgets.')}</p>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <Field label={t('Daily budget (₹)')} htmlFor={`budget-${draft.id}`} hint={t('Now {amount}/day', { amount: inr(draft.dailyBudget) })}>
            <TextInput id={`budget-${draft.id}`} inputMode="decimal" value={budget} disabled={locked} onChange={(e) => setBudget(e.target.value.trim())} />
          </Field>
          <Button
            icon="payments"
            disabled={locked || !validBudget}
            loading={rebudget.isPending}
            onClick={() => (increase ? setConfirmIncrease(true) : void rebudget.mutate(amount, false))}
          >
            {t('Change budget on Meta')}
          </Button>
        </div>
      )}
      {reason && <p className="text-body-sm text-text-secondary">{reason}</p>}
      <Modal
        open={confirmIncrease}
        onClose={() => setConfirmIncrease(false)}
        icon="payments"
        title={t('Raise the daily budget?')}
        footer={
          <>
            <Button onClick={() => setConfirmIncrease(false)}>{t('Cancel')}</Button>
            <Button variant="danger" loading={rebudget.isPending} disabled={busy} onClick={() => void rebudget.mutate(amount, true)}>
              {t('Yes, raise to {amount}/day', { amount: inr(amount) })}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">
          {t('The ad set on Meta can then spend up to {amount} per day instead of {previous}. NADIA checks the spending limit and the ad account before sending, and shows the new budget only after Meta confirms.', {
            amount: inr(amount),
            previous: inr(draft.dailyBudget),
          })}
        </p>
      </Modal>
    </div>
  );
}

/** A `datetime-local` value (the browser's time zone) → ISO-8601 with an offset, as the server requires. */
function withOffset(local: string): string | null {
  const d = new Date(local);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

/**
 * P1-13: edit the published ad set (age and gender, bid amount, end time) or ad (name) on Meta. Only the edits the
 * server lists in `editOptions` are shown (AC-P1-13c); each result is what Meta confirmed, and a change Meta refuses
 * leaves NADIA unchanged (AC-P1-13b).
 */
export function LiveEditControls({ draft }: { draft: Draft }) {
  const t = useT();
  const toast = useToast();
  const opts = draft.editOptions;
  const tg = draft.targeting;
  const [ageMin, setAgeMin] = useState(String(tg.ageMin));
  const [ageMax, setAgeMax] = useState(String(tg.ageMax));
  const [gender, setGender] = useState(String(tg.gender || 'all'));
  const [bid, setBid] = useState('');
  const [end, setEnd] = useState('');
  const currentAdName = typeof draft.payload.ad?.name === 'string' ? (draft.payload.ad.name as string) : '';
  const [adName, setAdName] = useState(currentAdName);
  const key = useIntentKey();
  const save = useMutation((change: LiveEdit) => adStudioService.editLive(draft.id, change, key.get()), {
    invalidate: ['ads:studio:', 'campaigns'],
    onSuccess: (d: Draft) => {
      key.settle();
      const state = d.operation?.state;
      if (state === 'confirmed') toast({ tone: 'success', title: t('Meta confirmed the change') });
      else if (state && UNRESOLVED.includes(state)) toast({ tone: 'warning', title: t('Meta did not confirm the change'), description: d.error ?? undefined });
      else toast({ tone: 'error', title: t('Meta did not apply the change'), description: d.operation?.errorMessage ?? undefined });
    },
    onError: (e: Error) => {
      key.settle(e);
      toast({ tone: 'error', title: t('Could not change the ad'), description: e.message });
    },
  });
  if (draft.mode !== 'live' || !opts) return null;
  const has = (f: string) => (opts.adSet as string[]).includes(f);
  const busy = save.isPending;
  const min = Number(ageMin);
  const max = Number(ageMax);
  const validAges = Number.isInteger(min) && Number.isInteger(max) && min >= 18 && max <= 65 && min <= max;
  const bidValue = Number(bid);
  const endIso = end ? withOffset(end) : null;
  const none = opts.adSet.length === 0 && opts.ad.length === 0;
  return (
    <div className="space-y-3" data-testid="live-edit-controls">
      <p className="text-label-md text-text-primary">{t('Edit on Meta')}</p>
      {none && <p className="text-body-sm text-text-secondary" data-testid="live-edit-none">{t('No edits are available for this ad right now.')}</p>}
      {has('targeting') && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label={t('Minimum age')} htmlFor={`edit-age-min-${draft.id}`}>
            <TextInput id={`edit-age-min-${draft.id}`} inputMode="numeric" value={ageMin} disabled={busy} onChange={(e) => setAgeMin(e.target.value.trim())} />
          </Field>
          <Field label={t('Maximum age')} htmlFor={`edit-age-max-${draft.id}`}>
            <TextInput id={`edit-age-max-${draft.id}`} inputMode="numeric" value={ageMax} disabled={busy} onChange={(e) => setAgeMax(e.target.value.trim())} />
          </Field>
          <Field label={t('Gender')} htmlFor={`edit-gender-${draft.id}`}>
            <Select id={`edit-gender-${draft.id}`} value={gender} disabled={busy} onChange={(e) => setGender(e.target.value)}>
              <option value="all">{t('Everyone')}</option>
              <option value="female">{t('Women')}</option>
              <option value="male">{t('Men')}</option>
            </Select>
          </Field>
          <Button icon="group" disabled={busy || !validAges} onClick={() => void save.mutate({ object: 'ad_set', field: 'targeting', value: { ageMin: min, ageMax: max, gender } })}>
            {t('Change audience on Meta')}
          </Button>
        </div>
      )}
      {has('bid_amount') && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label={t('Bid amount (₹)')} htmlFor={`edit-bid-${draft.id}`}>
            <TextInput id={`edit-bid-${draft.id}`} inputMode="decimal" value={bid} disabled={busy} onChange={(e) => setBid(e.target.value.trim())} />
          </Field>
          <Button icon="payments" disabled={busy || !(bidValue > 0)} onClick={() => void save.mutate({ object: 'ad_set', field: 'bid_amount', value: bidValue })}>
            {t('Change bid on Meta')}
          </Button>
        </div>
      )}
      {has('end_time') && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label={t('End date and time')} htmlFor={`edit-end-${draft.id}`}>
            <TextInput id={`edit-end-${draft.id}`} type="datetime-local" value={end} disabled={busy} onChange={(e) => setEnd(e.target.value)} />
          </Field>
          <Button icon="event" disabled={busy || !endIso} onClick={() => endIso && void save.mutate({ object: 'ad_set', field: 'end_time', value: endIso })}>
            {t('Change end time on Meta')}
          </Button>
        </div>
      )}
      {opts.ad.includes('name') && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label={t('Ad name')} htmlFor={`edit-ad-name-${draft.id}`}>
            <TextInput id={`edit-ad-name-${draft.id}`} value={adName} maxLength={400} disabled={busy} onChange={(e) => setAdName(e.target.value)} />
          </Field>
          <Button icon="edit" disabled={busy || !adName.trim() || adName.trim() === currentAdName} onClick={() => void save.mutate({ object: 'ad', field: 'name', value: adName.trim() })}>
            {t('Rename ad on Meta')}
          </Button>
        </div>
      )}
      <p className="text-body-sm text-text-secondary" data-testid="live-edit-not-offered">
        {t('Not offered: replacing the creative (not verified with Meta), moving the ad, switching budget type, or changing the optimisation goal.')}
      </p>
    </div>
  );
}

/**
 * P1-13: copy the published campaign on Meta. Meta creates the copy PAUSED (NADIA asks for PAUSED explicitly and shows
 * the status Meta reports); it becomes a new Ad Studio draft linked to the copied ids (AC-P1-13a).
 */
export function CopyOnMetaControl({ draft }: { draft: Draft }) {
  const t = useT();
  const toast = useToast();
  const [confirming, setConfirming] = useState(false);
  const key = useIntentKey();
  const run = useMutation(() => adStudioService.copyLive(draft.id, key.get()), {
    invalidate: ['ads:studio:', 'campaigns'],
    onSuccess: (d: Draft) => {
      key.settle();
      setConfirming(false);
      if (d.id !== draft.id) toast({ tone: 'success', title: t('Meta created a paused copy'), description: d.id });
      else toast({ tone: 'warning', title: t('Meta did not confirm the copy'), description: d.error ?? undefined });
    },
    onError: (e: Error) => {
      key.settle(e);
      setConfirming(false);
      toast({ tone: 'error', title: t('Could not copy the ad'), description: e.message });
    },
  });
  if (draft.mode !== 'live' || !draft.canCopy) return null;
  return (
    <div data-testid="copy-on-meta">
      <Button icon="content_copy" loading={run.isPending} onClick={() => setConfirming(true)}>
        {t('Copy on Meta (paused)')}
      </Button>
      <Modal
        open={confirming}
        onClose={() => setConfirming(false)}
        icon="content_copy"
        title={t('Copy this campaign on Meta?')}
        footer={
          <>
            <Button onClick={() => setConfirming(false)}>{t('Cancel')}</Button>
            <Button variant="primary" loading={run.isPending} onClick={() => void run.mutate()}>
              {t('Create paused copy')}
            </Button>
          </>
        }
      >
        <p className="text-body-sm text-text-secondary">
          {t('Meta copies the campaign, its ad set and its ad as PAUSED objects. Nothing spends until you start the copy. NADIA tracks it as a new draft.')}
        </p>
      </Modal>
    </div>
  );
}
