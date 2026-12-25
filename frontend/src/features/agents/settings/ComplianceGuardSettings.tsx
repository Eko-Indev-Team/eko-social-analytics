import { useMemo, useState } from 'react';
import { Field, Select } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { ComplianceFindingsList } from '@/features/compliance/ComplianceFindings';
import { checkContent, effectiveRules } from '@/features/compliance/complianceRules';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { agentsService } from '@/services/agents';
import type { ComplianceChannel, ComplianceRuleEdit } from '@/types/compliance';
import type { AgentSettingsPanelProps } from './types';

const CHANNELS: ComplianceChannel[] = ['public_reply', 'post', 'ad', 'message', 'email'];
const CHANNEL_LABEL: Record<ComplianceChannel, string> = {
  public_reply: 'Public reply',
  post: 'Post',
  ad: 'Ad',
  message: 'Direct message',
  email: 'Email',
};
const textareaClass =
  'mt-1 w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:border-border-focused';

/**
 * Compliance guard: a box to test a text against the agent's rules. The rules themselves (on/off, block or warn,
 * phrases, custom rules) are the agent's own knowledge base (`rule.<id>` entries), edited in the Knowledge base section.
 */
export function ComplianceGuardSettings(_props: AgentSettingsPanelProps) {
  const t = useT();
  const kb = useQuery('agents:knowledge:compliance_guard', () => agentsService.knowledge('compliance_guard'));
  const rules = useMemo(
    () => effectiveRules((kb.data?.entries ?? []).filter((e) => e.kind === 'rule').map((e) => e.body as unknown as ComplianceRuleEdit)),
    [kb.data],
  );
  const [testText, setTestText] = useState('');
  const [testChannel, setTestChannel] = useState<ComplianceChannel>('post');
  const findings = useMemo(() => checkContent(testText, { channel: testChannel }, rules), [testText, testChannel, rules]);

  return (
    <fieldset className="space-y-4" data-testid="settings-compliance_guard">
      <legend className="text-label-sm text-text-primary font-semibold mb-1">{t('Compliance rules')}</legend>
      <Notice tone="info">
        {t('These rules run before any agent posts or sends text, and in New campaign and the Facebook composer. "Block" stops the action; "Warn" shows the finding on the card. The rules are in this agent’s Knowledge base below.')}
      </Notice>
      <div className="rounded-lg border border-border-strong p-3 space-y-2">
        <p className="text-label-sm text-text-primary font-semibold">{t('Test a text')}</p>
        <Field label={t('Where it goes')} htmlFor="cg-test-channel">
          <Select id="cg-test-channel" value={testChannel} onChange={(e) => setTestChannel(e.target.value as ComplianceChannel)}>
            {CHANNELS.map((c) => (
              <option key={c} value={c}>
                {t(CHANNEL_LABEL[c])}
              </option>
            ))}
          </Select>
        </Field>
        <textarea
          className={textareaClass}
          rows={3}
          aria-label={t('Text to test')}
          placeholder={t('Paste a caption, ad text or reply…')}
          value={testText}
          onChange={(e) => setTestText(e.target.value)}
        />
        {testText.trim() &&
          (findings.length ? (
            <ComplianceFindingsList findings={findings} />
          ) : (
            <p className="text-body-sm text-status-active" data-testid="compliance-clean">
              {t('No problems found.')}
            </p>
          ))}
      </div>
    </fieldset>
  );
}
