import { useMemo, useState } from 'react';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { msg, useT } from '@/i18n/I18nContext';
import { ENGAGEMENT_DEFAULT_TEMPLATES, type ResponderIntent, type ResponderLang, type ResponderTemplates } from './engagementTemplates';
import type { AgentSettingsPanelProps } from './types';

export { ENGAGEMENT_DEFAULT_TEMPLATES } from './engagementTemplates';

export const INTENT_LABEL: Record<ResponderIntent, string> = {
  application: msg('Application / interest'),
  eligibility: msg('Eligibility question'),
  product: msg('Product / commission question'),
  location: msg('Location question'),
  positive_feedback: msg('Positive feedback'),
  complaint: msg('Complaint (draft for a person only)'),
};
const LANG_LABEL: Record<ResponderLang, string> = { en: msg('English'), hinglish: msg('Hinglish'), hi: msg('Hindi') };
const INTENTS = Object.keys(ENGAGEMENT_DEFAULT_TEMPLATES) as ResponderIntent[];
const LANGS: ResponderLang[] = ['hinglish', 'hi', 'en'];

export function mergeResponderTemplates(raw: unknown): ResponderTemplates {
  const out = structuredClone(ENGAGEMENT_DEFAULT_TEMPLATES);
  const given = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  for (const intent of INTENTS) {
    const langs = given[intent];
    if (!langs || typeof langs !== 'object') continue;
    for (const lang of LANGS) {
      const text = (langs as Record<string, unknown>)[lang];
      if (typeof text === 'string' && text.trim()) out[intent][lang] = text;
    }
  }
  return out;
}

const textareaClass =
  'mt-1 w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:border-border-focused';

/** Engagement responder: FAQ reply templates per intent and language, plus the reply cap and confidence threshold. */
export function EngagementResponderSettings({ value, onChange, readOnly }: AgentSettingsPanelProps) {
  const t = useT();
  const templates = useMemo(() => mergeResponderTemplates(value.templates), [value.templates]);
  const [intent, setIntent] = useState<ResponderIntent>('application');
  const set = (patch: Record<string, unknown>) => onChange({ ...value, ...patch });
  const num = (key: string, fallback: number) => (typeof value[key] === 'number' ? (value[key] as number) : fallback);

  return (
    <fieldset className="space-y-4" data-testid="settings-engagement_responder">
      <legend className="text-label-sm text-text-primary font-semibold mb-1">{t('Engagement responder')}</legend>
      <Notice tone="info">
        {t('No AI: replies come from these templates, in the comment’s language. Every public reply waits for approval; complaints and unclear comments always go to a person as a task.')}
      </Notice>
      <div className="grid grid-cols-3 gap-2">
        <Field label={t('Replies per day (max)')} htmlFor="er-cap">
          <TextInput id="er-cap" type="number" min={0} value={String(num('daily_reply_cap', 40))} disabled={readOnly}
            onChange={(e) => set({ daily_reply_cap: Math.max(0, Math.round(Number(e.target.value) || 0)) })} />
        </Field>
        <Field label={t('Min. confidence to reply')} htmlFor="er-conf" hint={t('Below this, a person gets a task.')}>
          <TextInput id="er-conf" type="number" min={0} max={1} step={0.05} value={String(num('min_confidence', 0.6))} disabled={readOnly}
            onChange={(e) => set({ min_confidence: Math.min(1, Math.max(0, Number(e.target.value) || 0)) })} />
        </Field>
        <Field label={t('Look back (days)')} htmlFor="er-lookback">
          <TextInput id="er-lookback" type="number" min={1} max={60} value={String(num('lookback_days', 7))} disabled={readOnly}
            onChange={(e) => set({ lookback_days: Math.max(1, Math.round(Number(e.target.value) || 1)) })} />
        </Field>
      </div>
      <div className="space-y-2">
        <Field label={t('FAQ templates for')} htmlFor="er-intent" hint={t('Placeholder: {name} (the commenter’s name or handle).', {})}>
          <Select id="er-intent" value={intent} onChange={(e) => setIntent(e.target.value as ResponderIntent)}>
            {INTENTS.map((i) => (
              <option key={i} value={i}>
                {t(INTENT_LABEL[i])}
              </option>
            ))}
          </Select>
        </Field>
        {LANGS.map((lang) => (
          <label key={lang} className="block">
            <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t(LANG_LABEL[lang])}</span>
            <textarea
              className={textareaClass}
              rows={3}
              aria-label={t('Template {intent} ({lang})', { intent: t(INTENT_LABEL[intent]), lang: t(LANG_LABEL[lang]) })}
              value={templates[intent][lang]}
              disabled={readOnly}
              onChange={(e) => {
                const next = structuredClone(templates);
                next[intent][lang] = e.target.value;
                set({ templates: next });
              }}
            />
          </label>
        ))}
        <p className="text-[0.75rem] text-text-tertiary">{t('Spam is hidden (with approval), never answered. An empty template falls back to the default.')}</p>
      </div>
    </fieldset>
  );
}
