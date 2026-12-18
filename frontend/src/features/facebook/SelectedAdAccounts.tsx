import { useState } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { FACEBOOK_QUERY_PREFIX, facebookService } from '@/services/facebook';
import type { AdAccountEnvironment, FacebookBusiness } from '@/types/facebook';

const ENVIRONMENT_TONE: Record<AdAccountEnvironment, 'active' | 'amber' | 'neutral'> = {
  production: 'active', sandbox: 'amber', unlabelled: 'neutral',
};

/** P1-24: the ad accounts this workspace uses. Reads cover every account here; each ad is published to exactly one of them.
 * An account can belong to one workspace only; the label is the Admin's own (production or sandbox) and changes no check. */
export function SelectedAdAccounts({ business, canManage }: { business: FacebookBusiness; canManage: boolean }) {
  const t = useT();
  const toast = useToast();
  const selected = business.selectedAdAccounts ?? [];
  const available = business.adAccounts.filter((a) => !selected.some((s) => s.id === a.id));
  const [choice, setChoice] = useState('');
  const [environment, setEnvironment] = useState<'production' | 'sandbox'>('sandbox');
  const onError = (error: Error) => toast({ tone: 'error', title: t('Ad accounts'), description: error.message });
  const add = useMutation((id: string, env: 'production' | 'sandbox') => facebookService.selectAdAccount(id, env), {
    invalidate: [FACEBOOK_QUERY_PREFIX], onSuccess: () => setChoice(''), onError,
  });
  const remove = useMutation((id: string) => facebookService.removeAdAccount(id), { invalidate: [FACEBOOK_QUERY_PREFIX], onError });
  const label = (env: AdAccountEnvironment) => (env === 'production' ? t('Production') : env === 'sandbox' ? t('Sandbox') : t('Unlabelled'));

  if (!business.adAccountId) return null;
  return (
    <section className="space-y-2" data-testid="selected-ad-accounts" aria-label={t('Ad accounts')}>
      <h4 className="text-body-sm font-semibold">{t('Ad accounts')}</h4>
      <ul className="space-y-1">
        {selected.map((a) => (
          <li key={a.id} className="flex flex-wrap items-center gap-2 text-body-sm" data-testid={`ad-account-${a.id}`}>
            <span>{a.name}</span>
            <Badge tone={ENVIRONMENT_TONE[a.environment]}>{label(a.environment)}</Badge>
            {a.isDefault && <Badge>{t('Default')}</Badge>}
            {canManage && !a.isDefault && (
              <>
                <Button variant="ghost" size="sm" loading={add.isPending}
                  onClick={() => void add.mutate(a.id, a.environment === 'production' ? 'sandbox' : 'production')}>
                  {a.environment === 'production' ? t('Label as sandbox') : t('Label as production')}
                </Button>
                <Button variant="ghost" size="sm" loading={remove.isPending}
                  onClick={() => void remove.mutate(a.id)}>{t('Stop using')}</Button>
              </>
            )}
          </li>
        ))}
      </ul>
      {canManage && available.length > 0 && (
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-body-sm">{t('Add an ad account')}
            <select className="mt-1 block rounded-md border-border-strong bg-surface-canvas" value={choice}
              onChange={(event) => setChoice(event.target.value)}>
              <option value="">{t('Select an ad account')}</option>
              {available.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </label>
          <label className="text-body-sm">{t('Label')}
            <select className="mt-1 block rounded-md border-border-strong bg-surface-canvas" value={environment}
              onChange={(event) => setEnvironment(event.target.value as 'production' | 'sandbox')}>
              <option value="sandbox">{t('Sandbox')}</option>
              <option value="production">{t('Production')}</option>
            </select>
          </label>
          <Button variant="secondary" disabled={!choice} loading={add.isPending}
            onClick={() => void add.mutate(choice, environment)}>{t('Add ad account')}</Button>
        </div>
      )}
      <p className="text-caption text-text-secondary">
        {t('Reports read every account listed here. Each ad is published to one account, chosen when the ad is created. The label is yours: it does not change what NADIA may do.')}
      </p>
    </section>
  );
}
