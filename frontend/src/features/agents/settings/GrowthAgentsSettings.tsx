import { Field, TextInput } from '@/components/ui/Controls';
import { msg, useT } from '@/i18n/I18nContext';
import { PostingSlotsFields } from './ContentSchedulerSettings';
import { NumberSettings, SettingsSection, type NumberSpec } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

/** Settings of the three agents added on 2026-12-24. Mirror `DEFAULT_SETTINGS` in lead_catcher.py, content_calendar.py, follow_through.py. */
export const LEAD_CATCHER_DEFAULTS: Record<string, number> = { lookbackDays: 7 };
export const FOLLOW_THROUGH_DEFAULTS: Record<string, number> = { expiringWithinHours: 12 };

const LOOKBACK: NumberSpec[] = [{ key: 'lookbackDays', label: msg('Read comments from the last (days)'), hint: msg('Instagram allows a private reply only within 7 days.'), min: 1, max: 7 }];
const FOLLOW: NumberSpec[] = [
  { key: 'expiringWithinHours', label: msg('Warn about approvals expiring within (hours)'), min: 1, max: 72 },
];

export function LeadCatcherSettings(props: AgentSettingsPanelProps) {
  const t = useT();
  const { value, onChange, readOnly } = props;
  return (
    <div className="space-y-3" data-testid="settings-panel-lead_catcher">
      <SettingsSection title={msg('Private replies')}>
        <Field label={t('Apply link in the message')} htmlFor="lc-applyUrl" hint={t('Used as the apply link in the message templates.')}>
          <TextInput
            id="lc-applyUrl"
            value={typeof value.applyUrl === 'string' ? value.applyUrl : 'https://kiosk.eko.in'}
            disabled={readOnly}
            onChange={(e) => onChange({ ...value, applyUrl: e.target.value })}
          />
        </Field>
        <NumberSettings {...props} specs={LOOKBACK} defaults={LEAD_CATCHER_DEFAULTS} idPrefix="lc" />
      </SettingsSection>
    </div>
  );
}

export function ContentCalendarSettings(props: AgentSettingsPanelProps) {
  return (
    <div className="space-y-3" data-testid="settings-panel-content_calendar">
      <SettingsSection title={msg('When to post')}>
        <PostingSlotsFields {...props} idPrefix="cc" />
      </SettingsSection>
    </div>
  );
}

export function FollowThroughSettings(props: AgentSettingsPanelProps) {
  return (
    <div className="space-y-3" data-testid="settings-panel-follow_through">
      <SettingsSection title={msg('Approvals about to run out')}>
        <NumberSettings {...props} specs={FOLLOW} defaults={FOLLOW_THROUGH_DEFAULTS} idPrefix="ft" />
      </SettingsSection>
    </div>
  );
}
