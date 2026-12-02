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

/** Ads watchdog thresholds: cost per lead, fatigue and budget moves. */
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
    </div>
  );
}
