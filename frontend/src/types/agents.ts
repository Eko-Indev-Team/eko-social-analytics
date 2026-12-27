/** NADIA agents (docs/AGENTS_PLAN.md, Phase 0) — mirrors the `/agents` API (backend `app/agents/service.py`). */

export type AgentStatus = 'active' | 'disabled' | 'paused' | 'not_configured' | 'not_implemented';
export type AutonomyLevel = 0 | 1 | 2 | 3;
export type AgentRunTrigger = 'schedule' | 'event' | 'manual';
export type AgentRunStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'skipped_not_configured' | 'cancelled';
export type AgentActionStatus = 'proposed' | 'approved' | 'modified' | 'rejected' | 'executing' | 'done' | 'failed' | 'undone' | 'expired';
export type AgentRisk = 'low' | 'medium' | 'high';

export interface AgentSource {
  key: string;
  label: string;
  ok: boolean;
  detail: string;
  /** Last successful sync of this source (ISO), when it has one. */
  freshAt: string | null;
  required: boolean;
}

export interface QuietHours {
  start: string;
  end: string;
}

export interface AgentLimits {
  max_actions_per_run?: number;
  daily_action_cap?: number;
  monthly_action_cap?: number;
  dedupe_hours?: number;
  action_ttl_hours?: number;
  quiet_hours?: QuietHours | null;
  [key: string]: number | QuietHours | null | undefined;
}

export interface AgentRunSummary {
  id: string;
  agentKey: string;
  trigger: AgentRunTrigger;
  eventRef: string | null;
  status: AgentRunStatus;
  queuedAt: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  counts: Record<string, number>;
  error: string | null;
  aiInputTokens: number | null;
  aiOutputTokens: number | null;
  aiCostUsd: number | null;
  requestedBy: string | null;
  alreadyRunning?: boolean;
}

export interface AgentEvidence {
  label: string;
  value: string | number | boolean | null;
  source?: string;
  /** On the "Knowledge used" row: the agent's own knowledge entries the decision was made from. */
  kb?: KnowledgeRef[];
}

/** One knowledge entry an agent read, as recorded on the run (`contextSnapshot.kb`) and on its actions. */
export interface KnowledgeRef {
  id: string;
  key: string;
  version: number;
}

export type KnowledgeKind = 'rule' | 'template' | 'faq' | 'playbook' | 'threshold' | 'example';
export type KnowledgeStatus = 'draft' | 'active' | 'retired';
export type KnowledgeSource = 'seed' | 'manual' | 'learned';

/** One version of one entry of an agent's own knowledge base (`agent_knowledge`). */
export interface KnowledgeEntry {
  id: string;
  agentKey: string;
  kind: KnowledgeKind;
  key: string;
  body: Record<string, unknown>;
  version: number;
  status: KnowledgeStatus;
  source: KnowledgeSource;
  note: string | null;
  actionId: string | null;
  createdBy: string | null;
  createdByName: string | null;
  approvedBy: string | null;
  approvedByName: string | null;
  approvedAt: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

/** `GET /agents/{key}/knowledge`. */
export interface AgentKnowledge {
  agentKey: string;
  entries: KnowledgeEntry[];
  history: KnowledgeEntry[];
  pending: AgentAction[];
  canEdit: boolean;
}

export interface AgentAction {
  id: string;
  runId: string | null;
  agentKey: string;
  agentTitle: string;
  kind: string;
  target: { type: string; id: string | null } | null;
  payload: Record<string, unknown>;
  finalPayload: Record<string, unknown> | null;
  rationale: string;
  evidence: AgentEvidence[];
  confidence: number | null;
  risk: AgentRisk;
  status: AgentActionStatus;
  requiresApproval: boolean;
  autonomyLevel: AutonomyLevel;
  suggestionOnly: boolean;
  fingerprint: string | null;
  decidedBy: string | null;
  decidedAt: string | null;
  result: Record<string, unknown> | null;
  canUndo: boolean;
  editableFields: string[];
  permission: string;
  createdAt: string | null;
  executedAt: string | null;
  expiresAt: string | null;
}

export interface AgentRunDetail extends AgentRunSummary {
  contextSnapshot: Record<string, unknown>;
  actions: AgentAction[];
}

export interface AgentMetricsRow {
  proposed?: number;
  accepted?: number;
  modified?: number;
  rejected?: number;
  undone?: number;
  done?: number;
  failed?: number;
  pending?: number;
  acceptanceRate?: number | null;
  completionRate?: number | null;
  medianMinutesToDecide?: number | null;
  avgEditDistance?: number | null;
}

/** AI fallback of one agent (only used when the agent's rules cannot handle a case). */
export interface AgentAiInfo {
  capable: boolean;
  enabled: boolean;
  /** The server has an AI provider (e.g. the Claude subscription through the CLI). */
  configured: boolean;
  model: string | null;
  callsToday: number;
  cacheHitsToday: number;
  dailyLimit: number;
}

export interface AgentInfo {
  key: string;
  title: string;
  description: string;
  implemented: boolean;
  status: AgentStatus;
  enabled: boolean;
  autonomyLevel: AutonomyLevel;
  limits: AgentLimits;
  limitOverrides: AgentLimits;
  schedule: string | null;
  triggerLabel: string;
  settings: Record<string, unknown>;
  pausedReason: string | null;
  lastRunAt: string | null;
  updatedBy: string | null;
  tools: string[];
  requiredSources: AgentSource[];
  optionalSources: AgentSource[];
  lastRun: AgentRunSummary | null;
  metrics7d: AgentMetricsRow & { runs: number };
  /** Missing on older servers. */
  ai?: AgentAiInfo;
  /** Meta permissions the agent's last run said it is waiting for (enabled agents only); null/missing when none. */
  waitingFor?: string[] | null;
}

export interface AgentPatch {
  enabled?: boolean;
  autonomyLevel?: AutonomyLevel;
  limits?: AgentLimits;
  schedule?: string | null;
  settings?: Record<string, unknown>;
  paused?: boolean;
  pausedReason?: string;
}

export interface AgentKillResult {
  agent: AgentInfo;
  cancelledRuns: number;
  cancelledActions: number;
}

export interface AgentEvalResult {
  agentKey: string;
  name: string;
  builtIn: boolean;
  passed: boolean;
  problems: string[];
  fingerprints: string[];
}

/** One evaluation case: the built-in golden set (`builtIn`) and this workspace's own cases. */
export interface AgentEvalCase {
  id: string;
  agentKey: string;
  name: string;
  expected: unknown;
  active: boolean;
  builtIn: boolean;
}

/** GET /agents/eval (X-6): the evaluation cases and the 20 most recent evaluation runs, newest first. */
export interface AgentEvalOverview {
  cases: AgentEvalCase[];
  runs: AgentEvalRun[];
}

export interface AgentEvalRun {
  id: string;
  agentKey: string | null;
  status: 'running' | 'succeeded' | 'failed';
  provider: string;
  startedAt: string | null;
  finishedAt: string | null;
  total: number;
  passed: number;
  failed: number;
  results: AgentEvalResult[];
}

export interface AgentMetrics {
  days: number;
  generatedAt: string;
  totals: Required<Pick<AgentMetricsRow, 'proposed' | 'accepted' | 'modified' | 'rejected' | 'done' | 'failed' | 'undone' | 'pending'>> & {
    acceptanceRate: number | null;
    completionRate: number | null;
    avgEditDistance: number | null;
    medianMinutesToDecide: number | null;
    timeSavedMinutesEstimate: number;
  };
  editDistanceTrend: { date: string; avgEditDistance: number; decisions: number }[];
  agents: (AgentMetricsRow & { key: string; title: string })[];
  lastEval: AgentEvalRun | null;
  /** Shared-subscription AI usage (missing on older servers). */
  ai?: AgentAiMetrics;
}

export interface AgentAiMetrics {
  provider: string | null;
  model: string | null;
  configured: boolean | null;
  callsToday: number;
  callsThisHour: number;
  cacheHitsToday: number;
  dailyLimit: number | null;
  hourlyLimit: number | null;
  inputTokensToday: number;
  outputTokensToday: number;
  /** List-price equivalent reported by the CLI; a subscription is not billed per call. */
  equivalentCostUsdToday: number;
  /** How often each agent needed AI (cases its rules could not handle) in the period. */
  agents: { key: string; title: string; aiNeeded: number; aiUsed: number; aiCacheHits: number; aiFallback: number }[];
}
