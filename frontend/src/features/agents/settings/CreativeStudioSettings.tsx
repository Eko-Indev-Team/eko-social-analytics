import { msg, useT } from '@/i18n/I18nContext';
import { NumberSettings, SettingsSection, type NumberSpec } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

export const CREATIVE_STUDIO_DEFAULTS: Record<string, number> = { variantsPerDraft: 2, minResultsForAngle: 10, maxDrafts: 10 };

const NUMBERS: NumberSpec[] = [
  { key: 'variantsPerDraft', label: msg('Variants proposed per draft'), min: 1, max: 5 },
  { key: 'minResultsForAngle', label: msg('Leads needed before an angle can win'), min: 1 },
  { key: 'maxDrafts', label: msg('Campaign drafts looked at per run'), min: 1 },
];

/** Creative studio: its numbers. The template library is the agent's own knowledge base (`template.<id>` entries). */
export function CreativeStudioSettings(props: AgentSettingsPanelProps) {
  const t = useT();
  return (
    <div className="space-y-3" data-testid="settings-panel-creative_studio">
      <SettingsSection title={msg('Proposals')}>
        <NumberSettings {...props} specs={NUMBERS} defaults={CREATIVE_STUDIO_DEFAULTS} idPrefix="cs" />
      </SettingsSection>
      <p className="text-[0.75rem] text-text-tertiary">
        {t('The ad copy template library (A/B variants per angle and language) is in this agent’s Knowledge base below. Templates that break the guardrails are skipped.')}
      </p>
    </div>
  );
}
