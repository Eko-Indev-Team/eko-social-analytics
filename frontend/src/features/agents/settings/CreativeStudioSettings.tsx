import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Checkbox, Field, Select, TextInput } from '@/components/ui/Controls';
import { msg, useT } from '@/i18n/I18nContext';
import {
  APPROVED_CTAS,
  CREATIVE_ANGLES,
  CREATIVE_LANGUAGES,
  DEFAULT_CREATIVE_TEMPLATES,
  templateProblems,
  templatesOf,
  type CreativeAngle,
  type CreativeLanguage,
  type CreativeTemplate,
} from './creativeTemplates';
import { NumberSettings, SettingsSection, type NumberSpec } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

export const CREATIVE_STUDIO_DEFAULTS: Record<string, number> = { variantsPerDraft: 2, minResultsForAngle: 10, maxDrafts: 10 };

const NUMBERS: NumberSpec[] = [
  { key: 'variantsPerDraft', label: msg('Variants proposed per draft'), min: 1, max: 5 },
  { key: 'minResultsForAngle', label: msg('Leads needed before an angle can win'), min: 1 },
  { key: 'maxDrafts', label: msg('Campaign drafts looked at per run'), min: 1 },
];

function TemplateEditor({
  tpl,
  readOnly,
  onChange,
  onRemove,
}: {
  tpl: CreativeTemplate;
  readOnly: boolean;
  onChange: (next: CreativeTemplate) => void;
  onRemove: () => void;
}) {
  const t = useT();
  const problems = templateProblems(tpl);
  const id = `cs-${tpl.id}`;
  return (
    <div className="space-y-2 rounded-lg border border-border-strong bg-surface-card p-3" data-testid={`template-${tpl.id}`}>
      <div className="flex items-center gap-2">
        <span className="text-[0.75rem] font-mono-code text-text-tertiary">{tpl.id}</span>
        {problems.length ? <Badge tone="error">{t('Breaks the guardrails')}</Badge> : <Badge tone="active">{t('Guardrails OK')}</Badge>}
        <div className="ml-auto flex items-center gap-2">
          <Checkbox checked={tpl.enabled !== false} onChange={(v) => !readOnly && onChange({ ...tpl, enabled: v })} label={t('In use')} />
          <Button size="sm" variant="ghost" icon="delete" disabled={readOnly} onClick={onRemove} aria-label={t('Remove template {id}', { id: tpl.id })}>
            {t('Remove')}
          </Button>
        </div>
      </div>
      <Field label={t('Headline')} htmlFor={`${id}-headline`}>
        <TextInput id={`${id}-headline`} value={tpl.headline} disabled={readOnly} onChange={(e) => onChange({ ...tpl, headline: e.target.value })} />
      </Field>
      <Field label={t('Primary text')} htmlFor={`${id}-primary`} hint={t('You can use {district} and {state}; they are filled in from the draft.')}>
        <textarea
          id={`${id}-primary`}
          value={tpl.primaryText}
          disabled={readOnly}
          rows={2}
          onChange={(e) => onChange({ ...tpl, primaryText: e.target.value })}
          className="w-full px-3 py-2 bg-surface-card border border-border-strong rounded-lg text-sm text-text-primary focus:outline-none focus:border-border-focused"
        />
      </Field>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        <Field label={t('Description')} htmlFor={`${id}-description`}>
          <TextInput id={`${id}-description`} value={tpl.description} disabled={readOnly} onChange={(e) => onChange({ ...tpl, description: e.target.value })} />
        </Field>
        <Field label={t('Call to action')} htmlFor={`${id}-cta`}>
          <Select id={`${id}-cta`} value={tpl.ctaText} disabled={readOnly} onChange={(e) => onChange({ ...tpl, ctaText: e.target.value })}>
            {!APPROVED_CTAS.includes(tpl.ctaText) && <option value={tpl.ctaText}>{tpl.ctaText}</option>}
            {APPROVED_CTAS.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {problems.length > 0 && (
        <ul className="text-[0.75rem] text-error font-medium list-disc pl-4" role="alert">
          {problems.map((p) => (
            <li key={p}>{t(p)}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Creative studio: numbers plus the template library editor, grouped by angle and language. */
export function CreativeStudioSettings(props: AgentSettingsPanelProps) {
  const t = useT();
  const { value: settings, readOnly, onChange } = props;
  const templates = templatesOf(settings.templates);
  const save = (next: CreativeTemplate[]) => onChange({ ...settings, templates: next });
  const add = (angle: CreativeAngle, language: CreativeLanguage) => {
    const used = new Set(templates.map((x) => x.id));
    let n = 1;
    while (used.has(`${angle}-${language}-${n}`)) n += 1;
    save([...templates, { id: `${angle}-${language}-${n}`, angle, language, headline: '', primaryText: '', description: '', ctaText: APPROVED_CTAS[0], enabled: true }]);
  };
  return (
    <div className="space-y-3" data-testid="settings-panel-creative_studio">
      <SettingsSection title={msg('Proposals')}>
        <NumberSettings {...props} specs={NUMBERS} defaults={CREATIVE_STUDIO_DEFAULTS} idPrefix="cs" />
      </SettingsSection>
      <SettingsSection title={msg('Template library')}>
        <p className="text-body-sm text-text-secondary">
          {t('Ad copy the agent proposes as A/B variants. Each must use one of the 4 approved calls to action and no eligibility wording; templates that break the rules are skipped.')}
        </p>
        <div className="flex justify-end">
          <Button size="sm" variant="ghost" icon="restart_alt" disabled={readOnly} onClick={() => save(DEFAULT_CREATIVE_TEMPLATES)}>
            {t('Reset to the default library')}
          </Button>
        </div>
        {CREATIVE_ANGLES.map((angle) => (
          <details key={angle.id} className="rounded-lg border border-border-strong" open={angle.id === 'earnings'}>
            <summary className="cursor-pointer px-3 py-2 text-label-md font-semibold text-text-primary">
              {t(angle.label)}{' '}
              <span className="text-text-tertiary font-normal">({templates.filter((x) => x.angle === angle.id).length})</span>
            </summary>
            <div className="space-y-3 px-3 pb-3">
              {CREATIVE_LANGUAGES.map((lang) => (
                <div key={lang.id} className="space-y-2">
                  <div className="flex items-center justify-between">
                    <h4 className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t(lang.label)}</h4>
                    <Button size="sm" variant="ghost" icon="add" disabled={readOnly} onClick={() => add(angle.id, lang.id)}>
                      {t('Add template')}
                    </Button>
                  </div>
                  {templates
                    .filter((x) => x.angle === angle.id && x.language === lang.id)
                    .map((tpl) => (
                      <TemplateEditor
                        key={tpl.id}
                        tpl={tpl}
                        readOnly={readOnly}
                        onChange={(next) => save(templates.map((x) => (x.id === tpl.id ? next : x)))}
                        onRemove={() => save(templates.filter((x) => x.id !== tpl.id))}
                      />
                    ))}
                </div>
              ))}
            </div>
          </details>
        ))}
      </SettingsSection>
    </div>
  );
}
