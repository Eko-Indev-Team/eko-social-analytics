import { Field, TextInput } from '@/components/ui/Controls';
import { useT } from '@/i18n/I18nContext';
import { NumberSettings, SettingsSection } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

/** Defaults mirror `backend/app/agents/content_scheduler.py` and `content_slots.py` (the server fills in any key that is missing). */
const NUMBER_DEFAULTS = { lookbackDays: 90 };
const PER_WEEK_DEFAULTS: Record<string, number> = { instagram: 4, facebook: 3 };
const SLOT_DEFAULTS: Record<string, string[]> = {
  instagram: ['tue 19:00', 'thu 19:00', 'sat 11:00', 'sun 18:00'],
  facebook: ['mon 13:00', 'wed 13:00', 'fri 18:00'],
};
const SLOT_RE = /^(mon|tue|wed|thu|fri|sat|sun)\s+([01]?\d|2[0-3]):[0-5]\d$/i;
const PLATFORMS = [
  { key: 'instagram', label: 'Instagram' },
  { key: 'facebook', label: 'Facebook Page' },
];

const record = (v: unknown): Record<string, unknown> => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {});

export function parseSlots(text: string): { slots: string[]; invalid: string[] } {
  const parts = text.split(/[,\n]/).map((s) => s.trim().toLowerCase().replace(/\s+/g, ' ')).filter(Boolean);
  return { slots: parts.filter((p) => SLOT_RE.test(p)), invalid: parts.filter((p) => !SLOT_RE.test(p)) };
}

/** Posts per week, default slots and the history rule: the Weekly content calendar's settings (it decides when to post). */
export function PostingSlotsFields({ value, onChange, readOnly, idPrefix = 'cc' }: AgentSettingsPanelProps & { idPrefix?: string }) {
  const t = useT();
  const set = (patch: Record<string, unknown>) => onChange({ ...value, ...patch });
  const perWeek = { ...PER_WEEK_DEFAULTS, ...(record(value.postsPerWeek) as Record<string, number>) };
  const slots = { ...SLOT_DEFAULTS, ...(record(value.defaultSlots) as Record<string, string[]>) };
  return (
    <>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {PLATFORMS.map((p) => (
          <Field key={p.key} label={t('{platform}: posts per week', { platform: t(p.label) })} htmlFor={`${idPrefix}-per-week-${p.key}`}>
            <TextInput
              id={`${idPrefix}-per-week-${p.key}`}
              type="number"
              min={0}
              max={21}
              value={String(perWeek[p.key] ?? 0)}
              disabled={readOnly}
              onChange={(e) => set({ postsPerWeek: { ...perWeek, [p.key]: Math.min(21, Math.max(0, Number(e.target.value) || 0)) } })}
            />
          </Field>
        ))}
      </div>
      {PLATFORMS.map((p) => {
        const parsed = parseSlots((slots[p.key] ?? []).join(', '));
        return (
          <Field
            key={p.key}
            label={t('{platform}: default slots (IST)', { platform: t(p.label) })}
            htmlFor={`${idPrefix}-slots-${p.key}`}
            hint={t('Used when there is not enough past engagement. For example "tue 19:00, sat 11:00".')}
            error={parsed.invalid.length ? t('Not a slot: {value}', { value: parsed.invalid.join(', ') }) : undefined}
          >
            <TextInput
              id={`${idPrefix}-slots-${p.key}`}
              defaultValue={(slots[p.key] ?? []).join(', ')}
              disabled={readOnly}
              onBlur={(e) => set({ defaultSlots: { ...slots, [p.key]: parseSlots(e.target.value).slots } })}
            />
          </Field>
        );
      })}
      <NumberSettings
        idPrefix={idPrefix}
        value={value}
        onChange={onChange}
        readOnly={readOnly}
        defaults={{ minPostsForSlots: 8 }}
        specs={[{ key: 'minPostsForSlots', label: 'Posts needed before using history', min: 1, max: 100 }]}
      />
    </>
  );
}

/** Content scheduler: history window and the media library. Captions come from the Creative studio (approved
 *  write_post_caption actions); the times come from the Weekly content calendar (its approved plan, else its slots). */
export function ContentSchedulerSettings({ value, onChange, readOnly }: AgentSettingsPanelProps) {
  const t = useT();
  const set = (patch: Record<string, unknown>) => onChange({ ...value, ...patch });
  const library = Array.isArray(value.mediaLibrary) ? (value.mediaLibrary as { url: string; type?: string }[]) : [];

  return (
    <div className="space-y-3" data-testid="settings-content_scheduler">
      <SettingsSection title="Posting calendar">
        <p className="text-[0.75rem] text-text-tertiary">
          {t('Posting times come from the Weekly content calendar: its approved plan, else its slots. Change posts per week and slots there.')}
        </p>
        <NumberSettings
          idPrefix="cs"
          value={value}
          onChange={onChange}
          readOnly={readOnly}
          defaults={NUMBER_DEFAULTS}
          specs={[{ key: 'lookbackDays', label: 'Engagement history (days)', min: 14, max: 180, hint: 'Posts from this many days rank the best times and the post to reuse.' }]}
        />
      </SettingsSection>

      <p className="text-[0.75rem] text-text-tertiary">
        {t('Captions are written by the Creative studio: a post goes out only with a caption a person approved there. Until then the slot waits (the Ops watchdog flags it when the Creative studio is off). No AI is used here.')}
      </p>

      <SettingsSection title="Media library">
        <Field
          label={t('Picture and video links for Instagram drafts')}
          htmlFor="cs-media"
          hint={t('One public https:// link per line (videos end in .mp4). Without an unused link, a gap becomes a task for the team.')}
        >
          <textarea
            id="cs-media"
            defaultValue={library.map((m) => m.url).join('\n')}
            disabled={readOnly}
            rows={3}
            onBlur={(e) =>
              set({
                mediaLibrary: e.target.value
                  .split('\n')
                  .map((s) => s.trim())
                  .filter((s) => s.startsWith('https://'))
                  .map((url) => ({ url, type: /\.(mp4|mov)(\?|$)/i.test(url) ? 'video' : 'image' })),
              })
            }
            className="w-full px-3 py-2 bg-surface-card border border-border-strong rounded-lg text-sm text-text-primary font-mono-code focus:outline-none focus:border-border-focused"
          />
        </Field>
      </SettingsSection>
    </div>
  );
}
