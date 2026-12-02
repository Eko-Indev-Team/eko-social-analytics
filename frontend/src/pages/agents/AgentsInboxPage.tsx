import { useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { DemoBadge } from '@/components/ui/Badge';
import { SegmentedControl, Select } from '@/components/ui/Controls';
import { EmptyState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { AgentsTabs } from '@/features/agents/agentMeta';
import { InboxCard } from '@/features/agents/InboxCard';
import { agentsService } from '@/services/agents';

type Filter = 'proposed' | 'done' | 'rejected,expired,undone,failed' | 'all';

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'proposed', label: msg('Waiting for you') },
  { value: 'done', label: msg('Done') },
  { value: 'rejected,expired,undone,failed', label: msg('Rejected or closed') },
  { value: 'all', label: msg('All') },
];

/** Approval inbox: proposed actions with the "why", confidence and risk, an inline editor and the decision buttons. */
export default function AgentsInboxPage() {
  const t = useT();
  useDocumentTitle(t('Agents inbox'));
  const toast = useToast();
  const { can } = useAuth();
  const canDecide = can('write');
  const [filter, setFilter] = useState<Filter>('proposed');
  const [agent, setAgent] = useState('');
  const agents = useQuery('agents:list', agentsService.list);
  const inbox = useQuery(`agents:inbox:${filter}:${agent}`, () => agentsService.inbox(filter, agent || undefined));

  const tone = isDemoMode ? ('demo' as const) : ('success' as const);
  const opts = { invalidate: ['agents:'] };
  const approve = useMutation((id: string) => agentsService.approve(id), { ...opts, onSuccess: () => toast({ tone, title: t('Approved and done') }) });
  const modify = useMutation((id: string, payload: Record<string, string>) => agentsService.modify(id, payload), {
    ...opts,
    onSuccess: () => toast({ tone, title: t('Edited and approved'), description: t('Your edit is recorded so the agent can learn from it.') }),
  });
  const reject = useMutation((id: string, reason: string) => agentsService.reject(id, reason), { ...opts, onSuccess: () => toast({ tone, title: t('Rejected') }) });
  const undo = useMutation((id: string) => agentsService.undo(id), { ...opts, onSuccess: () => toast({ tone, title: t('Undone') }) });
  const busy = approve.isPending || modify.isPending || reject.isPending || undo.isPending;

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Agents inbox')}
        titleAddon={isDemoMode ? <DemoBadge /> : undefined}
        description={t('What the agents want to do, and why. Approve, edit before approving, or reject with a reason. Your edits teach the agents.')}
      />
      <AgentsTabs />
      <div className="flex flex-wrap items-center gap-3">
        <SegmentedControl ariaLabel={t('Status')} options={FILTERS.map((f) => ({ value: f.value, label: t(f.label) }))} value={filter} onChange={setFilter} />
        <Select aria-label={t('Agent')} value={agent} onChange={(e) => setAgent(e.target.value)} className="w-auto h-8 text-xs">
          <option value="">{t('All agents')}</option>
          {(agents.data ?? []).map((a) => (
            <option key={a.key} value={a.key}>
              {t(a.title)}
            </option>
          ))}
        </Select>
      </div>
      <QueryState
        query={inbox}
        loading={
          <div className="space-y-3" role="status" aria-label={t('Loading')}>
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-40" />
            ))}
          </div>
        }
        empty={
          <EmptyState
            icon="inbox"
            title={filter === 'proposed' ? t('Nothing waiting for you') : t('No actions here')}
            description={filter === 'proposed' ? t('When an agent proposes something, it appears here with the reasons and the data it used.') : undefined}
          />
        }
      >
        {(items) => (
          <div className="space-y-3">
            {items.map((action) => (
              <InboxCard
                key={`${action.id}:${action.status}`}
                action={action}
                canDecide={canDecide}
                busy={busy}
                onApprove={() => approve.mutate(action.id)}
                onModify={(payload) => modify.mutate(action.id, payload)}
                onReject={(reason) => reject.mutate(action.id, reason)}
                onUndo={() => undo.mutate(action.id)}
              />
            ))}
          </div>
        )}
      </QueryState>
    </div>
  );
}
