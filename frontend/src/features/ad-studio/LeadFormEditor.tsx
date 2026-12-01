import { useId } from 'react';
import { Button } from '@/components/ui/Button';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { msg, useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import type { LeadFormQuestion, LeadFormQuestionType, LeadFormSpec } from '@/types/adStudio';
import { defaultLeadForm, QUALIFYING_KEYS } from './leadFormDefaults';

const TYPE_LABEL: Record<LeadFormQuestionType, string> = {
  full_name: msg('Full name (prefilled by Meta)'),
  phone: msg('Phone (prefilled by Meta)'),
  zip: msg('PIN code (prefilled by Meta)'),
  custom: msg('Your own question'),
};

const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

/**
 * Editable Meta lead form: intro, the list of questions (SBI / ESAF defaults), privacy-policy link and thank-you text.
 * Questions can be edited, reordered, removed and added; the qualifying ones are marked so nobody removes them by accident.
 */
export function LeadFormEditor({
  value,
  onChange,
  problems,
  serverPrivacyUrl,
}: {
  value: LeadFormSpec;
  onChange: (next: LeadFormSpec) => void;
  problems: string[];
  serverPrivacyUrl?: boolean;
}) {
  const t = useT();
  const id = useId();
  const setQuestions = (questions: LeadFormQuestion[]) => onChange({ ...value, questions });
  const patchQuestion = (index: number, patch: Partial<LeadFormQuestion>) => setQuestions(value.questions.map((q, i) => (i === index ? { ...q, ...patch } : q)));
  const move = (index: number, by: -1 | 1) => {
    const next = [...value.questions];
    const [item] = next.splice(index, 1);
    next.splice(index + by, 0, item);
    setQuestions(next);
  };
  const remove = (index: number) => setQuestions(value.questions.filter((_, i) => i !== index));
  const add = () =>
    setQuestions([
      ...value.questions,
      {
        key: `custom_${Date.now().toString(36)}`,
        type: 'custom',
        label: '',
        options: ['Yes', 'No'],
      },
    ]);
  const missingQualifying = QUALIFYING_KEYS.filter((k) => !value.questions.some((q) => q.key === k));

  return (
    <div className="space-y-4 rounded-xl border border-border-strong p-4" aria-label={t('Lead form')} role="group">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="text-label-md font-semibold text-text-primary flex items-center gap-1.5">
            <Icon name="assignment" className="text-[1.125rem] text-primary-container" />
            {t('Lead form')}
          </h4>
          <p className="text-[0.75rem] text-text-tertiary">{t('Sent to Meta as an Instant Form on the Eko Facebook Page. The answers fill in the SBI / ESAF fit.')}</p>
        </div>
        <Button size="xs" variant="ghost" icon="restart_alt" onClick={() => onChange(defaultLeadForm())}>
          {t('Reset to the SBI / ESAF questions')}
        </Button>
      </div>

      <Field label={t('Intro (shown at the top of the form)')} htmlFor={`${id}-intro`}>
        <textarea id={`${id}-intro`} rows={2} maxLength={400} className={textareaCls} value={value.intro} onChange={(e) => onChange({ ...value, intro: e.target.value })} />
      </Field>

      <fieldset className="space-y-2">
        <legend className="text-label-sm font-semibold text-text-primary mb-1">{t('Questions')}</legend>
        <ol className="space-y-2">
          {value.questions.map((q, i) => {
            const qualifying = QUALIFYING_KEYS.includes(q.key);
            return (
              <li key={q.key} className="rounded-lg border border-border-subtle bg-surface-canvas p-3 space-y-2" data-testid="lead-form-question">
                <div className="flex flex-wrap items-start gap-2">
                  <span className="w-6 h-6 rounded-full bg-surface-card-subtle text-text-secondary text-[0.75rem] font-bold flex items-center justify-center shrink-0 mt-1.5">
                    {i + 1}
                  </span>
                  <div className="flex-1 min-w-[12rem] space-y-1">
                    <TextInput
                      aria-label={t('Question {n}', { n: i + 1 })}
                      value={q.label}
                      maxLength={200}
                      invalid={!q.label.trim()}
                      onChange={(e) => patchQuestion(i, { label: e.target.value })}
                    />
                    <div className="flex flex-wrap items-center gap-2 text-[0.6875rem] text-text-tertiary">
                      <span>{t(TYPE_LABEL[q.type])}</span>
                      {qualifying && (
                        <span className="inline-flex items-center gap-0.5 text-status-active font-semibold">
                          <Icon name="verified" className="text-[0.8125rem]" />
                          {t('Used for qualification')}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-0.5 shrink-0">
                    <button
                      type="button"
                      className="p-1 rounded text-text-secondary hover:text-text-primary disabled:opacity-40"
                      disabled={i === 0}
                      onClick={() => move(i, -1)}
                      aria-label={t('Move question {n} up', { n: i + 1 })}
                    >
                      <Icon name="arrow_upward" className="text-[1rem]" />
                    </button>
                    <button
                      type="button"
                      className="p-1 rounded text-text-secondary hover:text-text-primary disabled:opacity-40"
                      disabled={i === value.questions.length - 1}
                      onClick={() => move(i, 1)}
                      aria-label={t('Move question {n} down', { n: i + 1 })}
                    >
                      <Icon name="arrow_downward" className="text-[1rem]" />
                    </button>
                    <button
                      type="button"
                      className="p-1 rounded text-text-secondary hover:text-error"
                      onClick={() => remove(i)}
                      aria-label={t('Remove question {n}', { n: i + 1 })}
                    >
                      <Icon name="delete" className="text-[1rem]" />
                    </button>
                  </div>
                </div>
                {q.type === 'custom' && (
                  <div className="pl-8 flex flex-wrap items-center gap-2">
                    <Select
                      aria-label={t('Answer type for question {n}', {
                        n: i + 1,
                      })}
                      value={q.options ? 'choice' : 'text'}
                      onChange={(e) =>
                        patchQuestion(i, {
                          options: e.target.value === 'choice' ? (q.options ?? ['Yes', 'No']) : undefined,
                        })
                      }
                      className="text-[0.75rem]"
                    >
                      <option value="choice">{t('Pick one answer')}</option>
                      <option value="text">{t('Short written answer')}</option>
                    </Select>
                    {q.options && (
                      <TextInput
                        aria-label={t('Answers for question {n} (comma separated)', { n: i + 1 })}
                        className="flex-1 min-w-[12rem]"
                        value={q.options.join(', ')}
                        onChange={(e) =>
                          patchQuestion(i, {
                            options: e.target.value.split(',').map((o) => o.trimStart()),
                          })
                        }
                      />
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
        <Button size="xs" icon="add" onClick={add}>
          {t('Add a question')}
        </Button>
      </fieldset>
      {missingQualifying.length > 0 && (
        <Notice tone="warning">{t('Some qualification questions were removed, so these leads will show "Check details" until someone calls them.')}</Notice>
      )}

      <div className="grid gap-3 md:grid-cols-2">
        <Field
          label={t('Privacy policy link')}
          htmlFor={`${id}-privacy`}
          required={!serverPrivacyUrl}
          hint={serverPrivacyUrl ? t('Optional: the server has a default privacy link.') : t('Meta needs this on every lead form.')}
        >
          <TextInput
            id={`${id}-privacy`}
            type="url"
            placeholder="https://eko.in/privacy"
            value={value.privacyPolicyUrl}
            invalid={!serverPrivacyUrl && !value.privacyPolicyUrl.trim()}
            onChange={(e) => onChange({ ...value, privacyPolicyUrl: e.target.value })}
          />
        </Field>
        <Field label={t('Thank-you message')} htmlFor={`${id}-thanks`}>
          <TextInput id={`${id}-thanks`} value={value.thankYouText} maxLength={300} onChange={(e) => onChange({ ...value, thankYouText: e.target.value })} />
        </Field>
      </div>
      {problems.length > 0 && (
        <ul className={cn('text-[0.75rem] text-status-paused space-y-0.5')} aria-label={t('Still needed')}>
          {problems.map((p) => (
            <li key={p} className="flex items-center gap-1">
              <Icon name="error" className="text-[0.875rem]" />
              {t(p)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
