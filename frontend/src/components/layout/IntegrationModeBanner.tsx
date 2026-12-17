import { useAuth } from '@/app/AuthContext';
import { Notice } from '@/components/ui/Misc';
import { useWorkspaceMode } from '@/features/live/workspaceMode';
import { useT } from '@/i18n/I18nContext';

/** Wave 0 B5: in a live workspace on a read-only server, say once, on every page, why changes at Meta are unavailable. */
export function useIntegrationReadOnly(): boolean {
  const { me } = useAuth();
  const mode = useWorkspaceMode();
  return mode === 'live' && me?.integrationMode !== 'live';
}

export function IntegrationModeBanner() {
  const t = useT();
  if (!useIntegrationReadOnly()) return null;
  return (
    <div className="mb-4" data-testid="integration-read-only">
      <Notice tone="info" title={t('Read-only integration mode')}>
        {t('NADIA reads your Meta accounts but does not change anything there: no ads, posts, comments, messages or webhook changes. Controls that would change Meta are disabled or refused by the server. An administrator can lift this on the server.')}
      </Notice>
    </div>
  );
}
