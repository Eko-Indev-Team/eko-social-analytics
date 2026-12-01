import { useState, type ReactNode } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Button, LinkButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { EmptyState } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useT } from '@/i18n/I18nContext';
import { connectUrlOf, facebookService } from '@/services/facebook';
import type { FacebookPage, FacebookStatus } from '@/types/facebook';
import { FACEBOOK_SETUP_GUIDE_URL, type FacebookUiState } from './facebookMeta';

/** Starts Facebook Login for Business: asks the server for the official URL and sends the browser there. */
export function useFacebookConnect() {
  const t = useT();
  const toast = useToast();
  const [connecting, setConnecting] = useState(false);
  const connect = async () => {
    setConnecting(true);
    try {
      const url = connectUrlOf(await facebookService.connectUrl());
      if (!/^https:\/\//i.test(url)) throw new Error(t('The server did not return a Facebook login link.'));
      window.location.assign(url);
    } catch (e) {
      setConnecting(false);
      toast({
        tone: 'error',
        title: t('Could not start the Facebook connection'),
        description: e instanceof Error ? e.message : String(e),
      });
    }
  };
  return { connect, connecting };
}

/** Owners and admins connect and disconnect Pages (the server's `canManage` wins when it sends one). */
export function useCanManageFacebook(status: FacebookStatus | undefined) {
  const { can } = useAuth();
  return status?.canManage ?? can('accounts:manage');
}

export function SetupGuideLink({ className }: { className?: string }) {
  const t = useT();
  return (
    <a
      href={FACEBOOK_SETUP_GUIDE_URL}
      target="_blank"
      rel="noopener noreferrer"
      className={className ?? 'inline-flex items-center gap-0.5 font-semibold text-text-primary hover:underline'}
    >
      {t('Setup guide')} <Icon name="arrow_outward" className="text-[0.875rem]" />
    </a>
  );
}

/**
 * Full-size state for a Facebook screen when there is no usable Page: not set up, not connected, waiting for Meta
 * permission, or login expired. Never shows numbers.
 */
export function FacebookPageGate({
  state,
  page,
  status,
  className,
}: {
  state: Exclude<FacebookUiState, 'connected'>;
  page?: FacebookPage;
  status?: FacebookStatus;
  className?: string;
}) {
  const t = useT();
  const canManage = useCanManageFacebook(status);
  const { connect, connecting } = useFacebookConnect();

  let icon = 'link_off';
  let title = '';
  let description: ReactNode = null;
  let action: ReactNode = null;

  if (state === 'not_configured') {
    icon = 'settings';
    title = t('Facebook is not set up on this server');
    description = (
      <>
        {canManage
          ? t('The server has no Facebook app settings yet (FACEBOOK_APP_ID and FACEBOOK_APP_SECRET). Add them, then connect the Page.')
          : t('The server has no Facebook app settings yet. Ask an Owner or Admin to set them up.')}{' '}
        <SetupGuideLink />
      </>
    );
  } else if (state === 'not_connected') {
    icon = 'link_off';
    title = t('No Facebook Page connected');
    description = (
      <>
        {canManage
          ? t('Connect the Eko Facebook Page to see its followers, posts and comments here.')
          : t('Ask an Owner or Admin to connect the Eko Facebook Page.')}{' '}
        <SetupGuideLink />
      </>
    );
    action = (
      <LinkButton to="/accounts" variant="primary" icon="add_link">
        {t('Go to accounts')}
      </LinkButton>
    );
  } else if (state === 'action_required') {
    icon = 'hourglass_top';
    title = t('Waiting for Meta permission');
    description = (
      <>
        {t('{name} is connected, but Meta has not granted the Page permissions yet. Numbers appear here as soon as it does.', {
          name: page?.name ?? t('The Page'),
        })}
        {page?.missingScopes && page.missingScopes.length > 0 && <span className="block mt-1 font-mono text-[0.75rem]">{page.missingScopes.join(', ')}</span>}{' '}
        <SetupGuideLink />
      </>
    );
  } else {
    icon = 'key';
    title = t('The Facebook login has expired');
    description = canManage
      ? t('Reconnect {name} to keep its numbers up to date.', {
          name: page?.name ?? t('the Page'),
        })
      : t('Ask an Owner or Admin to reconnect {name}.', {
          name: page?.name ?? t('the Page'),
        });
    action = canManage ? (
      <Button variant="primary" icon="key" loading={connecting} onClick={() => void connect()}>
        {t('Reconnect')}
      </Button>
    ) : null;
  }

  return <EmptyState icon={icon} title={title} description={description} action={action} className={className} />;
}
