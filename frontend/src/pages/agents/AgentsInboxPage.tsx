import { useCallback, useEffect, useMemo, useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { DemoBadge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { SegmentedControl, Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { EmptyState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useMutation } from '@/hooks/useMutation';
import { invalidateQueries, useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import { AgentsTabs } from '@/features/agents/agentMeta';
import { InboxCard, type CardCommand } from '@/features/agents/InboxCard';
import { KIND_GROUPS, kindInfo, lookOf, type KindGroup } from '@/features/agents/inbox/look';
import { agentsService } from '@/services/agents';
import type { Permission } from '@/types/auth';
import type { AgentAction, AgentRisk } from '@/types/agents';

type Filter = 'proposed' | 'done' | 'rejected,expired,undone,failed' | 'all';

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'proposed', label: msg('Waiting for you') },
  { value: 'done', label: msg('Done') },
  { value: 'rejected,expired,undone,failed', label: msg('Rejected or closed') },
  { value: 'all', label: msg('All') },
];
const RISKS: { value: '' | AgentRisk; label: string }[] = [
  { value: '', label: msg('Any risk') },
  { value: 'high', label: msg('High risk') },
  { value: 'medium', label: msg('Medium risk') },
  { value: 'low', label: msg('Low risk') },
];
const SHORTCUTS: [string, string][] = [
  ['J / K', msg('Next / previous item')],
  ['A', msg('Approve (with your edits, if any)')],
  ['E', msg('Edit the text')],
  ['R', msg('Reject with a reason')],
  ['X', msg('Select for bulk')],
  ['Esc', msg('Cancel / leave the text box')],
  ['?', msg('Show these shortcuts')],
];
const DAY = 24 * 3600_000;

/** Accent stripe class → DISHA gradient of the card (gradient card look). */
const ACCENT_GRAD: Record<string, string> = {
  'bg-gold': 'grad-amber',
  'bg-amber-400': 'grad-orange',
  'bg-emerald-400': 'grad-emerald',
  'bg-rose-400': 'grad-crimson',
  'bg-red-400': 'grad-crimson',
  'bg-sky-400': 'grad-blue',
  'bg-violet-400': 'grad-violet',
};

function Kpi({ icon, label, value, hint, accent, onClick, active }: { icon: string; label: string; value: number; hint?: string; accent: string; onClick?: () => void; active?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'relative text-left card3d on-grad p-4 flex flex-col gap-2 min-w-0 transition-transform hover:-translate-y-1',
        ACCENT_GRAD[accent] ?? 'grad-teal',
        active && 'ring-2 ring-[#f6a81a] ring-offset-2 ring-offset-[var(--app-bg)]',
      )}
    >
      <span className="flex items-center justify-between gap-2">
        <span className="font-bold text-[0.9375rem] leading-tight min-w-0">{label}</span>
        <span aria-hidden className="grad-icon grad-icon-gold !w-9 !h-9">
          <Icon name={icon} className="text-[1.2rem] text-[#2a1700]" />
        </span>
      </span>
      <span className="block font-heading text-[2rem] leading-none font-extrabold text-white tnum">{value}</span>
      {hint && <span className="block text-[0.6875rem] text-text-secondary">{hint}</span>}
    </button>
  );
}

/**
 * Approval inbox: everything the agents want to do, with what will happen and why. Counts across all items, filters
 * by status, agent, type, risk and text, bulk approve / reject, keyboard shortcuts (J K A E R X ?), and history for
 * decided items. Approval rules are unchanged: each card can be decided only by someone with the action's permission.
 */
export default function AgentsInboxPage() {
  const t = useT();
  useDocumentTitle(t('Agents inbox'));
  const toast = useToast();
  const { can } = useAuth();
  const canWrite = can('write');
  const canDecideOn = useCallback((a: AgentAction) => canWrite && can(a.permission as Permission), [canWrite, can]);
  const [filter, setFilter] = useState<Filter>('proposed');
  const [agent, setAgent] = useState('');
  const [group, setGroup] = useState<'' | KindGroup>('');
  const [risk, setRisk] = useState<'' | AgentRisk>('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [focusId, setFocusId] = useState<string | null>(null);
  const [command, setCommand] = useState<CardCommand | null>(null);
  const [help, setHelp] = useState(false);
  const [bulkRejecting, setBulkRejecting] = useState(false);
  const [bulkReason, setBulkReason] = useState('');
  const [bulkBusy, setBulkBusy] = useState(false);
  const agents = useQuery('agents:list', agentsService.list);
  const all = useQuery('agents:inbox:all:', () => agentsService.inbox('all'));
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
  const busy = bulkBusy || approve.isPending || modify.isPending || reject.isPending || undo.isPending;

  // Counts over everything (the newest items the server returns), independent of the filters.
  const stats = useMemo(() => {
    const items = all.data ?? [];
    const now = Date.now();
    const waiting = items.filter((a) => a.status === 'proposed');
    return {
      waiting: waiting.length,
      highRisk: waiting.filter((a) => a.risk === 'high' || a.risk === 'medium').length,
      expiring: waiting.filter((a) => a.expiresAt && new Date(a.expiresAt).getTime() - now < DAY).length,
      done7d: items.filter((a) => a.status === 'done' && now - new Date(a.executedAt ?? a.decidedAt ?? a.createdAt ?? 0).getTime() < 7 * DAY).length,
      byAgent: waiting.reduce<Record<string, number>>((m, a) => ({ ...m, [a.agentKey]: (m[a.agentKey] ?? 0) + 1 }), {}),
      byGroup: waiting.reduce<Record<string, number>>((m, a) => ({ ...m, [kindInfo(a.kind).group]: (m[kindInfo(a.kind).group] ?? 0) + 1 }), {}),
    };
  }, [all.data]);

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (inbox.data ?? []).filter(
      (a) =>
        (!group || kindInfo(a.kind).group === group) &&
        (!risk || a.risk === risk) &&
        (!q || `${a.agentTitle} ${a.kind} ${a.rationale} ${JSON.stringify(a.finalPayload ?? a.payload)}`.toLowerCase().includes(q)),
    );
  }, [inbox.data, group, risk, search]);
  const selectable = visible.filter((a) => a.status === 'proposed' && !a.suggestionOnly && canDecideOn(a));
  const chosen = selectable.filter((a) => selected.has(a.id));

  // Keep the focus and the selection on items that are still shown.
  useEffect(() => {
    setSelected((s) => new Set([...s].filter((id) => visible.some((a) => a.id === id))));
    if (focusId && !visible.some((a) => a.id === focusId)) setFocusId(visible[0]?.id ?? null);
  }, [visible, focusId]);

  const toggle = (id: string) => setSelected((s) => (s.has(id) ? new Set([...s].filter((x) => x !== id)) : new Set([...s, id])));

  const runBulk = async (kind: 'approve' | 'reject') => {
    setBulkBusy(true);
    let ok = 0;
    const failed: string[] = [];
    for (const a of chosen) {
      try {
        if (kind === 'approve') await agentsService.approve(a.id);
        else await agentsService.reject(a.id, bulkReason.trim());
        ok += 1;
      } catch (e) {
        failed.push(e instanceof Error ? e.message : String(e));
      }
    }
    invalidateQueries('agents:');
    invalidateQueries('activity');
    setSelected(new Set());
    setBulkRejecting(false);
    setBulkReason('');
    setBulkBusy(false);
    toast({
      tone: failed.length ? 'error' : tone,
      title: kind === 'approve' ? t('{count} approved', { count: ok }) : t('{count} rejected', { count: ok }),
      description: failed.length ? t('{count} could not be done: {error}', { count: failed.length, error: failed[0] }) : undefined,
    });
  };

  // Keyboard shortcuts, ignored while typing (except Esc, which leaves the text box).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      const typing = !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable);
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (typing) {
        if (e.key === 'Escape') el?.blur();
        return;
      }
      const idx = visible.findIndex((a) => a.id === focusId);
      const send = (type: CardCommand['type']) => setCommand({ type, nonce: Date.now() + Math.random() });
      switch (e.key) {
        case 'j':
        case 'ArrowDown':
          if (!visible.length) return;
          e.preventDefault();
          setFocusId(visible[Math.min(idx + 1, visible.length - 1)].id);
          break;
        case 'k':
        case 'ArrowUp':
          if (!visible.length) return;
          e.preventDefault();
          setFocusId(visible[Math.max(idx - 1, 0)].id);
          break;
        case 'a':
          send('approve');
          break;
        case 'e':
          e.preventDefault();
          send('edit');
          break;
        case 'r':
          e.preventDefault();
          send('reject');
          break;
        case 'x':
          if (focusId && selectable.some((a) => a.id === focusId)) toggle(focusId);
          break;
        case '?':
          setHelp((v) => !v);
          break;
        case 'Escape':
          send('cancel');
          setHelp(false);
          break;
        default:
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [visible, focusId, selectable]);

  const filtersOn = !!(group || risk || search || agent);
  const clearFilters = () => {
    setGroup('');
    setRisk('');
    setSearch('');
    setAgent('');
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Agents inbox')}
        titleAddon={isDemoMode ? <DemoBadge /> : undefined}
        description={t('What the agents want to do, and why. Approve, edit before approving, or reject with a reason. Your edits teach the agents.')}
      />
      <AgentsTabs />

      {/* Hero: the NADIA navy band with the counts that matter */}
      <section
        className="relative overflow-hidden rounded-2xl p-5 sm:p-6 text-white shadow-card"
        style={{ background: 'linear-gradient(135deg, var(--eko-hero-from) 0%, var(--eko-hero-to) 100%)' }}
        data-testid="inbox-hero"
      >
        <div className="absolute -right-16 -top-16 h-56 w-56 rounded-full opacity-20 blur-2xl" style={{ background: '#f9ab10' }} aria-hidden="true" />
        <div className="relative flex flex-wrap items-center gap-4">
          <span className="h-12 w-12 rounded-2xl grid place-items-center" style={{ background: 'rgba(249,171,16,0.16)', color: '#f9ab10' }}>
            <Icon name="inbox" className="text-[1.6rem]" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="font-heading text-[1.375rem] leading-7 font-bold" style={{ color: '#ffffff' }}>
              {stats.waiting === 0 ? t('All clear') : t('{count} waiting for your decision', { count: stats.waiting })}
            </p>
            <p className="text-[0.8125rem]" style={{ color: '#b9cfd8' }}>
              {t('Nothing an agent proposes happens until someone approves it here.')}
            </p>
          </div>
          <button
            type="button"
            onClick={() => setHelp((v) => !v)}
            className="hidden sm:inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[0.75rem] font-semibold transition-colors"
            style={{ background: 'rgba(255,255,255,0.08)', color: '#e6f0f3' }}
          >
            <Icon name="keyboard" className="text-[1rem]" />
            {t('Shortcuts')}
            <kbd className="ml-1 rounded px-1.5 font-mono-code" style={{ background: 'rgba(255,255,255,0.14)' }}>
              ?
            </kbd>
          </button>
        </div>
        {Object.keys(stats.byAgent).length > 0 && (
          <div className="relative mt-4 hidden sm:flex flex-wrap gap-2">
            {Object.entries(stats.byAgent)
              .sort((a, b) => b[1] - a[1])
              .map(([key, n]) => {
                const title = (agents.data ?? []).find((a) => a.key === key)?.title ?? key;
                const look = lookOf(key);
                const on = agent === key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setAgent(on ? '' : key)}
                    className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[0.75rem] font-semibold transition-all"
                    style={{ background: on ? '#f9ab10' : 'rgba(255,255,255,0.08)', color: on ? '#0c2531' : '#e6f0f3' }}
                    aria-pressed={on}
                  >
                    <Icon name={look.icon} className="text-[0.95rem]" />
                    {t(title)}
                    <span className="tnum opacity-80">{n}</span>
                  </button>
                );
              })}
          </div>
        )}
      </section>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3" data-testid="inbox-kpis">
        <Kpi icon="pending_actions" label={t('Waiting')} value={stats.waiting} accent="bg-gold" onClick={() => setFilter('proposed')} active={filter === 'proposed' && !risk} />
        <Kpi
          icon="warning"
          label={t('Medium or high risk')}
          value={stats.highRisk}
          hint={t('Look at these first')}
          accent="bg-rose-400"
          onClick={() => {
            setFilter('proposed');
            setRisk(risk === 'medium' ? '' : 'medium');
          }}
          active={risk === 'medium'}
        />
        <Kpi icon="hourglass_bottom" label={t('Expire within 24 h')} value={stats.expiring} hint={t('Closed automatically if nobody decides')} accent="bg-amber-400" />
        <Kpi icon="task_alt" label={t('Done in 7 days')} value={stats.done7d} accent="bg-emerald-400" onClick={() => setFilter('done')} active={filter === 'done'} />
      </div>

      {/* Filters */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900 shadow-card p-3 sm:p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <SegmentedControl ariaLabel={t('Status')} options={FILTERS.map((f) => ({ value: f.value, label: t(f.label) }))} value={filter} onChange={setFilter} />
          <Select aria-label={t('Agent')} value={agent} onChange={(e) => setAgent(e.target.value)} className="w-auto h-8 text-xs">
            <option value="">{t('All agents')}</option>
            {(agents.data ?? []).map((a) => (
              <option key={a.key} value={a.key}>
                {t(a.title)}
                {stats.byAgent[a.key] ? ` (${stats.byAgent[a.key]})` : ''}
              </option>
            ))}
          </Select>
          <Select aria-label={t('Risk')} value={risk} onChange={(e) => setRisk(e.target.value as '' | AgentRisk)} className="w-auto h-8 text-xs">
            {RISKS.map((r) => (
              <option key={r.value} value={r.value}>
                {t(r.label)}
              </option>
            ))}
          </Select>
          <div className="relative flex-1 min-w-[180px]">
            <Icon name="search" className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[1rem] text-text-tertiary pointer-events-none" />
            <TextInput aria-label={t('Search the inbox')} placeholder={t('Search text, agent or reason…')} value={search} onChange={(e) => setSearch(e.target.value)} className="h-8 pl-8 text-xs" />
          </div>
          {filtersOn && (
            <Button size="xs" variant="ghost" icon="filter_alt_off" onClick={clearFilters}>
              {t('Clear filters')}
            </Button>
          )}
        </div>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label={t('Type')}>
          {[{ value: '' as const, label: msg('All types'), icon: 'apps' }, ...KIND_GROUPS].map((g) => {
            const on = group === g.value;
            const n = g.value ? stats.byGroup[g.value] ?? 0 : stats.waiting;
            return (
              <button
                key={g.value || 'all'}
                type="button"
                aria-pressed={on}
                onClick={() => setGroup(g.value)}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[0.75rem] font-semibold transition-colors',
                  on ? 'border-gold bg-amber-900/40 text-text-primary' : 'border-slate-800 text-text-secondary hover:border-slate-700 hover:text-text-primary',
                )}
              >
                <Icon name={g.icon} className="text-[0.95rem]" />
                {t(g.label)}
                {n > 0 && <span className="rounded-full bg-slate-800 px-1.5 tnum text-[0.6875rem]">{n}</span>}
              </button>
            );
          })}
        </div>
      </div>

      {help && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900 shadow-card p-4" role="dialog" aria-label={t('Keyboard shortcuts')}>
          <div className="flex items-center justify-between mb-2">
            <p className="font-heading text-label-lg font-semibold text-text-primary">{t('Keyboard shortcuts')}</p>
            <Button size="xs" variant="ghost" icon="close" onClick={() => setHelp(false)}>
              {t('Close')}
            </Button>
          </div>
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1.5">
            {SHORTCUTS.map(([k, label]) => (
              <div key={k} className="flex items-center gap-3 text-body-sm">
                <dt>
                  <kbd className="inline-block min-w-[3rem] text-center rounded border border-slate-700 bg-slate-800 px-1.5 font-mono-code text-[0.75rem] text-text-primary">{k}</kbd>
                </dt>
                <dd className="text-text-secondary">{t(label)}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}

      {/* Bulk bar */}
      {selectable.length > 1 && (
        <div className="sticky top-2 z-10 flex flex-wrap items-center gap-2 rounded-2xl border border-slate-800 bg-slate-900 shadow-card px-4 py-2.5" data-testid="bulk-bar">
          <label className="inline-flex items-center gap-2 text-label-md text-text-secondary cursor-pointer">
            <input
              type="checkbox"
              className="h-4 w-4 accent-amber-500"
              aria-label={t('Select all')}
              checked={chosen.length > 0 && chosen.length === selectable.length}
              onChange={(e) => setSelected(e.target.checked ? new Set(selectable.map((a) => a.id)) : new Set())}
            />
            {chosen.length ? t('{count} selected', { count: chosen.length }) : t('Select all ({count})', { count: selectable.length })}
          </label>
          {chosen.length > 0 &&
            (bulkRejecting ? (
              <>
                <TextInput
                  aria-label={t('Reason for rejecting the selected items')}
                  placeholder={t('Reason (optional)')}
                  value={bulkReason}
                  onChange={(e) => setBulkReason(e.target.value)}
                  className="h-8 text-xs flex-1 min-w-[180px]"
                />
                <Button size="sm" variant="danger" icon="block" disabled={busy} onClick={() => void runBulk('reject')}>
                  {t('Reject {count}', { count: chosen.length })}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setBulkRejecting(false)}>
                  {t('Cancel')}
                </Button>
              </>
            ) : (
              <>
                <Button size="sm" variant="primary" icon="done_all" disabled={busy} onClick={() => void runBulk('approve')}>
                  {t('Approve selected ({count})', { count: chosen.length })}
                </Button>
                <Button size="sm" variant="ghost" icon="block" disabled={busy} onClick={() => setBulkRejecting(true)}>
                  {t('Reject selected')}
                </Button>
              </>
            ))}
          <span className="ml-auto hidden md:inline text-[0.6875rem] text-text-tertiary">{t('Each item is approved as drafted; edit an item on its own card first if needed.')}</span>
        </div>
      )}

      <QueryState
        query={inbox}
        loading={
          <div className="space-y-4" role="status" aria-label={t('Loading')}>
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-48 rounded-2xl" />
            ))}
          </div>
        }
        empty={
          <EmptyState
            icon={filter === 'proposed' ? 'mark_email_read' : 'inbox'}
            title={filter === 'proposed' ? t('Nothing waiting for you') : t('No actions here')}
            description={
              filter === 'proposed'
                ? t('Inbox zero. When an agent proposes something, it appears here with what will happen, the reasons and the data it used.')
                : undefined
            }
          />
        }
      >
        {() =>
          visible.length === 0 ? (
            <EmptyState
              icon="filter_alt_off"
              title={t('Nothing matches these filters')}
              description={t('{count} item(s) are hidden by the type, risk or search filter.', { count: (inbox.data ?? []).length })}
              action={
                <Button size="sm" icon="filter_alt_off" onClick={clearFilters}>
                  {t('Clear filters')}
                </Button>
              }
            />
          ) : (
            <div className="space-y-4">
              {visible.map((action) => (
                <InboxCard
                  key={`${action.id}:${action.status}`}
                  action={action}
                  canDecide={canDecideOn(action)}
                  busy={busy}
                  selected={selected.has(action.id)}
                  onToggleSelect={selectable.length > 1 && selectable.some((a) => a.id === action.id) ? () => toggle(action.id) : undefined}
                  focused={focusId === action.id}
                  onFocus={() => setFocusId(action.id)}
                  command={focusId === action.id ? command : null}
                  onApprove={() => approve.mutate(action.id)}
                  onModify={(payload) => modify.mutate(action.id, payload)}
                  onReject={(reason) => reject.mutate(action.id, reason)}
                  onUndo={() => undo.mutate(action.id)}
                />
              ))}
            </div>
          )
        }
      </QueryState>
    </div>
  );
}
