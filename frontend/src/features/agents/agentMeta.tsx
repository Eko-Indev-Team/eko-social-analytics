import { NavLink } from 'react-router-dom';
import { Badge, type Tone } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { msg, useT, type Translate } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import type { AgentActionStatus, AgentRisk, AgentRunStatus, AgentSource, AgentStatus, AutonomyLevel } from '@/types/agents';

export const AGENT_STATUS: Record<AgentStatus, { tone: Tone; label: string }> = {
  active: { tone: 'active', label: msg('Active') },
  disabled: { tone: 'draft', label: msg('Off') },
  paused: { tone: 'paused', label: msg('Paused') },
  not_configured: { tone: 'amber', label: msg('Needs setup') },
  not_implemented: { tone: 'neutral', label: msg('Coming soon') },
};

export const RUN_STATUS: Record<AgentRunStatus, { tone: Tone; label: string; icon: string }> = {
  queued: { tone: 'scheduled', label: msg('Queued'), icon: 'schedule' },
  running: { tone: 'scheduled', label: msg('Running'), icon: 'progress_activity' },
  succeeded: { tone: 'active', label: msg('Succeeded'), icon: 'check_circle' },
  failed: { tone: 'error', label: msg('Failed'), icon: 'error' },
  skipped_not_configured: { tone: 'amber', label: msg('Skipped: not set up'), icon: 'block' },
  cancelled: { tone: 'draft', label: msg('Cancelled'), icon: 'cancel' },
};

export const ACTION_STATUS: Record<AgentActionStatus, { tone: Tone; label: string }> = {
  proposed: { tone: 'scheduled', label: msg('Waiting for you') },
  approved: { tone: 'completed', label: msg('Approved') },
  modified: { tone: 'completed', label: msg('Edited and approved') },
  rejected: { tone: 'draft', label: msg('Rejected') },
  executing: { tone: 'scheduled', label: msg('Running') },
  done: { tone: 'active', label: msg('Done') },
  failed: { tone: 'error', label: msg('Failed') },
  undone: { tone: 'paused', label: msg('Undone') },
  expired: { tone: 'neutral', label: msg('Expired') },
};

export const RISK: Record<AgentRisk, { tone: Tone; label: string }> = {
  low: { tone: 'active', label: msg('Low risk') },
  medium: { tone: 'amber', label: msg('Medium risk') },
  high: { tone: 'error', label: msg('High risk') },
};

export const AUTONOMY: Record<AutonomyLevel, { label: string; description: string }> = {
  0: { label: msg('L0 · Suggest only'), description: msg('Shows ideas; nothing can be executed.') },
  1: { label: msg('L1 · Ask first'), description: msg('Drafts every action and waits for approval.') },
  2: { label: msg('L2 · Auto low-risk'), description: msg('Does low-risk actions inside the limits; asks for the rest.') },
  3: { label: msg('L3 · Auto'), description: msg('Does everything except actions that always need approval.') },
};

export const TRIGGER_LABEL: Record<string, string> = { schedule: msg('Scheduled'), event: msg('Event'), manual: msg('Run now') };

export const LIMIT_LABELS: Record<string, string> = {
  max_actions_per_run: msg('Max actions per run'),
  daily_action_cap: msg('Max actions per day'),
  monthly_action_cap: msg('Max actions per month'),
  dedupe_hours: msg('Do not repeat the same alert for (hours)'),
  action_ttl_hours: msg('Proposals expire after (hours)'),
  max_messages_per_day: msg('Max messages per day'),
  max_budget_change_pct: msg('Max budget change per day (%)'),
  max_leads_per_day: msg('Leads followed up per day'),
  aiDailyLimit: msg('AI calls per day (this agent)'),
};

/** "12 min ago" / "in 3 h" from an ISO timestamp. */
export function relativeTime(t: Translate, iso: string | null | undefined): string {
  if (!iso) return t('never');
  const diff = Date.now() - new Date(iso).getTime();
  const future = diff < 0;
  const minutes = Math.round(Math.abs(diff) / 60_000);
  let text: string;
  if (minutes < 1) return t('just now');
  if (minutes < 60) text = t('{n} min', { n: minutes });
  else if (minutes < 48 * 60) text = t('{n} h', { n: Math.round(minutes / 60) });
  else text = t('{n} days', { n: Math.round(minutes / 1440) });
  return future ? t('in {time}', { time: text }) : t('{time} ago', { time: text });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

export function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${Math.round(value * 100)}%`;
}

/** Green / red source chip with its freshness ("Meta ads · synced 12 min ago"). */
export function SourceChip({ source }: { source: AgentSource }) {
  const t = useT();
  const fresh = source.freshAt ? t('synced {time}', { time: relativeTime(t, source.freshAt) }) : null;
  return (
    <span
      title={source.detail}
      className={cn(
        'inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold whitespace-nowrap border',
        source.ok ? 'bg-emerald-900/40 text-emerald-300 border-emerald-800/50' : 'bg-rose-900/40 text-rose-300 border-rose-800/50',
      )}
    >
      <Icon name={source.ok ? 'check_circle' : 'error'} className="text-[0.8125rem]" />
      {t(source.label)}
      {!source.required && <span className="font-normal opacity-80">({t('optional')})</span>}
      {fresh && <span className="font-normal opacity-80">· {fresh}</span>}
    </span>
  );
}

export function StatusBadge({ map, value }: { map: Record<string, { tone: Tone; label: string }>; value: string }) {
  const t = useT();
  const s = map[value] ?? { tone: 'neutral' as Tone, label: value };
  return (
    <Badge tone={s.tone} dot>
      {t(s.label)}
    </Badge>
  );
}

const TABS = [
  { to: '/agents', label: msg('Agents'), icon: 'smart_toy', end: true },
  { to: '/agents/inbox', label: msg('Inbox'), icon: 'inbox', end: false },
  { to: '/agents/runs', label: msg('Activity'), icon: 'timeline', end: false },
  { to: '/agents/metrics', label: msg('Metrics'), icon: 'monitoring', end: false },
];

/** The four Agents screens as tabs under the page header. */
export function AgentsTabs() {
  const t = useT();
  return (
    <nav aria-label={t('Agents sections')} className="flex flex-wrap gap-1 border-b border-border-strong">
      {TABS.map((tab) => (
        <NavLink
          key={tab.to}
          to={tab.to}
          end={tab.end}
          className={({ isActive }) =>
            cn(
              'flex items-center gap-1.5 px-3 py-2 -mb-px border-b-2 text-label-md transition-colors',
              isActive ? 'border-gold text-text-primary font-semibold' : 'border-transparent text-text-secondary hover:text-text-primary',
            )
          }
        >
          <Icon name={tab.icon} className="text-[1rem]" />
          {t(tab.label)}
        </NavLink>
      ))}
    </nav>
  );
}
