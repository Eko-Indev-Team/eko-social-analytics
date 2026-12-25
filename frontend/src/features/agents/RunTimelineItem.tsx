import { useState } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { Skeleton } from '@/components/ui/States';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT, type Translate } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { agentsService } from '@/services/agents';
import type { AgentRunDetail, AgentRunSummary, KnowledgeRef } from '@/types/agents';
import { ACTION_STATUS, formatDateTime, relativeTime, RUN_STATUS, StatusBadge, TRIGGER_LABEL } from './agentMeta';

const OUTCOME: Record<string, string> = {
  awaiting_approval: msg('waiting for approval'),
  suggested: msg('suggested only'),
  auto_executed: msg('done automatically'),
  auto_failed: msg('failed when done automatically'),
  deduplicated: msg('already raised, skipped'),
  over_limit: msg('over the limit, skipped'),
  unknown_tool: msg('unknown tool'),
};

const COUNT_LABELS: Record<string, string> = {
  planned: msg('planned'),
  proposed: msg('proposed'),
  autoExecuted: msg('done automatically'),
  deduplicated: msg('already raised'),
  overLimit: msg('over limit'),
  failed: msg('failed'),
};

function describe(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (Array.isArray(value)) return value.length === 0 ? '0' : `${value.length}`;
  if (typeof value === 'object') return `${Object.keys(value as object).length}`;
  return String(value);
}

/** The agent's own knowledge entries (key and version) a run or an action was decided from. */
export function KnowledgeUsed({ refs }: { refs: KnowledgeRef[] }) {
  const t = useT();
  return (
    <section data-testid="knowledge-used">
      <h4 className="flex items-center gap-1 font-semibold text-text-primary mb-1">
        <Icon name="menu_book" className="text-[1rem] text-ai-accent" />
        {t('Knowledge used')}
      </h4>
      {refs.length === 0 ? (
        <p className="text-text-tertiary">{t('No knowledge entries were read on this run.')}</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {refs.map((r) => (
            <Badge key={r.id} tone="ai" className="font-mono-code">
              {r.key} v{r.version}
            </Badge>
          ))}
        </div>
      )}
    </section>
  );
}

/** The context snapshot as a readable list: what the agent saw, what it proposed and what happened. */
function ThinkingTrace({ run, t }: { run: AgentRunDetail; t: Translate }) {
  const snap = run.contextSnapshot ?? {};
  const harness = (snap.harness ?? {}) as Record<string, unknown>;
  const notes = Array.isArray(snap.notes) ? (snap.notes as string[]) : [];
  const decisions = Array.isArray(harness.decisions) ? (harness.decisions as Record<string, unknown>[]) : [];
  const sources = (harness.sources ?? {}) as Record<string, { ok: boolean; detail: string }>;
  const kb = Array.isArray(snap.kb) ? (snap.kb as KnowledgeRef[]) : [];
  const seen = Object.entries(snap).filter(([k]) => !['harness', 'notes', 'kb'].includes(k));
  return (
    <div className="space-y-3 text-[0.8125rem]">
      <section>
        <h4 className="font-semibold text-text-primary mb-1">{t('1. What it saw')}</h4>
        {seen.length === 0 && notes.length === 0 ? (
          <p className="text-text-tertiary">{t('No inputs were recorded for this run.')}</p>
        ) : (
          <ul className="list-disc pl-5 space-y-0.5 text-text-secondary">
            {seen.map(([k, v]) => (
              <li key={k}>
                <span className="font-mono-code text-text-primary">{k}</span>:{' '}
                {Array.isArray(v) ? t('{n} item(s)', { n: v.length }) : typeof v === 'object' && v !== null ? (
                  <span>
                    {Object.entries(v as Record<string, unknown>)
                      .filter(([, inner]) => typeof inner !== 'object' || inner === null || Array.isArray(inner))
                      .map(([ik, iv]) => `${ik} = ${describe(iv)}`)
                      .join(' · ')}
                  </span>
                ) : (
                  describe(v)
                )}
              </li>
            ))}
            {notes.map((n) => (
              <li key={n} className="text-status-paused">
                {n}
              </li>
            ))}
          </ul>
        )}
        {Object.keys(sources).length > 0 && (
          <p className="mt-1 text-text-tertiary">
            {t('Sources')}:{' '}
            {Object.entries(sources)
              .map(([k, s]) => `${k} ${s.ok ? '✓' : '✗'}`)
              .join(' · ')}
          </p>
        )}
      </section>
      <KnowledgeUsed refs={kb} />
      <section>
        <h4 className="font-semibold text-text-primary mb-1">{t('2. What it proposed and what happened')}</h4>
        {decisions.length === 0 ? (
          <p className="text-text-tertiary">{run.error ? t('Nothing: {reason}', { reason: run.error }) : t('Nothing to report.')}</p>
        ) : (
          <ul className="space-y-1">
            {decisions.map((d, i) => (
              <li key={`${String(d.fingerprint)}-${i}`} className="flex flex-wrap items-center gap-1.5 text-text-secondary">
                <Badge tone="neutral" className="font-mono-code">
                  {String(d.kind)}
                </Badge>
                <span className="text-text-primary">{String(d.title ?? d.fingerprint ?? '')}</span>
                <span>→ {t(OUTCOME[String(d.outcome)] ?? String(d.outcome))}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
      {run.actions.length > 0 && (
        <section>
          <h4 className="font-semibold text-text-primary mb-1">{t('3. Actions now')}</h4>
          <ul className="space-y-1">
            {run.actions.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center gap-1.5">
                <StatusBadge map={ACTION_STATUS} value={a.status} />
                <span className="text-text-secondary">{String((a.finalPayload ?? a.payload).title ?? a.kind)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function TraceLoader({ id }: { id: string }) {
  const t = useT();
  const q = useQuery(`agents:run:${id}`, () => agentsService.run(id));
  if (q.status === 'loading') return <Skeleton className="h-24" />;
  if (q.status === 'error' || !q.data) return <p className="text-error text-[0.8125rem]">{q.error?.message ?? t('Could not load this run.')}</p>;
  return <ThinkingTrace run={q.data} t={t} />;
}

export function RunTimelineItem({ run, agentTitle }: { run: AgentRunSummary; agentTitle: string }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const status = RUN_STATUS[run.status];
  const counts = Object.entries(run.counts ?? {}).filter(([, n]) => n);
  return (
    <li className="relative pl-8" data-testid={`run-${run.id}`}>
      <span
        className={cn(
          'absolute left-0 top-1 w-6 h-6 rounded-full flex items-center justify-center ring-4 ring-surface-canvas',
          run.status === 'failed' ? 'bg-rose-900/60 text-rose-300' : run.status === 'succeeded' ? 'bg-emerald-900/60 text-emerald-300' : 'bg-slate-800 text-slate-300',
        )}
      >
        <Icon name={status.icon} className="text-[0.875rem]" />
      </span>
      <div className="rounded-xl border border-border-strong bg-surface-card shadow-card p-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-text-primary">{t(agentTitle)}</span>
          <StatusBadge map={RUN_STATUS} value={run.status} />
          <Badge tone="neutral">{t(TRIGGER_LABEL[run.trigger] ?? run.trigger)}</Badge>
          <span className="ml-auto text-[0.75rem] text-text-tertiary" title={formatDateTime(run.startedAt ?? run.queuedAt)}>
            {relativeTime(t, run.startedAt ?? run.queuedAt)}
          </span>
        </div>
        <p className="mt-1 text-[0.75rem] text-text-secondary">
          {counts.length ? counts.map(([k, n]) => `${n} ${t(COUNT_LABELS[k] ?? k)}`).join(' · ') : run.error ? run.error : t('Nothing new.')}
        </p>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="mt-2 flex items-center gap-1 text-label-md font-semibold text-ai-accent hover:underline"
        >
          <Icon name={open ? 'expand_less' : 'psychology'} className="text-[1rem]" />
          {open ? t('Hide thinking trace') : t('Thinking trace')}
        </button>
        {open && (
          <div className="mt-2 border-t border-border-subtle pt-2">
            <TraceLoader id={run.id} />
          </div>
        )}
      </div>
    </li>
  );
}
