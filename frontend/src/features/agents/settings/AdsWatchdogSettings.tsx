import { msg } from '@/i18n/I18nContext';
import { NumberSettings, SettingsSection, type NumberSpec } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

/** Mirrors `DEFAULT_SETTINGS` in backend/app/agents/ads_watchdog.py. */
export const ADS_WATCHDOG_DEFAULTS: Record<string, number> = {
  cplThresholdPct: 150,
  cplDays: 3,
  minSpendForCpl: 500,
  minAdsForMedian: 3,
  frequencyMax: 3.5,
  ctrDropPct: 30,
  minImpressionsForCtr: 1000,
  budgetMovePct: 20,
  budgetMarginPct: 25,
  pacingMinPct: 80,
  spendSpikeFactor: 1.5,
  zeroLeadFreshHours: 6,
};

const CPL: NumberSpec[] = [
  { key: 'cplThresholdPct', label: msg('Pause when CPL is above (% of median)'), hint: msg('150 = one and a half times the account median.'), min: 100 },
  { key: 'cplDays', label: msg('…for this many days'), min: 1, max: 14 },
  { key: 'minSpendForCpl', label: msg('Judge an ad after spending (₹)') },
  { key: 'minAdsForMedian', label: msg('Ads with leads needed for a median'), min: 2 },
];
const FATIGUE: NumberSpec[] = [
  { key: 'frequencyMax', label: msg('Fatigue: frequency above'), step: 0.1, min: 1 },
  { key: 'ctrDropPct', label: msg('Fatigue: CTR down week on week (%)'), max: 100 },
  { key: 'minImpressionsForCtr', label: msg('Impressions needed to compare CTR') },
];
const BUDGET: NumberSpec[] = [
  { key: 'budgetMovePct', label: msg('Budget move size (%)'), hint: msg('Never more than 20% a day, whatever is set here.'), max: 20 },
  { key: 'budgetMarginPct', label: msg('Move only when CPL differs from the median by (%)') },
  { key: 'pacingMinPct', label: msg('Raise only ad sets spending at least (% of budget)'), max: 100 },
];

const SPEND: NumberSpec[] = [
  { key: 'spendSpikeFactor', label: msg('Alert when spend is above (× the daily average)'), hint: msg('1.5 = half as much again as the last 7 days.'), step: 0.1, min: 1.1 },
  { key: 'zeroLeadFreshHours', label: msg('Ads data must be newer than (hours) for a no-leads alert'), min: 1, max: 48 },
];

/** Ads watchdog thresholds: cost per lead, fatigue, budget moves and spend alerts (the spend record is this agent's). */
export function AdsWatchdogSettings(props: AgentSettingsPanelProps) {
  return (
    <div className="space-y-3" data-testid="settings-panel-ads_watchdog">
      <SettingsSection title={msg('Cost per lead')}>
        <NumberSettings {...props} specs={CPL} defaults={ADS_WATCHDOG_DEFAULTS} idPrefix="aw" />
      </SettingsSection>
      <SettingsSection title={msg('Ad fatigue')}>
        <NumberSettings {...props} specs={FATIGUE} defaults={ADS_WATCHDOG_DEFAULTS} idPrefix="aw" />
      </SettingsSection>
      <SettingsSection title={msg('Budget moves')}>
        <NumberSettings {...props} specs={BUDGET} defaults={ADS_WATCHDOG_DEFAULTS} idPrefix="aw" />
      </SettingsSection>
      <SettingsSection title={msg('Spend alerts')}>
        <NumberSettings {...props} specs={SPEND} defaults={ADS_WATCHDOG_DEFAULTS} idPrefix="aw" />
      </SettingsSection>
    </div>
  );
}
