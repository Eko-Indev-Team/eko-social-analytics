import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { useToast } from '@/components/ui/Toast';
import { useT } from '@/i18n/I18nContext';
import { agentsService } from '@/services/agents';
import { cn } from '@/lib/format';
import type { AgentAction } from '@/types/agents';
import { ACTION_STATUS, formatDateTime, relativeTime, RISK, StatusBadge } from './agentMeta';
import { ACTION_FIELD_LABELS, ACTION_SUMMARIES } from './inbox';

const FIELD_LABEL: Record<string, string> = { title: 'Title', body: 'Message', ...ACTION_FIELD_LABELS };

function text(value: unknown): string {
  return value === null || value === undefined ? '' : String(value);
}

/**
 * One proposed (or decided) action: what it wants to do, why (rationale + evidence rows), confidence and risk, and the
 * payload in an inline editor. Approve / Edit & approve / Reject (reason) while it waits; Undo once done.
 */
export function InboxCard({
  action,
  canDecide,
  busy,
  onApprove,
  onModify,
  onReject,
  onUndo,
}: {
  action: AgentAction;
  canDecide: boolean;
  busy?: boolean;
  onApprove: () => void;
  onModify: (payload: Record<string, string>) => void;
  onReject: (reason: string) => void;
  onUndo: () => void;
}) {
  const t = useT();
  const shown = action.finalPayload ?? action.payload;
  const initial = useMemo(() => Object.fromEntries(action.editableFields.map((f) => [f, text(shown[f])])), [action.editableFields, shown]);
  const [draft, setDraft] = useState<Record<string, string>>(initial);
  const [whyOpen, setWhyOpen] = useState(true);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');
  const open = action.status === 'proposed';
  const editable = open && canDecide && !action.suggestionOnly;
  const edited = action.editableFields.some((f) => draft[f] !== initial[f]);
  const toast = useToast();
  // X-6: "Copy text" copies the proposed text and tells the server (POST /agents/actions/{id}/copy), an implicit signal
  // that a person used the suggestion. The signal is best-effort: a failure never blocks the copy.
  const copyText = action.editableFields.map((f) => (editable ? draft[f] : text(shown[f]))).filter(Boolean).join('\n\n');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(copyText);
    } catch {
      toast({ tone: 'error', title: t('Copy failed'), description: t('Select the text and copy it yourself.') });
      return;
    }
    toast({ title: t('Copied') });
    void agentsService.copySignal(action.id).catch(() => undefined);
  };
  const changed = Object.fromEntries(action.editableFields.filter((f) => draft[f] !== initial[f]).map((f) => [f, draft[f]]));
  const href = typeof shown.href === 'string' ? shown.href : null;
  const fixLabel = typeof shown.fixLabel === 'string' ? shown.fixLabel : null;
  // Lead actions (lead_followup): link to the lead, show the channel and the hand-over caller.
  const leadKey = typeof shown.leadKey === 'string' ? shown.leadKey : null;
  const channel = shown.channel === 'instagram_dm' ? 'Instagram DM' : shown.channel === 'call_task' ? 'Call task' : null;
  const assignee = typeof shown.assigneeName === 'string' ? shown.assigneeName : null;
  const severity = typeof shown.severity === 'string' ? shown.severity : null;
  const risk = RISK[action.risk];
  const Summary = ACTION_SUMMARIES[action.kind];

  return (
    <Card className="p-4 flex flex-col gap-3" data-testid={`inbox-card-${action.id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex items-center gap-1.5 text-label-md font-semibold text-text-primary">
          <Icon name="smart_toy" className="text-[1rem] text-sky-400" />
          {t(action.agentTitle)}
        </span>
        <Badge tone="neutral" className="font-mono-code">
          {action.kind}
        </Badge>
        <StatusBadge map={ACTION_STATUS} value={action.status} />
        <Badge tone={risk.tone}>{t(risk.label)}</Badge>
        {action.confidence !== null && (
          <Badge tone="ai" icon="insights">
            {t('Confidence {value}%', { value: Math.round(action.confidence * 100) })}
          </Badge>
        )}
        {severity && severity !== 'standard' && (
          <Badge tone={severity === 'urgent' ? 'error' : 'amber'}>{severity === 'urgent' ? t('Urgent') : t('High priority')}</Badge>
        )}
        {channel && <Badge tone="neutral" icon={channel === 'Call task' ? 'call' : 'chat'}>{t(channel)}</Badge>}
        {assignee && <Badge tone="neutral" icon="person">{t('Caller: {name}', { name: assignee })}</Badge>}
        {action.suggestionOnly && <Badge tone="neutral">{t('Suggestion only (L0)')}</Badge>}
        <span className="ml-auto text-[0.75rem] text-text-tertiary" title={formatDateTime(action.createdAt)}>
          {relativeTime(t, action.createdAt)}
        </span>
      </div>

      <div className="space-y-2">
        {Summary && <Summary action={action} payload={shown} />}
        {action.editableFields.map((field) =>
          editable ? (
            <label key={field} className="block">
              <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t(FIELD_LABEL[field] ?? field)}</span>
              {field === 'body' || field === 'caption' || field === 'message' ? (
                <textarea
                  value={draft[field]}
                  onChange={(e) => setDraft((d) => ({ ...d, [field]: e.target.value }))}
                  rows={3}
                  aria-label={t(FIELD_LABEL[field] ?? field)}
                  className="mt-1 w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:border-border-focused"
                />
              ) : (
                <TextInput
                  className="mt-1"
                  value={draft[field]}
                  aria-label={t(FIELD_LABEL[field] ?? field)}
                  onChange={(e) => setDraft((d) => ({ ...d, [field]: e.target.value }))}
                />
              )}
            </label>
          ) : (
            <div key={field}>
              {field === 'title' ? (
                <h3 className="font-heading text-[1.0625rem] leading-6 font-semibold text-text-primary">{text(shown[field])}</h3>
              ) : (
                <p className="text-body-sm text-text-secondary whitespace-pre-line">{text(shown[field])}</p>
              )}
            </div>
          ),
        )}
        {action.editableFields.length === 0 && !Summary && (
          <pre className="text-[0.75rem] bg-surface-card-subtle border border-border-strong rounded-lg p-2 overflow-x-auto">{JSON.stringify(shown, null, 2)}</pre>
        )}
        {copyText && (
          <Button size="xs" variant="ghost" icon="content_copy" onClick={() => void copy()} data-testid="agent-action-copy">
            {t('Copy text')}
          </Button>
        )}
        {href && (
          <Link to={href} className="inline-flex items-center gap-1 text-label-md font-semibold text-sky-400 hover:underline">
            <Icon name={leadKey ? 'person_search' : 'build'} className="text-[1rem]" />
            {leadKey ? t('Open lead') : `${t('How to fix')}: ${fixLabel ?? href}`}
          </Link>
        )}
      </div>

      <div className="rounded-lg border border-border-strong bg-surface-card-subtle">
        <button
          type="button"
          onClick={() => setWhyOpen((v) => !v)}
          aria-expanded={whyOpen}
          className="w-full flex items-center justify-between px-3 py-2 text-label-md font-semibold text-text-primary"
        >
          <span className="flex items-center gap-1.5">
            <Icon name="help" className="text-[1rem] text-ai-accent" />
            {t('Why')}
          </span>
          <Icon name={whyOpen ? 'expand_less' : 'expand_more'} className="text-[1.125rem] text-text-tertiary" />
        </button>
        {whyOpen && (
          <div className="px-3 pb-3 space-y-2">
            <p className="text-body-sm text-text-secondary">{action.rationale}</p>
            {action.evidence.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-[0.75rem]">
                  <thead>
                    <tr>
                      <th className="py-1.5 px-2">{t('Evidence')}</th>
                      <th className="py-1.5 px-2">{t('Value')}</th>
                      <th className="py-1.5 px-2">{t('Source')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-subtle">
                    {action.evidence.map((e, i) => (
                      <tr key={`${e.label}-${i}`}>
                        <td className="py-1.5 px-2 text-text-secondary">{e.label}</td>
                        <td className="py-1.5 px-2 font-semibold text-text-primary tnum">{text(e.value)}</td>
                        <td className="py-1.5 px-2 text-text-tertiary font-mono-code">{e.source ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>

      {action.result && !open && (
        <p className="text-[0.75rem] text-text-tertiary">
          {typeof action.result.reason === 'string'
            ? t('Reason: {reason}', { reason: action.result.reason })
            : typeof action.result.error === 'string'
              ? t('Error: {error}', { error: action.result.error })
              : action.decidedAt
                ? t('Decided {time}', { time: relativeTime(t, action.decidedAt) })
                : null}
        </p>
      )}

      {open && canDecide && (
        <div className="flex flex-col gap-2 border-t border-border-subtle pt-3">
          {rejecting ? (
            <div className="flex flex-wrap items-center gap-2">
              <TextInput
                aria-label={t('Reason for rejecting')}
                placeholder={t('Why is this wrong? (optional, helps the agent learn)')}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                className="flex-1 min-w-[220px]"
              />
              <Button size="sm" variant="danger" icon="block" disabled={busy} onClick={() => onReject(reason.trim())}>
                {t('Confirm reject')}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setRejecting(false)}>
                {t('Cancel')}
              </Button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              {!action.suggestionOnly && (
                <>
                  <Button size="sm" variant="primary" icon="check" disabled={busy || edited} onClick={onApprove}>
                    {t('Approve')}
                  </Button>
                  <Button size="sm" icon="edit" disabled={busy || !edited} onClick={() => onModify(changed)}>
                    {t('Edit & approve')}
                  </Button>
                </>
              )}
              <Button size="sm" variant="ghost" icon="block" disabled={busy} onClick={() => setRejecting(true)}>
                {action.suggestionOnly ? t('Dismiss') : t('Reject')}
              </Button>
              {edited && (
                <button type="button" className={cn('text-[0.75rem] text-text-tertiary hover:text-text-primary underline')} onClick={() => setDraft(initial)}>
                  {t('Undo my edits')}
                </button>
              )}
            </div>
          )}
        </div>
      )}
      {action.status === 'done' && action.canUndo && canDecide && (
        <div className="border-t border-border-subtle pt-3">
          <Button size="sm" icon="undo" disabled={busy} onClick={onUndo}>
            {t('Undo')}
          </Button>
        </div>
      )}
    </Card>
  );
}
