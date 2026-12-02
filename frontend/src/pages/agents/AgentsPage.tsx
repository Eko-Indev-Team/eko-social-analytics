import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { DemoBadge } from '@/components/ui/Badge';
import { Notice } from '@/components/ui/Misc';
import { EmptyState, QueryState } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { AgentCard } from '@/features/agents/AgentCard';
import { AgentSettingsDrawer } from '@/features/agents/AgentSettingsDrawer';
import { AgentsTabs, RUN_STATUS } from '@/features/agents/agentMeta';
import { agentsService } from '@/services/agents';
import type { AgentInfo, AgentPatch } from '@/types/agents';

const INVALIDATE = ['agents:'];

/** Agents: one card per agent with status, autonomy, sources, last run, 7-day numbers and the controls. */
export default function AgentsPage() {
  const t = useT();
  useDocumentTitle(t('Agents'));
  const toast = useToast();
  const { can } = useAuth();
  const canManage = can('settings:manage');
  const query = useQuery('agents:list', agentsService.list);
  const [params] = useSearchParams();
  // `/agents?agent=funnel_roi` (links from agent reports) opens that agent's settings.
  const [settingsFor, setSettingsFor] = useState<string | null>(() => params.get('agent'));

  const update = useMutation((key: string, patch: AgentPatch) => agentsService.update(key, patch), {
    invalidate: INVALIDATE,
    onSuccess: (a) => toast({ tone: isDemoMode ? 'demo' : 'success', title: t('{agent} updated', { agent: t(a.title) }) }),
  });
  const runNow = useMutation((key: string) => agentsService.runNow(key), {
    invalidate: INVALIDATE,
    onSuccess: (run) =>
      toast({
        tone: run.status === 'failed' ? 'error' : isDemoMode ? 'demo' : 'success',
        title: run.alreadyRunning ? t('Already running') : t('Run finished: {status}', { status: t(RUN_STATUS[run.status].label) }),
        description: run.error ?? undefined,
      }),
  });
  const kill = useMutation((key: string) => agentsService.kill(key), {
    invalidate: INVALIDATE,
    onSuccess: (r) =>
      toast({
        tone: 'warning',
        title: t('{agent} stopped', { agent: t(r.agent.title) }),
        description: t('{runs} queued run(s) and {actions} open action(s) cancelled.', { runs: r.cancelledRuns, actions: r.cancelledActions }),
      }),
  });

  const confirmKill = (agent: AgentInfo) => {
    if (window.confirm(t('Stop {agent} now? It is switched off and its open proposals are cancelled.', { agent: t(agent.title) }))) kill.mutate(agent.key);
  };
  const busy = update.isPending || runNow.isPending || kill.isPending;
  const selected = query.data?.find((a) => a.key === settingsFor) ?? null;

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Agents')}
        titleAddon={isDemoMode ? <DemoBadge /> : undefined}
        description={t('Agents propose or take routine actions. You stay in control: autonomy per agent, limits, an approval inbox and a kill switch.')}
      />
      <AgentsTabs />
      {!canManage && <Notice tone="info">{t('You can see the agents and decide on their proposals. Only Admins and the Owner can change settings.')}</Notice>}
      <QueryState query={query} empty={<EmptyState icon="smart_toy" title={t('No agents yet')} />}>
        {(agents) => (
          <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
            {[...agents]
              .sort((a, b) => Number(b.implemented) - Number(a.implemented))
              .map((agent) => (
                <AgentCard
                  key={agent.key}
                  agent={agent}
                  canManage={canManage}
                  busy={busy}
                  onAutonomy={(level) => update.mutate(agent.key, { autonomyLevel: level })}
                  onRunNow={() => runNow.mutate(agent.key)}
                  onPause={(paused) => update.mutate(agent.key, { paused })}
                  onKill={() => confirmKill(agent)}
                  onSettings={() => setSettingsFor(agent.key)}
                />
              ))}
          </div>
        )}
      </QueryState>
      <AgentSettingsDrawer
        agent={selected}
        open={!!selected}
        canManage={canManage}
        saving={update.isPending}
        onClose={() => setSettingsFor(null)}
        onSave={async (patch) => {
          if (selected && (await update.mutate(selected.key, patch))) setSettingsFor(null);
        }}
      />
    </div>
  );
}
