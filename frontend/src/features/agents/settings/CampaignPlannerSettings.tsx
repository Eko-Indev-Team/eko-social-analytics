import { useEffect, useState } from 'react';
import { Field, TextInput } from '@/components/ui/Controls';
import { msg, useT } from '@/i18n/I18nContext';
import { NumberSettings, SettingsSection, type NumberSpec } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

/** Mirrors `DEFAULT_SETTINGS` in backend/app/agents/campaign_planner.py. */
export const CAMPAIGN_PLANNER_DEFAULTS: Record<string, number> = {
  weeklyLeadGoal: 70,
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
  { key: 'weeklyLeadGoal', label: msg('Lead goal per week'), min: 1 },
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

function districtsOf(value: unknown): string {
  return Array.isArray(value) ? value.join(', ') : typeof value === 'string' ? value : '';
}

/** Campaign planner: lead goal, budget limits, ranking and districts to leave out. */
export function CampaignPlannerSettings(props: AgentSettingsPanelProps) {
  const t = useT();
  const { value: settings, readOnly, onChange } = props;
  const [exclude, setExclude] = useState(districtsOf(settings.excludeDistricts));
  useEffect(() => setExclude(districtsOf(settings.excludeDistricts)), [settings.excludeDistricts]);
  return (
    <div className="space-y-3" data-testid="settings-panel-campaign_planner">
      <SettingsSection title={msg('Goal')}>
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
