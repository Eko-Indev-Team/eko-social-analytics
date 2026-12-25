import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Select } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import type { AgentInfo, AutonomyLevel } from '@/types/agents';
import { AGENT_STATUS, AUTONOMY, percent, relativeTime, RUN_STATUS, SourceChip, StatusBadge } from './agentMeta';

/** One agent: status, autonomy, sources (green/red + freshness), last run, 7-day numbers and the controls. */
export function AgentCard({
  agent,
  canManage,
  busy,
  onAutonomy,
  onRunNow,
  onPause,
  onKill,
  onSettings,
}: {
  agent: AgentInfo;
  canManage: boolean;
  busy?: boolean;
  onAutonomy: (level: AutonomyLevel) => void;
  onRunNow: () => void;
  onPause: (paused: boolean) => void;
  onKill: () => void;
  onSettings: () => void;
}) {
  const t = useT();
  const sources = [...agent.requiredSources, ...agent.optionalSources];
  const m = agent.metrics7d;
  const paused = agent.status === 'paused';
  const live = agent.enabled && agent.implemented;
  return (
    <Card className={cn('p-4 flex flex-col gap-3', !agent.implemented && 'opacity-80')} data-testid={`agent-card-${agent.key}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-start gap-3 min-w-0">
          <span className={cn('w-10 h-10 rounded-xl flex items-center justify-center shrink-0', live ? 'bg-sky-900/40 text-sky-300' : 'bg-slate-800 text-slate-300')}>
            <Icon name="smart_toy" className="text-[1.25rem]" />
          </span>
          <div className="min-w-0">
            <h3 className="font-heading text-[1.0625rem] leading-6 font-semibold text-text-primary">{t(agent.title)}</h3>
            <p className="text-[0.75rem] text-text-tertiary">{t(agent.triggerLabel)}</p>
          </div>
        </div>
        <StatusBadge map={AGENT_STATUS} value={agent.status} />
      </div>

      <p className="text-body-sm text-text-secondary">{t(agent.description)}</p>
      {agent.pausedReason && (
        <p className="text-[0.75rem] text-status-paused flex items-center gap-1">
          <Icon name="pause_circle" className="text-[0.9rem]" />
          {agent.pausedReason}
        </p>
      )}
      {agent.waitingFor && agent.waitingFor.length > 0 && (
        <p
          className="text-[0.75rem] text-status-paused flex items-center gap-1.5 rounded-lg border border-status-paused/30 bg-status-paused-subtle px-2.5 py-1.5"
          data-testid={`agent-waiting-${agent.key}`}
        >
          <Icon name="hourglass_top" className="text-[0.9rem]" />
          {t('Waiting for Meta permission')}: <span className="font-semibold">{agent.waitingFor.join(', ')}</span>
        </p>
      )}

      {sources.length > 0 && (
        <div className="flex flex-wrap gap-1.5" aria-label={t('Data sources')}>
          {sources.map((s) => (
            <SourceChip key={s.key} source={s} />
          ))}
        </div>
      )}

      <dl className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[0.75rem]">
        <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-2.5 py-1.5">
          <dt className="text-text-tertiary">{t('Last run')}</dt>
          <dd className="font-semibold text-text-primary">
            {agent.lastRun ? (
              <span title={t(RUN_STATUS[agent.lastRun.status].label)}>{relativeTime(t, agent.lastRun.finishedAt ?? agent.lastRun.queuedAt)}</span>
            ) : (
              t('never')
            )}
          </dd>
        </div>
        <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-2.5 py-1.5">
          <dt className="text-text-tertiary">{t('Runs (7 days)')}</dt>
          <dd className="font-semibold text-text-primary tnum">{m.runs}</dd>
        </div>
        <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-2.5 py-1.5">
          <dt className="text-text-tertiary">{t('Actions (7 days)')}</dt>
          <dd className="font-semibold text-text-primary tnum">{m.proposed ?? 0}</dd>
        </div>
        <div className="rounded-lg bg-surface-card-subtle border border-border-strong px-2.5 py-1.5">
          <dt className="text-text-tertiary">{t('Accepted')}</dt>
          <dd className="font-semibold text-text-primary tnum">{percent(m.acceptanceRate)}</dd>
        </div>
      </dl>

      {agent.ai?.capable && (
        <p className="text-[0.75rem] text-text-secondary flex items-center gap-1" data-testid={`agent-ai-${agent.key}`}>
          <Icon name="auto_awesome" className="text-[0.9rem]" />
          {agent.ai.enabled && agent.ai.configured ? t('AI: on') : t('AI: off')}
          <span aria-hidden="true">·</span>
          <span className="tnum">{t('{used} calls today / {limit}', { used: agent.ai.callsToday, limit: agent.ai.dailyLimit })}</span>
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-border-subtle">
        <label className="flex items-center gap-1.5 text-[0.75rem] text-text-secondary mt-2">
          <span className="sr-only">{t('Autonomy level for {agent}', { agent: t(agent.title) })}</span>
          <Select
            aria-label={t('Autonomy level for {agent}', { agent: t(agent.title) })}
            value={String(agent.autonomyLevel)}
            disabled={!canManage || busy || !agent.implemented}
            onChange={(e) => onAutonomy(Number(e.target.value) as AutonomyLevel)}
            className="h-8 text-xs w-auto"
            title={t(AUTONOMY[agent.autonomyLevel].description)}
          >
            {([0, 1, 2, 3] as AutonomyLevel[]).map((level) => (
              <option key={level} value={level}>
                {t(AUTONOMY[level].label)}
              </option>
            ))}
          </Select>
        </label>
        <div className="flex flex-wrap gap-1.5 ml-auto mt-2">
          <Button size="xs" icon="play_arrow" onClick={onRunNow} disabled={!canManage || busy || !live || paused}>
            {t('Run now')}
          </Button>
          <Button size="xs" icon={paused ? 'play_circle' : 'pause_circle'} onClick={() => onPause(!paused)} disabled={!canManage || busy || !live}>
            {paused ? t('Resume') : t('Pause')}
          </Button>
          <Button size="xs" variant="danger" icon="power_settings_new" onClick={onKill} disabled={!canManage || busy || !agent.enabled}>
            {t('Kill')}
          </Button>
          <Button size="xs" variant="ghost" icon="tune" onClick={onSettings} aria-label={t('Settings for {agent}', { agent: t(agent.title) })}>
            {t('Settings')}
          </Button>
        </div>
      </div>
    </Card>
  );
}
