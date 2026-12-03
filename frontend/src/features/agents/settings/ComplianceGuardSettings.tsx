import { useMemo, useState } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Checkbox, Field, Select, TextInput } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { ComplianceFindingsList } from '@/features/compliance/ComplianceFindings';
import { checkContent, effectiveRules } from '@/features/compliance/complianceRules';
import { useT } from '@/i18n/I18nContext';
import type { ComplianceChannel, ComplianceRuleEdit, ComplianceSeverity } from '@/types/compliance';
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

const splitPhrases = (s: string) =>
  s
    .split(/[\n,]/)
    .map((p) => p.trim())
    .filter(Boolean);

/** Compliance guard: the rules list (on/off, block or warn, phrases), custom phrase rules and a test box. */
export function ComplianceGuardSettings({ value, onChange, readOnly }: AgentSettingsPanelProps) {
  const t = useT();
  const edits = useMemo(() => (Array.isArray(value.rules) ? (value.rules as ComplianceRuleEdit[]) : []), [value.rules]);
  const rules = useMemo(() => effectiveRules(edits), [edits]);
  const [testText, setTestText] = useState('');
  const [testChannel, setTestChannel] = useState<ComplianceChannel>('post');
  const [newLabel, setNewLabel] = useState('');
  const [newPhrases, setNewPhrases] = useState('');
  const [newSeverity, setNewSeverity] = useState<ComplianceSeverity>('warn');
  const findings = useMemo(() => checkContent(testText, { channel: testChannel }, rules), [testText, testChannel, rules]);

  const updateRule = (id: string, patch: Partial<ComplianceRuleEdit>) => {
    const found = edits.some((e) => e.id === id);
    const next = found ? edits.map((e) => (e.id === id ? { ...e, ...patch } : e)) : [...edits, { id, ...patch }];
    onChange({ ...value, rules: next });
  };
  const removeCustom = (id: string) => onChange({ ...value, rules: edits.filter((e) => e.id !== id) });
  const addCustom = () => {
    const phrases = splitPhrases(newPhrases);
    if (!newLabel.trim() || phrases.length === 0) return;
    const id = `custom_${newLabel.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 40) || 'rule'}_${edits.length + 1}`;
    onChange({ ...value, rules: [...edits, { id, label: newLabel.trim(), phrases, severity: newSeverity, enabled: true, message: newLabel.trim() }] });
    setNewLabel('');
    setNewPhrases('');
  };

  return (
    <fieldset className="space-y-4" data-testid="settings-compliance_guard">
      <legend className="text-label-sm text-text-primary font-semibold mb-1">{t('Compliance rules')}</legend>
      <Notice tone="info">
        {t('These rules run before any agent posts or sends text, and in New campaign and the Facebook composer. "Block" stops the action; "Warn" shows the finding on the card.')}
      </Notice>

      <div className="rounded-lg border border-border-strong divide-y divide-border-subtle">
        {rules.map((rule) => (
          <div key={rule.id} className="p-3 space-y-2" data-testid={`rule-${rule.id}`}>
            <div className="flex flex-wrap items-center gap-2">
              <div className={readOnly ? 'pointer-events-none opacity-70' : undefined}>
                <Checkbox checked={rule.enabled} onChange={(on) => updateRule(rule.id, { enabled: on })} label={t(rule.label)} />
              </div>
              <Badge tone="neutral">{t(rule.category.replace('_', ' '))}</Badge>
              {!rule.builtIn && <Badge tone="ai">{t('Custom')}</Badge>}
              <Select
                aria-label={t('Severity of {rule}', { rule: t(rule.label) })}
                className="ml-auto w-auto"
                value={rule.severity}
                disabled={readOnly}
                onChange={(e) => updateRule(rule.id, { severity: e.target.value as ComplianceSeverity })}
              >
                <option value="block">{t('Block')}</option>
                <option value="warn">{t('Warn')}</option>
              </Select>
              {!rule.builtIn && !readOnly && (
                <Button size="sm" variant="ghost" icon="delete" onClick={() => removeCustom(rule.id)}>
                  {t('Remove')}
                </Button>
              )}
            </div>
            <p className="text-[0.75rem] text-text-tertiary">{t(rule.message)}</p>
            {rule.type === 'phrases' && (
              <label className="block">
                <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t('Phrases (comma or new line)')}</span>
                <textarea
                  className={textareaClass}
                  rows={2}
                  aria-label={t('Phrases of {rule}', { rule: t(rule.label) })}
                  value={(rule.phrases ?? []).join(', ')}
                  disabled={readOnly}
                  onChange={(e) => updateRule(rule.id, { phrases: splitPhrases(e.target.value) })}
                />
              </label>
            )}
            {rule.type !== 'phrases' && <p className="text-[0.75rem] text-text-tertiary">{t('Built-in check (patterns are fixed).')}</p>}
          </div>
        ))}
      </div>

      {!readOnly && (
        <div className="rounded-lg border border-border-strong p-3 space-y-2">
          <p className="text-label-sm text-text-primary font-semibold">{t('Add a phrase rule')}</p>
          <div className="grid grid-cols-3 gap-2">
            <Field label={t('Name')} htmlFor="cg-new-label">
              <TextInput id="cg-new-label" value={newLabel} onChange={(e) => setNewLabel(e.target.value)} />
            </Field>
            <Field label={t('Phrases')} htmlFor="cg-new-phrases">
              <TextInput id="cg-new-phrases" value={newPhrases} onChange={(e) => setNewPhrases(e.target.value)} placeholder="loan milega, free laptop" />
            </Field>
            <Field label={t('Severity')} htmlFor="cg-new-sev">
              <Select id="cg-new-sev" value={newSeverity} onChange={(e) => setNewSeverity(e.target.value as ComplianceSeverity)}>
                <option value="warn">{t('Warn')}</option>
                <option value="block">{t('Block')}</option>
              </Select>
            </Field>
          </div>
          <Button size="sm" icon="add" onClick={addCustom} disabled={!newLabel.trim() || splitPhrases(newPhrases).length === 0}>
            {t('Add rule')}
          </Button>
        </div>
      )}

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
