import { Field, TextInput } from '@/components/ui/Controls';
import { useT } from '@/i18n/I18nContext';
import type { AgentSettingsPanelProps } from './types';

export interface NumberSpec {
  key: string;
  label: string;
  hint?: string;
  min?: number;
  max?: number;
  step?: number;
}

/** A grid of numeric settings; an untouched value shows the default (and is not sent, so the server default applies). */
export function NumberSettings({
  specs,
  defaults,
  value,
  readOnly,
  onChange,
  idPrefix,
}: AgentSettingsPanelProps & { specs: NumberSpec[]; defaults: Record<string, number>; idPrefix: string }) {
  const t = useT();
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
      {specs.map((s) => {
        const raw = value[s.key] ?? defaults[s.key];
        const id = `${idPrefix}-${s.key}`;
        return (
          <Field key={s.key} label={t(s.label)} htmlFor={id} hint={s.hint ? t(s.hint) : undefined}>
            <TextInput
              id={id}
              type="number"
              min={s.min ?? 0}
              max={s.max}
              step={s.step ?? 1}
              value={raw === undefined || raw === null ? '' : String(raw)}
              disabled={readOnly}
              onChange={(e) => {
                const text = e.target.value;
                const n = Number(text);
                onChange({ ...value, [s.key]: text === '' || !Number.isFinite(n) ? defaults[s.key] : n });
              }}
            />
          </Field>
        );
      })}
    </div>
  );
}

export function SettingsSection({ title, children }: { title: string; children: React.ReactNode }) {
  const t = useT();
  return (
    <fieldset className="space-y-3 rounded-lg border border-border-strong bg-surface-card-subtle p-3">
      <legend className="px-1 text-label-sm text-text-primary font-semibold">{t(title)}</legend>
      {children}
    </fieldset>
  );
}
