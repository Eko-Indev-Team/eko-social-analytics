import { Button } from '@/components/ui/Button';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import { FACEBOOK_QUERY_PREFIX, facebookService } from '@/services/facebook';
import type { FacebookBusiness } from '@/types/facebook';
import { formatFbDateTime } from './facebookMeta';

/** What each refresh error means for the person, in plain words (codes come from the server). */
function errorText(t: (key: string) => string, code: string): string {
  switch (code) {
    case 'permission_missing': return t('NADIA lacks the lead permission (leads_retrieval) for this Page. Reconnect Facebook and grant it.');
    case 'page_token_unavailable': return t('The selected Page needs to be reconnected before its forms can be read.');
    case 'token_expired': return t('The Page authorization expired. Reconnect Facebook.');
    case 'meta_error': return t('Meta did not answer the last form check. The forms already known are kept.');
    case 'pagination_incomplete': return t('This Page has more forms than NADIA reads at once. The forms read so far are kept.');
    default: return t('The last form check did not complete. The forms already known are kept.');
  }
}

/**
 * ADS-OAUTH-3 — the selected Page's Instant Forms: how many NADIA knows, when Meta was last asked, what went wrong, and
 * the stored leads of these forms (all of them, and how many are assigned to no stored ad). Admins can ask for a new
 * check; it only reads from Meta, so it stays available in read-only mode.
 */
export function LeadFormsPanel({ business, canManage, demo }: { business: FacebookBusiness; canManage: boolean; demo: boolean }) {
  const t = useT();
  const toast = useToast();
  const refresh = useMutation(() => facebookService.refreshLeadForms(), {
    invalidate: [FACEBOOK_QUERY_PREFIX],
    onError: (error: Error) => toast({ tone: 'error', title: t('Lead forms'), description: error.message }),
  });
  const status = business.formsStatus;
  if (!business.pageId || (!status && business.forms.length === 0)) return null;
  const forms = business.forms;
  const active = forms.filter((form) => !form.missingSince);
  return (
    <div className="space-y-1" data-testid="lead-forms-panel">
      <p className="text-body-sm text-text-secondary">
        {t('Instant Forms')}: {formatNumber(status?.total ?? forms.length)}
        {active.length > 0 && <> ({active.map((form) => form.name).join(', ')})</>}
      </p>
      {status && status.missing > 0 && (
        <p className="text-body-sm text-text-secondary" data-testid="lead-forms-missing">
          {t('No longer listed by Meta (kept with their leads)')}: {formatNumber(status.missing)}
        </p>
      )}
      {status && (
        <p className="text-body-sm text-text-secondary" data-testid="lead-forms-refreshed">
          {t('Forms last checked')}: {status.lastRefreshedAt ? formatFbDateTime(status.lastRefreshedAt) : t('Not yet')}
        </p>
      )}
      {status?.lastError && (
        <p className="text-body-sm text-status-paused" role="status" data-testid="lead-forms-error">
          {errorText(t, status.lastError)}
        </p>
      )}
      {status && (
        <p className="text-body-sm text-text-secondary" data-testid="lead-forms-leads">
          {t('Leads stored from these forms')}: {formatNumber(status.storedLeads)}
          {status.unattributedLeads > 0 && <> · {t('not linked to an ad')}: {formatNumber(status.unattributedLeads)}</>}
          {status.pendingLeadEvents > 0 && <> · {t('waiting for form check')}: {formatNumber(status.pendingLeadEvents)}</>}
        </p>
      )}
      {status && status.insightsLeads !== undefined && (
        <p className="text-body-sm text-text-secondary" data-testid="lead-forms-counts">
          {t('Meta-attributed')}: {formatNumber(status.verifiedAttributedLeads ?? 0)}
          {' · '}{t('In Meta ad reports')}: {formatNumber(status.insightsLeads)}
          {' · '}{t('People (by mobile)')}: {formatNumber(status.uniquePeople ?? 0)}
          {(status.leadsWithoutMobile ?? 0) > 0 && <> · {t('no mobile, not de-duplicated')}: {formatNumber(status.leadsWithoutMobile ?? 0)}</>}
          {status.storedLeads - status.unattributedLeads > status.insightsLeads && (
            <> · {t("Meta's ad reports have not caught up yet")}</>
          )}
        </p>
      )}
      {canManage && !demo && business.status === 'connected' && (
        <Button variant="ghost" loading={refresh.isPending} onClick={() => void refresh.mutate()}>{t('Check for new forms')}</Button>
      )}
    </div>
  );
}
