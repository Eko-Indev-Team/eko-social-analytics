import { fromSource, mutateSource, NotFoundError } from '@/lib/api/source';
import { msg } from '@/i18n/I18nContext';
import { demoAgentActions, demoAgentRuns, demoAgents } from '@/data/agents';
import { demoKnowledge, demoKnowledgeProposals } from '@/data/agentsKnowledge';
import type {
  AgentEvalOverview,
  AgentAction,
  AgentEvalRun,
  AgentInfo,
  AgentKillResult,
  AgentKnowledge,
  AgentMetrics,
  AgentMetricsRow,
  AgentPatch,
  AgentRunDetail,
  AgentRunSummary,
  KnowledgeEntry,
  KnowledgeKind,
} from '@/types/agents';

/**
 * NADIA agents. Demo mode works on an in-memory copy of the clearly-labelled sample in `data/agents.ts` (decisions
 * persist for the session; nothing is sent anywhere). Api mode calls `/agents/*` and shows only real rows — an empty
 * inbox is an empty inbox.
 */

const agents: AgentInfo[] = structuredClone(demoAgents);
const actions: AgentAction[] = structuredClone(demoAgentActions);
const runs: AgentRunDetail[] = structuredClone(demoAgentRuns);
const knowledge: KnowledgeEntry[] = structuredClone(demoKnowledge);
const kbProposals: AgentAction[] = structuredClone(demoKnowledgeProposals);
const DEMO_MEMBER = 'usr-mansi';
const DEMO_MEMBER_NAME = 'Mansi Kanchan';
let nextId = 100;

const summary = ({ contextSnapshot: _s, actions: _a, ...rest }: AgentRunDetail): AgentRunSummary => rest;

function findAgent(key: string) {
  const agent = agents.find((a) => a.key === key);
  if (!agent) throw new NotFoundError('Agent', key);
  return agent;
}

/** The agent's knowledge as `GET /agents/{key}/knowledge` returns it (active entries in seed order, every version). */
function demoKnowledgeOf(key: string): AgentKnowledge {
  findAgent(key);
  const own = knowledge.filter((e) => e.agentKey === key);
  const order = new Map<string, number>();
  own.forEach((e) => !order.has(e.key) && order.set(e.key, order.size));
  const history = [...own].sort((a, b) => a.key.localeCompare(b.key) || b.version - a.version);
  const entries = own.filter((e) => e.status === 'active').sort((a, b) => (order.get(a.key) ?? 0) - (order.get(b.key) ?? 0));
  return { agentKey: key, entries, history, pending: kbProposals.filter((a) => a.agentKey === key && a.status === 'proposed'), canEdit: true };
}

function ownEntry(key: string, id: string) {
  const found = knowledge.find((e) => e.id === id && e.agentKey === key); // another agent's entry is not reachable
  if (!found) throw new NotFoundError('Knowledge entry', id);
  return found;
}

function findAction(id: string) {
  const action = actions.find((a) => a.id === id);
  if (!action) throw new NotFoundError('Agent action', id);
  return action;
}

function requireOpen(action: AgentAction) {
  if (action.status !== 'proposed') throw new Error(msg('This action was already decided.'));
}

/** Character edit distance (same rule as the server's feedback metric). */
export function editDistance(a: string, b: string): number {
  if (a === b) return 0;
  let previous = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const current = [i];
    for (let j = 1; j <= b.length; j++) {
      current.push(Math.min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)));
    }
    previous = current;
  }
  return previous[b.length];
}

const demoFeedback: { agentKey: string; signal: 'accept' | 'modify' | 'reject' | 'undo' | 'copy'; distance: number | null; at: string }[] = [
  { agentKey: 'ops_watchdog', signal: 'accept', distance: 0, at: new Date(Date.now() - 80 * 60_000).toISOString() },
  { agentKey: 'ops_watchdog', signal: 'reject', distance: null, at: new Date(Date.now() - 240 * 60_000).toISOString() },
];

function execute(action: AgentAction) {
  action.status = 'done';
  action.executedAt = new Date().toISOString();
  action.result = { notificationId: `ntf_agent_demo${nextId++}`, emailsQueued: 0, emailSkipped: 'demo' };
  action.canUndo = true;
}

function decide(action: AgentAction, status: AgentAction['status']) {
  action.status = status;
  action.decidedBy = DEMO_MEMBER;
  action.decidedAt = new Date().toISOString();
}

function rate(n: number, d: number) {
  return d ? Math.round((n / d) * 1000) / 1000 : null;
}

function demoMetricsRow(key: string): AgentMetricsRow {
  const own = actions.filter((a) => a.agentKey === key);
  const fb = demoFeedback.filter((f) => f.agentKey === key);
  const by = (s: AgentAction['status']) => own.filter((a) => a.status === s).length;
  const accepted = fb.filter((f) => f.signal === 'accept').length;
  const modified = fb.filter((f) => f.signal === 'modify').length;
  const rejected = fb.filter((f) => f.signal === 'reject').length;
  const edits = fb.filter((f) => f.signal === 'modify' && f.distance !== null).map((f) => f.distance as number);
  const executed = by('done') + by('failed') + by('undone');
  return {
    proposed: own.length,
    accepted,
    modified,
    rejected,
    undone: fb.filter((f) => f.signal === 'undo').length,
    done: by('done'),
    failed: by('failed'),
    pending: by('proposed'),
    acceptanceRate: rate(accepted + modified, accepted + modified + rejected),
    completionRate: rate(by('done'), executed),
    medianMinutesToDecide: own.some((a) => a.decidedAt) ? 15 : null,
    avgEditDistance: edits.length ? Math.round((edits.reduce((s, d) => s + d, 0) / edits.length) * 10) / 10 : null,
  };
}

function demoMetrics(days: number): AgentMetrics {
  const keys = [...new Set(actions.map((a) => a.agentKey))];
  const rows = keys.map((key) => ({ key, title: findAgent(key).title, ...demoMetricsRow(key) }));
  const sum = (k: keyof AgentMetricsRow) => rows.reduce((s, r) => s + ((r[k] as number | null | undefined) ?? 0), 0);
  const decided = sum('accepted') + sum('modified') + sum('rejected');
  const executed = sum('done') + sum('failed') + sum('undone');
  const edits = demoFeedback.filter((f) => f.signal !== 'reject' && f.signal !== 'undo' && f.distance !== null);
  const byDay = new Map<string, number[]>();
  for (const f of edits) byDay.set(f.at.slice(0, 10), [...(byDay.get(f.at.slice(0, 10)) ?? []), f.distance as number]);
  return {
    days,
    generatedAt: new Date().toISOString(),
    totals: {
      proposed: sum('proposed'),
      accepted: sum('accepted'),
      modified: sum('modified'),
      rejected: sum('rejected'),
      done: sum('done'),
      failed: sum('failed'),
      undone: sum('undone'),
      pending: sum('pending'),
      acceptanceRate: rate(sum('accepted') + sum('modified'), decided),
      completionRate: rate(sum('done'), executed),
      avgEditDistance: edits.length ? Math.round((edits.reduce((s, f) => s + (f.distance as number), 0) / edits.length) * 10) / 10 : null,
      medianMinutesToDecide: decided ? 15 : null,
      timeSavedMinutesEstimate: sum('done') * 10,
    },
    editDistanceTrend: [...byDay.entries()].map(([date, ds]) => ({ date, avgEditDistance: ds.reduce((s, d) => s + d, 0) / ds.length, decisions: ds.length })),
    agents: rows,
    lastEval: demoEval,
    // Demo mode never calls AI: the usage card shows AI as not configured.
    ai: {
      provider: null, model: null, configured: false, callsToday: 0, callsThisHour: 0, cacheHitsToday: 0, dailyLimit: 200, hourlyLimit: 20,
      inputTokensToday: 0, outputTokensToday: 0, equivalentCostUsdToday: 0, agents: [],
    },
  };
}

/** Agents with an AI fallback (backend ``ai_capable``); in demo mode AI is never configured, so it is shown as off. */
const AI_CAPABLE = new Set(['engagement_responder', 'lead_followup', 'compliance_guard', 'content_scheduler', 'creative_studio', 'ops_watchdog']);
const demoAi = (key: string) => ({
  capable: AI_CAPABLE.has(key), enabled: false, configured: false, model: null, callsToday: 0, cacheHitsToday: 0, dailyLimit: AI_CAPABLE.has(key) ? 20 : 0,
});

let demoEval: AgentEvalRun | null = null;

export const agentsService = {
  list: () =>
    fromSource<AgentInfo[]>(() => agents.map((a) => ({ ...a, ai: a.ai ?? demoAi(a.key), metrics7d: { ...a.metrics7d, ...demoMetricsRow(a.key) } })), '/agents'),

  inbox: (status = 'proposed', agent?: string) => {
    const params = new URLSearchParams({ status });
    if (agent) params.set('agent', agent);
    return fromSource<AgentAction[]>(
      () =>
        actions
          .filter((a) => (status === 'all' || status.split(',').includes(a.status)) && (!agent || a.agentKey === agent))
          .sort((a, b) => (b.createdAt ?? '').localeCompare(a.createdAt ?? '')),
      `/agents/actions?${params.toString()}`,
    );
  },

  runs: (agentKey?: string) =>
    fromSource<AgentRunSummary[]>(
      () => runs.filter((r) => !agentKey || r.agentKey === agentKey).map(summary),
      agentKey ? `/agents/${encodeURIComponent(agentKey)}/runs` : '/agents/runs',
    ),

  run: (id: string) =>
    fromSource<AgentRunDetail>(() => {
      const found = runs.find((r) => r.id === id);
      if (!found) throw new NotFoundError('Agent run', id);
      return { ...found, actions: actions.filter((a) => a.runId === id) };
    }, `/agents/runs/${encodeURIComponent(id)}`),

  metrics: (days = 30) => fromSource<AgentMetrics>(() => demoMetrics(days), `/agents/metrics?days=${days}`),

  approve: (id: string) =>
    mutateSource<AgentAction>(
      () => {
        const action = findAction(id);
        requireOpen(action);
        if (action.suggestionOnly) throw new Error(msg('This agent only suggests (L0); its actions cannot be executed.'));
        decide(action, 'approved');
        demoFeedback.push({ agentKey: action.agentKey, signal: 'accept', distance: 0, at: new Date().toISOString() });
        execute(action);
        return action;
      },
      { method: 'post', path: `/agents/actions/${encodeURIComponent(id)}/approve` },
    ),

  modify: (id: string, payload: Record<string, unknown>) =>
    mutateSource<AgentAction>(
      () => {
        const action = findAction(id);
        requireOpen(action);
        const text = (p: Record<string, unknown>) => action.editableFields.map((f) => String(p[f] ?? '')).join('\n');
        const final = { ...action.payload, ...Object.fromEntries(action.editableFields.filter((f) => f in payload).map((f) => [f, payload[f]])) };
        const distance = editDistance(text(action.payload), text(final));
        action.finalPayload = final;
        decide(action, 'modified');
        demoFeedback.push({ agentKey: action.agentKey, signal: distance ? 'modify' : 'accept', distance, at: new Date().toISOString() });
        execute(action);
        return action;
      },
      { method: 'post', path: `/agents/actions/${encodeURIComponent(id)}/modify`, body: { payload } },
    ),

  reject: (id: string, reason?: string) =>
    mutateSource<AgentAction>(
      () => {
        const action = findAction(id);
        requireOpen(action);
        decide(action, 'rejected');
        action.result = reason ? { reason } : null;
        demoFeedback.push({ agentKey: action.agentKey, signal: 'reject', distance: null, at: new Date().toISOString() });
        return action;
      },
      { method: 'post', path: `/agents/actions/${encodeURIComponent(id)}/reject`, body: { reason: reason || null } },
    ),

  undo: (id: string) =>
    mutateSource<AgentAction>(
      () => {
        const action = findAction(id);
        if (action.status !== 'done' || !action.canUndo) throw new Error(msg('Only done actions can be undone.'));
        action.status = 'undone';
        action.canUndo = false;
        action.result = { ...(action.result ?? {}), undo: { notificationRemoved: true } };
        demoFeedback.push({ agentKey: action.agentKey, signal: 'undo', distance: null, at: new Date().toISOString() });
        return action;
      },
      { method: 'post', path: `/agents/actions/${encodeURIComponent(id)}/undo` },
    ),

  /** X-6: implicit feedback, a person copied the proposed text (204; needs `read`). Demo mode records it locally. */
  copySignal: (id: string) =>
    mutateSource<void>(
      () => {
        const action = findAction(id);
        demoFeedback.push({ agentKey: action.agentKey, signal: 'copy', distance: null, at: new Date().toISOString() });
      },
      { method: 'post', path: `/agents/actions/${encodeURIComponent(id)}/copy` },
    ),

  /** X-6: the evaluation cases (built-in golden set + workspace cases) and the 20 most recent evaluation runs. */
  evalResults: () => fromSource<AgentEvalOverview>(() => ({ cases: [], runs: demoEval ? [demoEval] : [] }), '/agents/eval'),

  update: (key: string, patch: AgentPatch) =>
    mutateSource<AgentInfo>(
      () => {
        const agent = findAgent(key);
        if (patch.enabled && !agent.implemented) throw new Error(msg('This agent is not built yet and cannot be enabled.'));
        if (patch.enabled !== undefined) {
          agent.enabled = patch.enabled;
          if (patch.enabled) agent.pausedReason = null;
        }
        if (patch.autonomyLevel !== undefined) agent.autonomyLevel = patch.autonomyLevel;
        if (patch.limits) {
          agent.limitOverrides = { ...agent.limitOverrides, ...patch.limits };
          agent.limits = { ...agent.limits, ...patch.limits };
        }
        if (patch.schedule !== undefined) agent.schedule = patch.schedule;
        if (patch.settings) agent.settings = { ...agent.settings, ...patch.settings };
        if (patch.paused !== undefined) agent.pausedReason = patch.paused ? patch.pausedReason ?? msg('Paused by you') : null;
        agent.status = !agent.implemented ? 'not_implemented' : !agent.enabled ? 'disabled' : agent.pausedReason ? 'paused' : 'active';
        return agent;
      },
      { method: 'patch', path: `/agents/${encodeURIComponent(key)}`, body: patch },
    ),

  runNow: (key: string) =>
    mutateSource<AgentRunSummary>(
      () => {
        const agent = findAgent(key);
        const at = new Date().toISOString();
        const status: AgentRunSummary['status'] = !agent.enabled || agent.pausedReason ? 'cancelled' : agent.implemented ? 'succeeded' : 'skipped_not_configured';
        const created: AgentRunDetail = {
          id: `agr_demo_${nextId++}`,
          agentKey: key,
          trigger: 'manual',
          eventRef: null,
          status,
          queuedAt: at,
          startedAt: at,
          finishedAt: at,
          counts: status === 'succeeded' ? { planned: 0, proposed: 0, autoExecuted: 0, deduplicated: 0, overLimit: 0, failed: 0 } : {},
          error: status === 'cancelled' ? (agent.enabled ? 'agent_paused' : 'agent_disabled') : status === 'skipped_not_configured' ? 'not_implemented_yet' : null,
          aiInputTokens: null,
          aiOutputTokens: null,
          aiCostUsd: null,
          requestedBy: DEMO_MEMBER,
          contextSnapshot: { observedAt: at, notes: [msg('Sample run: nothing new since the last check.')] },
          actions: [],
        };
        runs.unshift(created);
        if (status === 'succeeded') {
          agent.lastRunAt = at;
          agent.lastRun = summary(created);
        }
        return summary(created);
      },
      { method: 'post', path: `/agents/${encodeURIComponent(key)}/run` },
    ),

  kill: (key: string) =>
    mutateSource<AgentKillResult>(
      () => {
        const agent = findAgent(key);
        agent.enabled = false;
        agent.status = agent.implemented ? 'disabled' : 'not_implemented';
        agent.pausedReason = msg('Stopped with the kill switch');
        let cancelledActions = 0;
        for (const a of actions) {
          if (a.agentKey === key && ['proposed', 'approved', 'modified'].includes(a.status)) {
            a.status = 'expired';
            a.result = { cancelled: 'kill_switch' };
            cancelledActions++;
          }
        }
        return { agent, cancelledRuns: 0, cancelledActions };
      },
      { method: 'post', path: `/agents/${encodeURIComponent(key)}/kill` },
    ),

  /** The agent's own knowledge base: active entries, version history and its pending proposals. */
  knowledge: (key: string) => fromSource<AgentKnowledge>(() => demoKnowledgeOf(key), `/agents/${encodeURIComponent(key)}/knowledge`),

  /** A person's edit: a new active version (source manual, approved by them); the old version is kept as history. */
  editKnowledge: (key: string, entry: { key: string; body: Record<string, unknown>; kind?: KnowledgeKind; note?: string }) =>
    mutateSource<AgentKnowledge>(
      () => {
        const versions = knowledge.filter((e) => e.agentKey === key && e.key === entry.key);
        const current = versions.find((e) => e.status === 'active');
        const kind = entry.kind ?? current?.kind ?? versions[0]?.kind;
        if (!kind) throw new Error(msg('A new entry needs a kind.'));
        if (current) current.status = 'retired';
        const at = new Date().toISOString();
        knowledge.push({
          id: `akb_demo_${nextId++}`, agentKey: key, kind, key: entry.key, body: entry.body, status: 'active', source: 'manual',
          version: Math.max(0, ...versions.map((e) => e.version)) + 1, note: entry.note || null, actionId: null,
          createdBy: DEMO_MEMBER, createdByName: DEMO_MEMBER_NAME, approvedBy: DEMO_MEMBER, approvedByName: DEMO_MEMBER_NAME,
          approvedAt: at, createdAt: at, updatedAt: at,
        });
        return demoKnowledgeOf(key);
      },
      { method: 'post', path: `/agents/${encodeURIComponent(key)}/knowledge`, body: entry },
    ),

  /** Retire the active version: the agent falls back to its built-in default for that key. */
  retireKnowledge: (key: string, id: string) =>
    mutateSource<AgentKnowledge>(
      () => {
        const entry = ownEntry(key, id);
        if (entry.status !== 'active') throw new Error(msg('Only the active version can be retired.'));
        entry.status = 'retired';
        entry.updatedAt = new Date().toISOString();
        return demoKnowledgeOf(key);
      },
      { method: 'post', path: `/agents/${encodeURIComponent(key)}/knowledge/${encodeURIComponent(id)}/retire` },
    ),

  /** Make an earlier version the active one again. */
  restoreKnowledge: (key: string, id: string) =>
    mutateSource<AgentKnowledge>(
      () => {
        const entry = ownEntry(key, id);
        if (entry.status === 'active') throw new Error(msg('This version is already active.'));
        const at = new Date().toISOString();
        for (const e of knowledge) if (e.agentKey === key && e.key === entry.key && e.status === 'active') Object.assign(e, { status: 'retired', updatedAt: at });
        Object.assign(entry, { status: 'active', approvedBy: DEMO_MEMBER, approvedByName: DEMO_MEMBER_NAME, approvedAt: at, updatedAt: at });
        return demoKnowledgeOf(key);
      },
      { method: 'post', path: `/agents/${encodeURIComponent(key)}/knowledge/${encodeURIComponent(id)}/restore` },
    ),

  runEval: (agentKey?: string) =>
    mutateSource<AgentEvalRun>(
      () => {
        const names = ['no data raises nothing', 'expired Instagram token', 'failed Meta ads sync', 'spend spike over 1.5x the 7-day average', 'steady spend is not a spike'];
        demoEval = {
          id: `agev_demo_${nextId++}`,
          agentKey: agentKey ?? null,
          status: 'succeeded',
          provider: 'none',
          startedAt: new Date().toISOString(),
          finishedAt: new Date().toISOString(),
          total: names.length,
          passed: names.length,
          failed: 0,
          results: names.map((name) => ({ agentKey: 'ops_watchdog', name, builtIn: true, passed: true, problems: [], fingerprints: [] })),
        };
        return demoEval;
      },
      { method: 'post', path: '/agents/eval/run', body: agentKey ? { agentKey } : {} },
    ),
};
