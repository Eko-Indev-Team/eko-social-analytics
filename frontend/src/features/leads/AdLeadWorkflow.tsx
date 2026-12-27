import { useEffect, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { LeadStatusBadge, leadStatusLabel } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Field, Select } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { invalidateQueries, useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { ApiError } from '@/lib/api/client';
import { isDemoMode } from '@/lib/config';
import { formatDateTime } from '@/features/ads/adsFormat';
import { adsService } from '@/services/ads';
import { workspaceService } from '@/services/workspace';
import { LEAD_WORKFLOW_STATUSES, type AdLead, type AdLeadPatch, type LeadWorkflowStatus } from '@/types/ads';

export const NOTES_MAX = 4000;

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused disabled:opacity-60';

interface Draft {
  status: LeadWorkflowStatus;
  assigneeMemberId: string;
  notes: string;
}

const draftOf = (lead: AdLead): Draft => ({ status: lead.status, assigneeMemberId: lead.assigneeMemberId ?? '', notes: lead.notes ?? '' });

/** Only what changed, so a save never rewrites a field someone else is editing; blank notes / assignee clear them. */
export function workflowPatch(lead: AdLead, draft: Draft): AdLeadPatch | null {
  const patch: AdLeadPatch = {};
  if (draft.status !== lead.status) patch.status = draft.status;
  if ((draft.assigneeMemberId || null) !== lead.assigneeMemberId) patch.assigneeMemberId = draft.assigneeMemberId || null;
  if ((draft.notes.trim() || null) !== (lead.notes ?? null)) patch.notes = draft.notes.trim() || null;
  return Object.keys(patch).length ? { ...patch, expectedVersion: lead.workflowVersion } : null;
}

/**
 * Follow-up of one ad lead (Unit 9, P1-17): status, who is calling it and staff notes, saved with
 * `PATCH /ads/leads/{id}` and a version check. Nothing is shown as saved until the server confirms; a save that
 * raced another person's gets a "changed by someone else" message instead of overwriting. Read-only without `write`.
 */
export function AdLeadWorkflow({ lead }: { lead: AdLead }) {
  return <WorkflowForm key={lead.id} lead={lead} />;
}

function WorkflowForm({ lead }: { lead: AdLead }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const editable = can('write');
  // `base` is the stored version the edit started from: the patch and its expectedVersion are computed against it.
  const [base, setBase] = useState<AdLead>(lead);
  const [draft, setDraft] = useState<Draft>(() => draftOf(lead));
  const [failure, setFailure] = useState<{ conflict: boolean; message: string } | null>(null);
  const [adoptNext, setAdoptNext] = useState(false);
  const patch = workflowPatch(base, draft);
  const dirty = patch !== null;

  // Newer data from the server replaces the form only when nothing is being edited, or when the person asked for it
  // ("Load the latest version"). Typed changes are never thrown away silently: saving them over a newer version gets 409.
  useEffect(() => {
    if (lead === base) return;
    const newer = lead.workflowVersion !== base.workflowVersion;
    if (newer && dirty && !adoptNext) return;
    setBase(lead);
    if (!dirty || newer) setDraft(draftOf(lead));
    if (adoptNext) {
      setAdoptNext(false);
      setFailure(null);
    }
  }, [lead, base, dirty, adoptNext]);

  const team = useQuery('workspace:team', workspaceService.team, { enabled: editable, isEmpty: () => false });
  const save = useMutation((patch: AdLeadPatch) => adsService.updateLead(lead.id, patch), {
    invalidate: ['ads:', 'leads:'],
    onSuccess: (updated) => {
      setFailure(null);
      setBase(updated);
      setDraft(draftOf(updated));
      toast({ tone: isDemoMode ? 'demo' : 'success', title: t('Lead follow-up saved') });
    },
    onError: (e) =>
      setFailure(
        e instanceof ApiError && e.status === 409
          ? { conflict: true, message: t('Someone else changed this lead while you were editing. Load the latest version, then make your change again.') }
          : { conflict: false, message: e.message },
      ),
  });

  const fieldId = `lead-${lead.id}`;

  if (!editable) {
    return (
      <section aria-label={t('Follow-up')} className="rounded-xl border border-border-strong p-4 space-y-2">
        <h3 className="text-label-md font-semibold text-text-primary">{t('Follow-up')}</h3>
        <p className="flex items-center gap-2 text-body-sm">
          <LeadStatusBadge status={lead.status} />
          <span className="text-text-secondary">{lead.assigneeName ? t('Assigned to {name}', { name: lead.assigneeName }) : t('Not assigned')}</span>
        </p>
        <p className="text-[0.75rem] text-text-tertiary flex items-center gap-1">
          <Icon name="lock" className="text-[0.875rem]" />
          {lead.notes ?? t('Notes are visible to editors and admins only.')}
        </p>
      </section>
    );
  }

  // Assignable people: active Owners, Admins and Editors (the server checks the same), plus the current assignee so a
  // suspended person's assignment stays visible until someone changes it.
  const members = (team.data ?? []).filter((m) => m.status === 'active' && m.access !== 'Viewer');
  const current = base.assigneeMemberId && !members.some((m) => m.id === base.assigneeMemberId);

  return (
    <section aria-label={t('Follow-up')} className="rounded-xl border border-border-strong p-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-label-md font-semibold text-text-primary">{t('Follow-up')}</h3>
        {lead.statusChangedAt && (
          <span className="text-[0.6875rem] text-text-tertiary">{t('Status changed {when}', { when: formatDateTime(lead.statusChangedAt) })}</span>
        )}
      </div>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (patch) void save.mutate(patch);
        }}
      >
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Field label={t('Status')} htmlFor={`${fieldId}-status`}>
            <Select
              id={`${fieldId}-status`}
              value={draft.status}
              disabled={save.isPending}
              onChange={(e) => setDraft({ ...draft, status: e.target.value as LeadWorkflowStatus })}
            >
              {LEAD_WORKFLOW_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {t(leadStatusLabel(s))}
                </option>
              ))}
            </Select>
          </Field>
          <Field
            label={t('Assigned to')}
            htmlFor={`${fieldId}-assignee`}
            hint={
              team.error
                ? t('Could not load the team list.')
                : lead.assigneeActive === false
                  ? t('This person is no longer active. Assign the lead to someone else.')
                  : undefined
            }
          >
            <Select
              id={`${fieldId}-assignee`}
              value={draft.assigneeMemberId}
              disabled={save.isPending || !team.data}
              onChange={(e) => setDraft({ ...draft, assigneeMemberId: e.target.value })}
            >
              <option value="">{t('Not assigned')}</option>
              {current && (
                <option value={base.assigneeMemberId ?? ''}>
                  {base.assigneeName ?? base.assigneeMemberId} {base.assigneeActive === false ? `(${t('inactive')})` : ''}
                </option>
              )}
              {members.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Field label={t('Notes')} htmlFor={`${fieldId}-notes`} hint={t('{used} / {max} characters', { used: draft.notes.length, max: NOTES_MAX })}>
          <textarea
            id={`${fieldId}-notes`}
            rows={3}
            maxLength={NOTES_MAX}
            className={textareaCls}
            value={draft.notes}
            disabled={save.isPending}
            placeholder={t('What was discussed, when to call back…')}
            onChange={(e) => setDraft({ ...draft, notes: e.target.value })}
          />
        </Field>
        {failure && (
          <div role="alert" className="rounded-lg border border-error/40 bg-error-container p-3 text-body-sm text-error space-y-2">
            <p>{failure.message}</p>
            {failure.conflict && (
              <Button type="button" size="xs" variant="secondary" icon="refresh" onClick={() => {
                  setAdoptNext(true);
                  invalidateQueries('ads:');
                }}
              >
                {t('Load the latest version')}
              </Button>
            )}
          </div>
        )}
        <div className="flex items-center justify-end gap-2">
          {dirty && !save.isPending && <span className="text-[0.75rem] text-text-tertiary mr-auto">{t('Unsaved changes')}</span>}
          <Button type="button" size="sm" variant="ghost" disabled={!patch || save.isPending} onClick={() => { setDraft(draftOf(base)); setFailure(null); }}>
            {t('Discard')}
          </Button>
          <Button type="submit" size="sm" variant="primary" icon="save" disabled={!patch || save.isPending}>
            {save.isPending ? t('Saving…') : t('Save follow-up')}
          </Button>
        </div>
      </form>
    </section>
  );
}

/** Meta campaign / ad set ids with where they came from; "Unavailable" when NADIA does not know them (never guessed). */
export function useAttribution(lead: AdLead) {
  const t = useT();
  const unavailable = <span className="text-text-tertiary">{t('Unavailable')}</span>;
  const source =
    lead.campaignAttribution === 'lead' ? t("from Meta's lead record") : lead.campaignAttribution === 'ad' ? t('from the ad this lead came through') : null;
  return {
    campaign: lead.metaCampaignId ? (
      <span className="tnum">
        {lead.metaCampaignId}
        {source && <span className="ml-2 text-[0.75rem] text-text-tertiary">({source})</span>}
      </span>
    ) : (
      unavailable
    ),
    adset: lead.metaAdsetId ? <span className="tnum">{lead.metaAdsetId}</span> : unavailable,
  };
}
