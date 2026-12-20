import { useState } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { DetailedTargeting, InterestSearch } from '@/types/adStudio';

/** P1-10: interests and behaviours from Meta's targeting search, sent as flexible_spec ids. Never exclusions. */
export function AudiencePicker({ value, onChange, restricted }: { value: DetailedTargeting[]; onChange: (v: DetailedTargeting[]) => void; restricted: boolean }) {
  const t = useT();
  const [q, setQ] = useState('');
  const [kind, setKind] = useState<DetailedTargeting['kind']>('interests');
  const [found, setFound] = useState<InterestSearch | null>(null);
  const search = useMutation(adStudioService.interests, { onSuccess: setFound });
  const chosen = new Set(value.map((v) => `${v.kind}:${v.id}`));
  if (restricted)
    return (
      <p className="text-body-sm text-text-secondary" data-testid="audience-restricted">
        {t('Interests and behaviours are not available for a special ad category ad.')}
      </p>
    );
  return (
    <div className="space-y-2" data-testid="audience-picker">
      <div className="flex flex-wrap items-end gap-2">
        <Field label={t('Interests and behaviours (optional)')} htmlFor="t-interest-q">
          <TextInput id="t-interest-q" value={q} maxLength={100} onChange={(e) => setQ(e.target.value)} />
        </Field>
        <Field label={t('Search in')} htmlFor="t-interest-kind">
          <Select id="t-interest-kind" value={kind} onChange={(e) => setKind(e.target.value as DetailedTargeting['kind'])}>
            <option value="interests">{t('Interests')}</option>
            <option value="behaviors">{t('Behaviours')}</option>
          </Select>
        </Field>
        <Button variant="secondary" disabled={q.trim().length < 2 || search.isPending} onClick={() => void search.mutate(q, kind)}>
          {t('Search')}
        </Button>
      </div>
      {found && !found.available && (
        <p className="text-body-sm text-text-secondary" data-testid="audience-unavailable">
          {found.note}
        </p>
      )}
      {found?.available && (
        <ul className="space-y-1" data-testid="audience-results">
          {found.results.length === 0 && <li className="text-body-sm text-text-secondary">{t('No matches')}</li>}
          {found.results.map((r) => (
            <li key={`${r.kind}:${r.id}`} className="flex items-center justify-between gap-2 text-body-sm">
              <span>
                {r.name} <span className="text-text-tertiary">{r.path.slice(0, -1).join(' › ')}</span>
              </span>
              <Button size="sm" variant="ghost" disabled={chosen.has(`${r.kind}:${r.id}`) || value.length >= 50}
                onClick={() => onChange([...value, { kind: r.kind, id: r.id, name: r.name }])}>
                {t('Add')}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {value.length > 0 && (
        <div className="flex flex-wrap gap-2" data-testid="audience-chosen">
          {value.map((v) => (
            <button key={`${v.kind}:${v.id}`} type="button" onClick={() => onChange(value.filter((x) => !(x.kind === v.kind && x.id === v.id)))}
              aria-label={`${t('Remove')} ${v.name}`}>
              <Badge tone="neutral">{v.name} ×</Badge>
            </button>
          ))}
        </div>
      )}
      <p className="text-[0.75rem] text-text-tertiary">{t('People who match any one of these are reached, within the places chosen above.')}</p>
    </div>
  );
}
