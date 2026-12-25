import { Field, TextInput } from '@/components/ui/Controls';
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
export const LANG_LABEL: Record<ResponderLang, string> = { en: msg('English'), hinglish: msg('Hinglish'), hi: msg('Hindi') };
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

/** Engagement responder: the reply cap and confidence threshold. Its FAQ templates live in its own knowledge base. */
export function EngagementResponderSettings({ value, onChange, readOnly }: AgentSettingsPanelProps) {
  const t = useT();
  const set = (patch: Record<string, unknown>) => onChange({ ...value, ...patch });
  const num = (key: string, fallback: number) => (typeof value[key] === 'number' ? (value[key] as number) : fallback);

  return (
    <fieldset className="space-y-4" data-testid="settings-engagement_responder">
      <legend className="text-label-sm text-text-primary font-semibold mb-1">{t('Engagement responder')}</legend>
      <Notice tone="info">
        {t('No AI: replies come from the agent’s FAQ templates, in the comment’s language. Every public reply waits for approval; complaints and unclear comments always go to a person as a task.')}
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
      <p className="text-[0.75rem] text-text-tertiary">
        {t('The FAQ reply templates (per intent and language) are in this agent’s Knowledge base below. Spam is hidden (with approval), never answered.')}
      </p>
    </fieldset>
  );
}
