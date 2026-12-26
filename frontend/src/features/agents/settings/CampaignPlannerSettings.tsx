import { useEffect, useState } from 'react';
import { DemoBadge } from '@/components/ui/Badge';
import { Field, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { formatDate, formatNumber } from '@/lib/format';
import { plannerService, type LeadTargetSource } from '@/services/agentsPlanner';
import { NumberSettings, SettingsSection, type NumberSpec } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

/** Mirrors `default_settings` in backend/app/agents/campaign_planner.py (the weekly lead target is Goal Keeper's). */
export const CAMPAIGN_PLANNER_DEFAULTS: Record<string, number> = {
  minDailyBudget: 300,
  maxDailyBudget: 2000,
  maxTotalDailyBudget: 5000,
  durationDays: 14,
  startInDays: 1,
  maxProposals: 3,
  districtsPerCampaign: 2,
  explorationBonusPct: 25,
  recentDays: 30,
  minLeadsForDistrictCpl: 5,
  platformMarginPct: 15,
};

const GOAL: NumberSpec[] = [
  { key: 'maxProposals', label: msg('Draft campaigns per run (1–3)'), min: 1, max: 3 },
  { key: 'districtsPerCampaign', label: msg('Districts per campaign'), min: 1, max: 10 },
  { key: 'durationDays', label: msg('Campaign length (days)'), min: 1 },
  { key: 'startInDays', label: msg('Start after (days)') },
];
const BUDGET: NumberSpec[] = [
  { key: 'minDailyBudget', label: msg('Min daily budget per campaign (₹)'), min: 50 },
  { key: 'maxDailyBudget', label: msg('Max daily budget per campaign (₹)'), min: 50 },
  { key: 'maxTotalDailyBudget', label: msg('Max daily budget, all drafts together (₹)') },
];
const RANKING: NumberSpec[] = [
  { key: 'explorationBonusPct', label: msg('Bonus for districts not tried recently (%)') },
  { key: 'recentDays', label: msg('"Recently" means the last (days)'), min: 1 },
  { key: 'minLeadsForDistrictCpl', label: msg('Leads needed to trust a district CPL'), min: 1 },
  { key: 'platformMarginPct', label: msg('Pick one platform when it is cheaper by (%)') },
];

const SOURCE_TEXT: Record<LeadTargetSource, string> = {
  goal_keeper: msg('From Goal Keeper’s latest run'),
  campaign_planner_saved: msg('Campaign planner’s old saved value'),
  default: msg('Default (70 a week)'),
};

/** The weekly lead target, read-only: it belongs to Goal Keeper (phase 3), as Funnel ROI's goal does. */
function LeadTarget() {
  const t = useT();
  const target = useQuery('agents:campaign_planner:lead-target', plannerService.leadTarget);
  const d = target.data;
  const fromGoalKeeper = d?.source === 'goal_keeper';
  return (
    <div
      data-testid="cp-lead-target"
      className="flex items-start gap-2.5 rounded-lg border border-border-strong bg-surface-card px-3 py-2"
    >
      <span
        className={
          fromGoalKeeper || !d
            ? 'w-8 h-8 rounded-lg border flex items-center justify-center shrink-0 bg-violet-500/10 text-violet-600 dark:text-violet-300 border-violet-500/25'
            : 'w-8 h-8 rounded-lg border flex items-center justify-center shrink-0 bg-amber-500/10 text-amber-600 dark:text-amber-300 border-amber-500/25'
        }
      >
        <Icon name="flag" className="text-[1.05rem]" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <p className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary">{t('Lead target per week')}</p>
          <DemoBadge />
        </div>
        {target.status === 'error' ? (
          <p className="text-body-sm text-error">{target.error?.message}</p>
        ) : !d ? (
          <p className="text-body-sm text-text-tertiary">{t('Loading…')}</p>
        ) : (
          <>
            <p className="text-body-sm text-text-primary">
              <strong className="tnum">{t('{n} leads', { n: formatNumber(Math.round(d.weeklyLeads)) })}</strong>
              <span className="text-text-secondary">
                {' · '}
                {t(SOURCE_TEXT[d.source])}
                {fromGoalKeeper && d.asOf ? ` (${formatDate(d.asOf)})` : ''}
              </span>
            </p>
            {!fromGoalKeeper || d.reason ? (
              <p data-testid="cp-lead-target-reason" className="text-[0.75rem] text-text-secondary">
                {fromGoalKeeper
                  ? d.reason
                  : d.reason
                    ? t('Goal Keeper: {reason}', { reason: d.reason })
                    : t('Goal Keeper has not published a target yet.')}
              </p>
            ) : null}
            <p className="text-[0.75rem] text-text-tertiary">
              {t('Set by Goal Keeper from the revenue goal; change the goal in the Goal Keeper agent’s Knowledge base.')}
            </p>
          </>
        )}
      </div>
    </div>
  );
}

function districtsOf(value: unknown): string {
  return Array.isArray(value) ? value.join(', ') : typeof value === 'string' ? value : '';
}

/** Campaign planner: Goal Keeper's weekly lead target (read-only), budget limits, ranking and districts to leave out. */
export function CampaignPlannerSettings(props: AgentSettingsPanelProps) {
  const t = useT();
  const { value: settings, readOnly, onChange } = props;
  const [exclude, setExclude] = useState(districtsOf(settings.excludeDistricts));
  useEffect(() => setExclude(districtsOf(settings.excludeDistricts)), [settings.excludeDistricts]);
  return (
    <div className="space-y-3" data-testid="settings-panel-campaign_planner">
      <SettingsSection title={msg('Goal')}>
        <LeadTarget />
        <NumberSettings {...props} specs={GOAL} defaults={CAMPAIGN_PLANNER_DEFAULTS} idPrefix="cp" />
      </SettingsSection>
      <SettingsSection title={msg('Budget limits')}>
        <NumberSettings {...props} specs={BUDGET} defaults={CAMPAIGN_PLANNER_DEFAULTS} idPrefix="cp" />
      </SettingsSection>
      <SettingsSection title={msg('Districts')}>
        <NumberSettings {...props} specs={RANKING} defaults={CAMPAIGN_PLANNER_DEFAULTS} idPrefix="cp" />
        <Field
          label={t('Districts to exclude')}
          htmlFor="cp-exclude"
          hint={t('Comma-separated. Saturated districts (e.g. Kheri) are always left out.')}
        >
          <TextInput
            id="cp-exclude"
            value={exclude}
            disabled={readOnly}
            onChange={(e) => {
              setExclude(e.target.value);
              const list = e.target.value
                .split(',')
                .map((d) => d.trim())
                .filter(Boolean);
              onChange({ ...settings, excludeDistricts: list });
            }}
          />
        </Field>
      </SettingsSection>
    </div>
  );
}
