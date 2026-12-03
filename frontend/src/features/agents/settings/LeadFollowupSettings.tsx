import { useMemo, useState } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Checkbox, Field, Select, TextInput } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { workspaceService } from '@/services/workspace';
import type { AgentSettingsPanelProps } from './types';

type Lang = 'en' | 'hi';
type Templates = {
  ask_missing: Record<Lang, string>;
  esaf_pitch: Record<Lang, string>;
  reminder_prefix: Record<Lang, string>;
  fields: Record<Lang, Record<'pincode' | 'education' | 'investment', string>>;
  and: Record<Lang, string>;
  name_fallback: Record<Lang, string>;
};

/** Same defaults as the server (`app/agents/lead_followup.py`); the server's copy wins once saved. */
export const LEAD_FOLLOWUP_DEFAULT_TEMPLATES: Templates = {
  ask_missing: {
    en: 'Hi {name}, thank you for your interest in becoming an SBI Kiosk (CSP) partner with Eko. To check if you are eligible, please share {missing}.',
    hi: 'नमस्ते {name}, Eko के साथ SBI कियोस्क (CSP) पार्टनर बनने में रुचि दिखाने के लिए धन्यवाद। आपकी पात्रता जाँचने के लिए कृपया {missing} बताएं।',
  },
  esaf_pitch: {
    en: "Hi {name}, the SBI kiosk model may not fit right now, but ESAF Small Finance Bank's zero-investment banking correspondent model could. Would you like to know more?",
    hi: 'नमस्ते {name}, अभी SBI कियोस्क मॉडल आपके लिए सही नहीं बैठ रहा, लेकिन ESAF स्मॉल फाइनेंस बैंक का बिना निवेश वाला बैंकिंग कॉरेस्पॉन्डेंट मॉडल आपके लिए सही हो सकता है। क्या आप इसके बारे में और जानना चाहेंगे?',
  },
  reminder_prefix: { en: 'Reminder: ', hi: 'याद दिला रहे हैं: ' },
  fields: {
    en: { pincode: 'your area PIN code', education: 'your highest education', investment: 'whether you can invest the minimum amount' },
    hi: { pincode: 'अपने इलाके का पिन कोड', education: 'अपनी सबसे ऊँची पढ़ाई', investment: 'क्या आप न्यूनतम राशि निवेश कर सकते हैं' },
  },
  and: { en: ' and ', hi: ' और ' },
  name_fallback: { en: 'there', hi: 'जी' },
};

const LANGS: Lang[] = ['hi', 'en'];
const FIELD_KEYS = ['pincode', 'education', 'investment'] as const;

function mergeTemplates(raw: unknown): Templates {
  const given = (raw && typeof raw === 'object' ? raw : {}) as Partial<Record<keyof Templates, unknown>>;
  const out = structuredClone(LEAD_FOLLOWUP_DEFAULT_TEMPLATES);
  for (const key of Object.keys(out) as (keyof Templates)[]) {
    const value = given[key];
    if (value && typeof value === 'object') Object.assign(out[key], value);
  }
  return out;
}

/** `{placeholder}` substitution like the server: unknown placeholders stay visible. */
export function renderTemplate(template: string, values: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (m, key: string) => values[key] ?? m).trim();
}

export function previewMessages(templates: Templates, lang: Lang) {
  const f = templates.fields[lang];
  const missing = `${f.pincode}${templates.and[lang]}${f.education}`;
  const ask = renderTemplate(templates.ask_missing[lang], { name: 'Sunita', missing });
  return {
    ask,
    reminder: templates.reminder_prefix[lang] + ask,
    esaf: renderTemplate(templates.esaf_pitch[lang], { name: templates.name_fallback[lang] }),
  };
}

const textareaClass =
  'mt-1 w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:border-border-focused';

/** Lead follow-up: message templates (Hindi + English) with a live preview, callers for hand-overs, language and window. */
export function LeadFollowupSettings({ value, onChange, readOnly }: AgentSettingsPanelProps) {
  const t = useT();
  const templates = useMemo(() => mergeTemplates(value.templates), [value.templates]);
  const callers = Array.isArray(value.callers) ? (value.callers as string[]) : [];
  const team = useQuery('workspace:team', workspaceService.team);
  const [previewLang, setPreviewLang] = useState<Lang>(value.defaultLanguage === 'en' ? 'en' : 'hi');
  const preview = previewMessages(templates, previewLang);

  const set = (patch: Record<string, unknown>) => onChange({ ...value, ...patch });
  const setTemplate = (mutate: (draft: Templates) => void) => {
    const next = structuredClone(templates);
    mutate(next);
    set({ templates: next });
  };
  const toggleCaller = (id: string, on: boolean) => set({ callers: on ? [...callers.filter((c) => c !== id), id] : callers.filter((c) => c !== id) });
  const active = (team.data ?? []).filter((m) => m.status === 'active' && m.access !== 'Viewer');

  return (
    <fieldset className="space-y-4" data-testid="settings-lead_followup">
      <legend className="text-label-sm text-text-primary font-semibold mb-1">{t('Lead follow-up')}</legend>
      <Notice tone="info">
        {t('No AI: messages come from these templates. Instagram DMs are only proposed when the DM permission is granted; otherwise the team gets a call task. Every DM needs approval.')}
      </Notice>
      <div className="grid grid-cols-2 gap-2">
        <Field label={t('Default language')} htmlFor="lf-lang" hint={t('Used when the lead wrote nothing in Hindi or English.')}>
          <Select id="lf-lang" value={value.defaultLanguage === 'en' ? 'en' : 'hi'} disabled={readOnly} onChange={(e) => set({ defaultLanguage: e.target.value })}>
            <option value="hi">{t('Hindi')}</option>
            <option value="en">{t('English')}</option>
          </Select>
        </Field>
        <Field label={t('Follow up leads from the last (days)')} htmlFor="lf-lookback">
          <TextInput
            id="lf-lookback"
            type="number"
            min={1}
            max={365}
            value={String(value.lookbackDays ?? 30)}
            disabled={readOnly}
            onChange={(e) => set({ lookbackDays: Math.max(1, Number(e.target.value) || 1) })}
          />
        </Field>
      </div>

      <div>
        <p className="text-label-sm text-text-primary font-semibold mb-1">{t('Callers (round-robin for hand-overs)')}</p>
        {team.status === 'loading' && <p className="text-body-sm text-text-tertiary">{t('Loading…')}</p>}
        {active.length === 0 && team.status !== 'loading' && <p className="text-body-sm text-text-tertiary">{t('No active team members.')}</p>}
        <div className="space-y-1.5" role="group" aria-label={t('Callers')}>
          {active.map((m) => (
            <div key={m.id} className={readOnly ? 'pointer-events-none opacity-70' : undefined}>
              <Checkbox checked={callers.includes(m.id)} onChange={(on) => toggleCaller(m.id, on)} label={`${m.name} · ${m.role}`} />
            </div>
          ))}
        </div>
        {callers.length === 0 && <p className="mt-1 text-[0.75rem] text-text-tertiary">{t('No callers: qualified leads are marked export ready but not assigned.')}</p>}
      </div>

      <div className="space-y-3">
        <p className="text-label-sm text-text-primary font-semibold">{t('Message templates')}</p>
        <p className="text-[0.75rem] text-text-tertiary">{t('Placeholders: {name} (first name, Instagram leads only) and {missing} (the details still missing).', {})}</p>
        {LANGS.map((lang) => (
          <div key={lang} className="space-y-2 rounded-lg border border-border-strong p-3">
            <Badge tone="neutral">{lang === 'hi' ? t('Hindi') : t('English')}</Badge>
            <label className="block">
              <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t('Ask for missing details')}</span>
              <textarea
                className={textareaClass}
                rows={3}
                aria-label={t('Ask for missing details ({lang})', { lang })}
                value={templates.ask_missing[lang]}
                disabled={readOnly}
                onChange={(e) => setTemplate((d) => void (d.ask_missing[lang] = e.target.value))}
              />
            </label>
            <label className="block">
              <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t('ESAF pitch')}</span>
              <textarea
                className={textareaClass}
                rows={3}
                aria-label={t('ESAF pitch ({lang})', { lang })}
                value={templates.esaf_pitch[lang]}
                disabled={readOnly}
                onChange={(e) => setTemplate((d) => void (d.esaf_pitch[lang] = e.target.value))}
              />
            </label>
            <Field label={t('Reminder prefix')} htmlFor={`lf-reminder-${lang}`}>
              <TextInput
                id={`lf-reminder-${lang}`}
                value={templates.reminder_prefix[lang]}
                disabled={readOnly}
                onChange={(e) => setTemplate((d) => void (d.reminder_prefix[lang] = e.target.value))}
              />
            </Field>
            <div className="grid gap-2 sm:grid-cols-3">
              {FIELD_KEYS.map((f) => (
                <Field key={f} label={{ pincode: t('PIN code wording'), education: t('Education wording'), investment: t('Investment wording') }[f]} htmlFor={`lf-${f}-${lang}`}>
                  <TextInput
                    id={`lf-${f}-${lang}`}
                    value={templates.fields[lang][f]}
                    disabled={readOnly}
                    onChange={(e) => setTemplate((d) => void (d.fields[lang][f] = e.target.value))}
                  />
                </Field>
              ))}
            </div>
          </div>
        ))}
      </div>

      <div className="rounded-lg border border-border-strong bg-surface-card-subtle p-3 space-y-2" data-testid="lf-preview">
        <div className="flex items-center justify-between gap-2">
          <p className="text-label-sm text-text-primary font-semibold">{t('Preview')}</p>
          <Select aria-label={t('Preview language')} value={previewLang} onChange={(e) => setPreviewLang(e.target.value as Lang)} className="w-auto">
            <option value="hi">{t('Hindi')}</option>
            <option value="en">{t('English')}</option>
          </Select>
        </div>
        <p className="text-[0.75rem] text-text-tertiary">{t('Asking for PIN code and education:')}</p>
        <p className="text-body-sm text-text-primary whitespace-pre-line">{preview.ask}</p>
        <p className="text-[0.75rem] text-text-tertiary">{t('Reminder after 24 h / 72 h:')}</p>
        <p className="text-body-sm text-text-primary whitespace-pre-line">{preview.reminder}</p>
        <p className="text-[0.75rem] text-text-tertiary">{t('ESAF pitch (ad lead, no name):')}</p>
        <p className="text-body-sm text-text-primary whitespace-pre-line">{preview.esaf}</p>
      </div>
    </fieldset>
  );
}
