import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { Badge, DemoBadge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile } from '@/components/ui/ProgressPanel';
import { TrendRow } from '@/components/ui/TrendTile';
import { EmptyState, QueryState } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { AgentsTabs, formatDateTime, percent } from '@/features/agents/agentMeta';
import { agentsService } from '@/services/agents';

/** A 0–1 rate as a percent for a progress bar (null stays null). */
const rate = (v: number | null | undefined) => (v === null || v === undefined ? null : v * 100);
const dash = (v: number | null | undefined, suffix = '') => (v === null || v === undefined ? '—' : `${v}${suffix}`);

/** Metrics: acceptance, edit distance, time to decide, completion, time saved (estimate) and the evaluation results. */
export default function AgentsMetricsPage() {
  const t = useT();
  useDocumentTitle(t('Agents metrics'));
  const toast = useToast();
  const { can } = useAuth();
  const query = useQuery('agents:metrics', () => agentsService.metrics(30));
  const runEval = useMutation(() => agentsService.runEval(), {
    invalidate: ['agents:'],
    onSuccess: (r) => toast({ tone: r.failed ? 'warning' : isDemoMode ? 'demo' : 'success', title: t('Evaluation: {passed}/{total} passed', { passed: r.passed, total: r.total }) }),
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Agents metrics')}
        titleAddon={isDemoMode ? <DemoBadge /> : undefined}
        description={t('Last 30 days. A human edit is the learning signal: the closer the edit distance is to 0, the better the drafts.')}
        actions={
          can('settings:manage') ? (
            <Button icon="fact_check" onClick={() => runEval.mutate()} loading={runEval.isPending}>
              {t('Run evaluation')}
            </Button>
          ) : undefined
        }
      />
      <AgentsTabs />
      <QueryState query={query}>
        {(m) => (
          <div className="space-y-6">
            {/* The two chosen looks: trend tiles for times and edits, a progress panel for the two rates. */}
            <TrendRow cols={3}>
              <KpiCard label={msg('Avg. edit distance')} value={dash(m.totals.avgEditDistance)} icon="edit_note" tone="ai" hint={msg('Characters changed before approving (0 = approved as drafted).')} />
              <KpiCard label={msg('Time to decide')} value={dash(m.totals.medianMinutesToDecide, ' min')} icon="timer" tone="teal" hint={msg('Median minutes from proposal to decision.')} />
              <KpiCard
                label={msg('Time saved')}
                value={dash(Math.round(m.totals.timeSavedMinutesEstimate), ' min')}
                icon="schedule"
                tone="warning"
                hint={msg('Estimate: done actions × the minutes a person usually spends on each.')}
              />
            </TrendRow>
            <ProgressPanel count={2}>
              <ProgressTile label={msg('Acceptance rate')} value={percent(m.totals.acceptanceRate)} icon="thumb_up" color="mint" share={rate(m.totals.acceptanceRate)} shareInValue hint={msg('Approved or edited, out of all decided actions.')} />
              <ProgressTile label={msg('Completion rate')} value={percent(m.totals.completionRate)} icon="task_alt" color="amber" share={rate(m.totals.completionRate)} shareInValue hint={msg('Executed actions that finished without an error.')} />
            </ProgressPanel>

            <Card className="p-4">
              <CardHeader title={t('Actions per agent')} subtitle={t('{n} proposed, {p} waiting', { n: m.totals.proposed, p: m.totals.pending })} />
              {m.agents.length === 0 ? (
                <EmptyState className="mt-4" icon="smart_toy" title={t('No agent actions yet')} />
              ) : (
                <div className="overflow-x-auto mt-3">
                  <table className="w-full text-left border-collapse text-body-sm min-w-[720px]">
                    <thead>
                      <tr>
                        <th className="py-2 px-3">{t('Agent')}</th>
                        <th className="py-2 px-3 text-right">{t('Proposed')}</th>
                        <th className="py-2 px-3 text-right">{t('Approved')}</th>
                        <th className="py-2 px-3 text-right">{t('Edited')}</th>
                        <th className="py-2 px-3 text-right">{t('Rejected')}</th>
                        <th className="py-2 px-3 text-right">{t('Done')}</th>
                        <th className="py-2 px-3 text-right">{t('Acceptance')}</th>
                        <th className="py-2 px-3 text-right">{t('Edit distance')}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border-subtle">
                      {m.agents.map((a) => (
                        <tr key={a.key}>
                          <td className="py-2 px-3 font-semibold text-text-primary">{t(a.title)}</td>
                          <td className="py-2 px-3 text-right tnum">{a.proposed ?? 0}</td>
                          <td className="py-2 px-3 text-right tnum">{a.accepted ?? 0}</td>
                          <td className="py-2 px-3 text-right tnum">{a.modified ?? 0}</td>
                          <td className="py-2 px-3 text-right tnum">{a.rejected ?? 0}</td>
                          <td className="py-2 px-3 text-right tnum">{a.done ?? 0}</td>
                          <td className="py-2 px-3 text-right tnum">{percent(a.acceptanceRate)}</td>
                          <td className="py-2 px-3 text-right tnum">{dash(a.avgEditDistance)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>

            {m.ai && (
              <Card className="p-4" data-testid="agents-ai-usage">
                <CardHeader
                  title={t('AI usage')}
                  subtitle={
                    m.ai.configured
                      ? t('AI is only asked when the rules of an agent cannot handle a case. Model: {model}', { model: m.ai.model ?? '—' })
                      : t('AI is not configured on this server: agents use their templates and rules only.')
                  }
                />
                <dl className="grid gap-2 grid-cols-2 sm:grid-cols-4 mt-3 text-[0.8125rem]">
                  <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-3 py-2">
                    <dt className="text-text-tertiary">{t('AI calls today')}</dt>
                    <dd className="font-semibold text-text-primary tnum">
                      {m.ai.callsToday}
                      {m.ai.dailyLimit ? ` / ${m.ai.dailyLimit}` : ''}
                    </dd>
                  </div>
                  <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-3 py-2">
                    <dt className="text-text-tertiary">{t('AI calls this hour')}</dt>
                    <dd className="font-semibold text-text-primary tnum">
                      {m.ai.callsThisHour}
                      {m.ai.hourlyLimit ? ` / ${m.ai.hourlyLimit}` : ''}
                    </dd>
                  </div>
                  <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-3 py-2">
                    <dt className="text-text-tertiary">{t('Cache hits today')}</dt>
                    <dd className="font-semibold text-text-primary tnum">{m.ai.cacheHitsToday}</dd>
                  </div>
                  <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-3 py-2">
                    <dt className="text-text-tertiary">{t('Tokens today (in / out)')}</dt>
                    <dd className="font-semibold text-text-primary tnum">
                      {m.ai.inputTokensToday} / {m.ai.outputTokensToday}
                    </dd>
                  </div>
                </dl>
                <p className="mt-2 text-[0.75rem] text-text-tertiary">
                  {t('Equivalent cost today: ${cost} (list-price equivalent; the subscription is not billed per call).', {
                    cost: m.ai.equivalentCostUsdToday.toFixed(4),
                  })}
                </p>
                {m.ai.agents.length === 0 ? (
                  <p className="mt-3 text-body-sm text-text-tertiary">{t('No agent needed AI in this period.')}</p>
                ) : (
                  <div className="overflow-x-auto mt-3">
                    <table className="w-full text-left border-collapse text-body-sm min-w-[560px]">
                      <thead>
                        <tr>
                          <th className="py-2 px-3">{t('Agent')}</th>
                          <th className="py-2 px-3 text-right">{t('AI needed')}</th>
                          <th className="py-2 px-3 text-right">{t('AI used')}</th>
                          <th className="py-2 px-3 text-right">{t('From cache')}</th>
                          <th className="py-2 px-3 text-right">{t('Template instead')}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border-subtle">
                        {m.ai.agents.map((a) => (
                          <tr key={a.key}>
                            <td className="py-2 px-3 font-semibold text-text-primary">{t(a.title)}</td>
                            <td className="py-2 px-3 text-right tnum">{a.aiNeeded}</td>
                            <td className="py-2 px-3 text-right tnum">{a.aiUsed}</td>
                            <td className="py-2 px-3 text-right tnum">{a.aiCacheHits}</td>
                            <td className="py-2 px-3 text-right tnum">{a.aiFallback}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
            )}

            <div className="grid gap-4 lg:grid-cols-2">
              <Card className="p-4">
                <CardHeader title={t('Edit distance trend')} subtitle={t('Average per day for approved actions')} />
                {m.editDistanceTrend.length === 0 ? (
                  <p className="mt-3 text-body-sm text-text-tertiary">{t('No decisions yet.')}</p>
                ) : (
                  <ul className="mt-3 space-y-1.5">
                    {m.editDistanceTrend.map((d) => {
                      const max = Math.max(1, ...m.editDistanceTrend.map((x) => x.avgEditDistance));
                      return (
                        <li key={d.date} className="flex items-center gap-2 text-[0.75rem]">
                          <span className="w-20 text-text-tertiary tnum">{d.date}</span>
                          <span className="flex-1 h-2 rounded-full bg-surface-card-subtle overflow-hidden">
                            <span className="block h-full bg-ai-accent rounded-full" style={{ width: `${(d.avgEditDistance / max) * 100}%` }} />
                          </span>
                          <span className="w-24 text-right tnum text-text-secondary">
                            {d.avgEditDistance} · {t('{n} decided', { n: d.decisions })}
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </Card>

              <Card className="p-4">
                <CardHeader title={t('Evaluation')} subtitle={t('Golden cases each agent must pass (no AI tokens are used for deterministic agents).')} />
                {!m.lastEval ? (
                  <p className="mt-3 text-body-sm text-text-tertiary">{t('No evaluation has been run yet.')}</p>
                ) : (
                  <div className="mt-3 space-y-2">
                    <div className="flex flex-wrap items-center gap-2 text-body-sm">
                      <Badge tone={m.lastEval.failed ? 'error' : 'active'} dot>
                        {t('{passed}/{total} passed', { passed: m.lastEval.passed, total: m.lastEval.total })}
                      </Badge>
                      <span className="text-text-tertiary">{formatDateTime(m.lastEval.finishedAt ?? m.lastEval.startedAt)}</span>
                    </div>
                    <ul className="space-y-1 text-[0.8125rem]">
                      {m.lastEval.results.map((r) => (
                        <li key={`${r.agentKey}-${r.name}`} className="flex items-start gap-2">
                          <Badge tone={r.passed ? 'active' : 'error'}>{r.passed ? t('Pass') : t('Fail')}</Badge>
                          <span className="text-text-secondary">
                            <span className="font-mono-code text-text-tertiary">{r.agentKey}</span> · {r.name}
                            {r.problems.length > 0 && <span className="block text-error">{r.problems.join('; ')}</span>}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </Card>
            </div>
            <EvalHistory />
          </div>
        )}
      </QueryState>
    </div>
  );
}

/** X-6: the evaluation cases and the recent runs from GET /agents/eval, so earlier runs stay visible after a new one. */
function EvalHistory() {
  const t = useT();
  const query = useQuery('agents:eval', () => agentsService.evalResults());
  return (
    <Card className="p-4" data-testid="agents-eval-history">
      <QueryState query={query}>
        {(e) => {
          const builtIn = e.cases.filter((c) => c.builtIn).length;
          return (
            <>
              <CardHeader
                title={t('Evaluation history')}
                subtitle={t('{builtIn} built-in cases, {own} workspace cases', { builtIn, own: e.cases.length - builtIn })}
              />
              {e.runs.length === 0 ? (
                <p className="mt-3 text-body-sm text-text-tertiary">{t('No evaluation has been run yet.')}</p>
              ) : (
                <div className="overflow-x-auto mt-3">
                  <table className="w-full text-left border-collapse text-body-sm min-w-[560px]">
                    <thead>
                      <tr>
                        <th className="py-2 px-3">{t('Started')}</th>
                        <th className="py-2 px-3">{t('Agent')}</th>
                        <th className="py-2 px-3">{t('Status')}</th>
                        <th className="py-2 px-3 text-right">{t('Passed')}</th>
                        <th className="py-2 px-3 text-right">{t('Failed')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {e.runs.map((r) => (
                        <tr key={r.id} className="border-t border-border-subtle" data-testid="agents-eval-run">
                          <td className="py-2 px-3 text-text-secondary">{formatDateTime(r.startedAt)}</td>
                          <td className="py-2 px-3 font-mono-code text-text-tertiary">{r.agentKey ?? t('All agents')}</td>
                          <td className="py-2 px-3">
                            <Badge tone={r.status === 'succeeded' && !r.failed ? 'active' : r.status === 'running' ? 'scheduled' : 'error'}>{t(r.status === 'succeeded' ? 'Succeeded' : r.status === 'running' ? 'Running' : 'Failed')}</Badge>
                          </td>
                          <td className="py-2 px-3 text-right tnum">{r.passed}</td>
                          <td className="py-2 px-3 text-right tnum">{r.failed}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          );
        }}
      </QueryState>
    </Card>
  );
}
