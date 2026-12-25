import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Field, Select, TextInput, Toggle } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { Drawer } from '@/components/ui/Overlay';
import { useT } from '@/i18n/I18nContext';
import type { AgentInfo, AgentLimits, AgentPatch, AutonomyLevel } from '@/types/agents';
import { AUTONOMY, LIMIT_LABELS } from './agentMeta';
import { KnowledgeSection } from './KnowledgeSection';
import { AGENT_SETTINGS_PANELS } from './settings';

const NUMERIC_LIMITS = (limits: AgentLimits) => Object.keys(limits).filter((k) => k !== 'quiet_hours' && typeof limits[k] === 'number');

/** Limits, schedule, autonomy and agent-specific settings for one agent (Admins). */
export function AgentSettingsDrawer({
  agent,
  open,
  canManage,
  saving,
  onClose,
  onSave,
}: {
  agent: AgentInfo | null;
  open: boolean;
  canManage: boolean;
  saving?: boolean;
  onClose: () => void;
  onSave: (patch: AgentPatch) => void;
}) {
  const t = useT();
  const [enabled, setEnabled] = useState(false);
  const [autonomy, setAutonomy] = useState<AutonomyLevel>(1);
  const [schedule, setSchedule] = useState('');
  const [limits, setLimits] = useState<Record<string, string>>({});
  const [quietOn, setQuietOn] = useState(false);
  const [quietStart, setQuietStart] = useState('22:00');
  const [quietEnd, setQuietEnd] = useState('07:00');
  const [settingsText, setSettingsText] = useState('{}');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!agent) return;
    setEnabled(agent.enabled);
    setAutonomy(agent.autonomyLevel);
    setSchedule(agent.schedule ?? '');
    setLimits(Object.fromEntries(NUMERIC_LIMITS(agent.limits).map((k) => [k, String(agent.limits[k])])));
    setQuietOn(!!agent.limits.quiet_hours);
    setQuietStart(agent.limits.quiet_hours?.start ?? '22:00');
    setQuietEnd(agent.limits.quiet_hours?.end ?? '07:00');
    setSettingsText(JSON.stringify(agent.settings ?? {}, null, 2));
    setError(null);
  }, [agent, open]);

  if (!agent) return null;
  const readOnly = !canManage;
  // Agent-specific panel (features/agents/settings): edits the same settings JSON as the editor below.
  const Panel = AGENT_SETTINGS_PANELS[agent.key];
  let panelValue: Record<string, unknown> | null = null;
  try {
    const parsed: unknown = JSON.parse(settingsText || '{}');
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) panelValue = parsed as Record<string, unknown>;
  } catch {
    panelValue = null;
  }

  const save = () => {
    let settings: Record<string, unknown>;
    try {
      settings = JSON.parse(settingsText || '{}');
      if (typeof settings !== 'object' || settings === null || Array.isArray(settings)) throw new Error('not an object');
    } catch {
      setError(t('Agent settings must be a JSON object.'));
      return;
    }
    const numeric: AgentLimits = {};
    for (const [k, v] of Object.entries(limits)) {
      const n = Number(v);
      if (!Number.isFinite(n) || n < 0) {
        setError(t('{field} must be a number of 0 or more.', { field: t(LIMIT_LABELS[k] ?? k) }));
        return;
      }
      if (n !== agent.limits[k]) numeric[k] = n; // send only what changed, so defaults keep applying to the rest
    }
    setError(null);
    const quiet = quietOn ? { start: quietStart, end: quietEnd } : null;
    const oldQuiet = agent.limits.quiet_hours ?? null;
    if (JSON.stringify(quiet) !== JSON.stringify(oldQuiet ? { start: oldQuiet.start, end: oldQuiet.end } : null)) numeric.quiet_hours = quiet;
    const patch: AgentPatch = { autonomyLevel: autonomy, schedule: schedule.trim() || null, settings };
    if (Object.keys(numeric).length) patch.limits = numeric;
    if (agent.implemented && enabled !== agent.enabled) patch.enabled = enabled;
    onSave(patch);
  };

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={t('{agent} settings', { agent: t(agent.title) })}
      subtitle={t(agent.triggerLabel)}
      footer={
        <>
          <Button onClick={onClose}>{t('Cancel')}</Button>
          <Button variant="primary" onClick={save} loading={saving} disabled={readOnly}>
            {t('Save')}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {readOnly && <Notice tone="info">{t('Only Admins and the Owner can change agent settings.')}</Notice>}
        {!agent.implemented && <Notice tone="demo">{t('This agent is planned for a later phase. You can look at its settings, but it cannot be switched on yet.')}</Notice>}
        <Toggle
          checked={enabled}
          onChange={setEnabled}
          disabled={readOnly || !agent.implemented}
          label={t('Agent is on')}
          description={t('When off, the agent does not run and nothing is proposed.')}
        />
        <Field label={t('Autonomy')} htmlFor="agent-autonomy" hint={t(AUTONOMY[autonomy].description)}>
          <Select id="agent-autonomy" value={String(autonomy)} disabled={readOnly} onChange={(e) => setAutonomy(Number(e.target.value) as AutonomyLevel)}>
            {([0, 1, 2, 3] as AutonomyLevel[]).map((level) => (
              <option key={level} value={level}>
                {t(AUTONOMY[level].label)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t('Schedule')} htmlFor="agent-schedule" hint={t('For example "every 15m", "every 1h", "daily 08:00" or "weekly mon 08:00" (IST). Empty = only on events or Run now.')}>
          <TextInput id="agent-schedule" value={schedule} disabled={readOnly} onChange={(e) => setSchedule(e.target.value)} />
        </Field>
        <fieldset className="space-y-3">
          <legend className="text-label-sm text-text-primary font-semibold mb-1">{t('Limits')}</legend>
          {Object.keys(limits).map((k) => (
            <Field key={k} label={t(LIMIT_LABELS[k] ?? k)} htmlFor={`limit-${k}`}>
              <TextInput id={`limit-${k}`} type="number" min={0} value={limits[k]} disabled={readOnly} onChange={(e) => setLimits((prev) => ({ ...prev, [k]: e.target.value }))} />
            </Field>
          ))}
          <Toggle
            checked={quietOn}
            onChange={setQuietOn}
            disabled={readOnly}
            label={t('Quiet hours')}
            description={t('No emails or messages in this window (IST); in-app alerts still appear.')}
          />
          {quietOn && (
            <div className="grid grid-cols-2 gap-2">
              <Field label={t('From')} htmlFor="quiet-start">
                <TextInput id="quiet-start" type="time" value={quietStart} disabled={readOnly} onChange={(e) => setQuietStart(e.target.value)} />
              </Field>
              <Field label={t('To')} htmlFor="quiet-end">
                <TextInput id="quiet-end" type="time" value={quietEnd} disabled={readOnly} onChange={(e) => setQuietEnd(e.target.value)} />
              </Field>
            </div>
          )}
        </fieldset>
        {agent.ai?.capable && (
          <div className="space-y-1">
            <Toggle
              checked={panelValue?.ai === true}
              onChange={(on) => setSettingsText(JSON.stringify({ ...(panelValue ?? {}), ai: on }, null, 2))}
              disabled={readOnly || !panelValue}
              label={t('Use AI for cases the rules cannot handle')}
              description={t('Templates and rules always come first. AI is asked only for exceptions, within the AI limits; otherwise the template is used.')}
            />
            {!agent.ai.configured && <p className="text-[0.75rem] text-text-tertiary">{t('AI is not configured on this server, so templates are always used.')}</p>}
          </div>
        )}
        {Panel && panelValue && <Panel value={panelValue} readOnly={readOnly} onChange={(next) => setSettingsText(JSON.stringify(next, null, 2))} />}
        <Field label={t('Agent-specific settings (JSON)')} htmlFor="agent-settings-json">
          <textarea
            id="agent-settings-json"
            value={settingsText}
            disabled={readOnly}
            onChange={(e) => setSettingsText(e.target.value)}
            rows={5}
            className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 font-mono-code focus:outline-none focus:border-border-focused"
          />
        </Field>
        {error && (
          <p role="alert" className="text-[0.75rem] text-error font-medium">
            {error}
          </p>
        )}
        {agent.implemented && <KnowledgeSection agentKey={agent.key} canManage={canManage} />}
        <div>
          <p className="text-label-sm text-text-primary font-semibold mb-1">{t('Tools')}</p>
          <p className="text-body-sm text-text-secondary font-mono-code">{agent.tools.join(', ')}</p>
        </div>
      </div>
    </Drawer>
  );
}
