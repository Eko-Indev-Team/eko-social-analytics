import { useState } from 'react';
import { PageHeader } from '@/components/layout/PageHeader';
import { DemoBadge } from '@/components/ui/Badge';
import { Select } from '@/components/ui/Controls';
import { EmptyState, QueryState } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { AgentsTabs } from '@/features/agents/agentMeta';
import { RunTimelineItem } from '@/features/agents/RunTimelineItem';
import { agentsService } from '@/services/agents';

/** Activity: the timeline of agent runs, each with a collapsible "Thinking trace" built from its context snapshot. */
export default function AgentsRunsPage() {
  const t = useT();
  useDocumentTitle(t('Agents activity'));
  const [agent, setAgent] = useState('');
  const agents = useQuery('agents:list', agentsService.list);
  const runs = useQuery(`agents:runs:${agent}`, () => agentsService.runs(agent || undefined));
  const titles = Object.fromEntries((agents.data ?? []).map((a) => [a.key, a.title]));

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Agents activity')}
        titleAddon={isDemoMode ? <DemoBadge /> : undefined}
        description={t('Every run: what the agent saw, what it proposed and what happened.')}
      />
      <AgentsTabs />
      <Select aria-label={t('Agent')} value={agent} onChange={(e) => setAgent(e.target.value)} className="w-auto h-8 text-xs">
        <option value="">{t('All agents')}</option>
        {(agents.data ?? []).map((a) => (
          <option key={a.key} value={a.key}>
            {t(a.title)}
          </option>
        ))}
      </Select>
      <QueryState query={runs} empty={<EmptyState icon="timeline" title={t('No runs yet')} description={t('Runs appear here after an agent runs on its schedule or with Run now.')} />}>
        {(items) => (
          <ol className="relative space-y-3 before:absolute before:left-3 before:top-2 before:bottom-2 before:w-px before:bg-border-strong">
            {items.map((run) => (
              <RunTimelineItem key={run.id} run={run} agentTitle={titles[run.agentKey] ?? run.agentKey} />
            ))}
          </ol>
        )}
      </QueryState>
    </div>
  );
}
