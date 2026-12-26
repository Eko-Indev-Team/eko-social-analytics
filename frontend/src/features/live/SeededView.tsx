import type { ReactNode } from 'react';
import { Navigate, useParams } from 'react-router-dom';
import { PageHeader } from '@/components/layout/PageHeader';
import { LinkButton } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { ApiError } from '@/lib/api/client';
import { cn } from '@/lib/format';
import { connectionsService } from '@/services/connections';
import type { LiveConnections } from '@/types/connections';
import { useWorkspaceMode } from './workspaceMode';

/**
 * A view that has only demonstration data so far (its real-data version is P1-2).
 *
 * Demo build and demo workspace: renders `children` unchanged. Live workspace: the children are never mounted, so the
 * sample endpoints are never called, and an honest state is shown instead of sample numbers (P0-4).
 */
export function SeededView({ view, className, children }: { view: string; className?: string; children: ReactNode }) {
  const mode = useWorkspaceMode();
  if (mode !== 'live') return <>{children}</>;
  return <LiveDataUnavailable view={view} className={className} />;
}

export type LiveDataKind = 'loading' | 'no_connection' | 'sync_pending' | 'not_available_yet' | 'permission' | 'error';

/** Which honest state a live workspace is in for a view that cannot show synced data yet. */
export function liveDataKind(status: 'loading' | 'success' | 'empty' | 'error', data: LiveConnections | undefined, error: Error | undefined): LiveDataKind {
  if (status === 'error') return error instanceof ApiError && error.status === 403 ? 'permission' : 'error';
  if (!data) return 'loading';
  if (typeof data.connected !== 'number') return 'error'; // not the shape the server sends: never guess a state
  if (data.connected === 0) return 'no_connection';
  if (data.synced === 0) return 'sync_pending';
  return 'not_available_yet';
}

/** `view` is English source text (an existing heading); it is translated here. */
export function LiveDataUnavailable({ view, className }: { view: string; className?: string }) {
  const t = useT();
  const connections = useQuery('connections:status', connectionsService.list, { isEmpty: () => false });
  const kind = liveDataKind(connections.status, connections.data, connections.error);
  const name = t(view);
  const box = cn('h-full', className);

  if (kind === 'loading') return <Skeleton className={cn('h-48', className)} />;
  if (kind === 'error')
    return <ErrorState className={box} title={t('Could not check your connected accounts')} error={connections.error} onRetry={connections.refetch} />;

  const content: Record<Exclude<LiveDataKind, 'loading' | 'error'>, { icon: string; title: string; description: string }> = {
    permission: {
      icon: 'lock',
      title: t('You do not have permission'),
      description: t('{view}: your role cannot see the connected accounts of this workspace.', { view: name }),
    },
    no_connection: {
      icon: 'link_off',
      title: t('No connected accounts'),
      description: t('{view} needs a connected Instagram account or Facebook Page. Connect one to see live data.', { view: name }),
    },
    sync_pending: {
      icon: 'hourglass_top',
      title: t('Waiting for the first sync'),
      description: t('{view}: your accounts are connected, but the first sync has not finished yet.', { view: name }),
    },
    not_available_yet: {
      icon: 'construction',
      title: t('Not available yet'),
      description: t('{view} does not read synced data yet, and live workspaces never show sample numbers. Your synced posts, comments and insights are on the account pages.', { view: name }),
    },
  };
  const c = content[kind];
  return (
    <div data-testid="live-data-unavailable" data-kind={kind} className={box}>
      <EmptyState
        className="h-full"
        icon={c.icon}
        title={c.title}
        description={c.description}
        action={kind === 'permission' ? undefined : <LinkButton to="/accounts">{kind === 'no_connection' ? t('Connect an account') : t('Accounts')}</LinkButton>}
      />
    </div>
  );
}

/**
 * A whole screen that has only demonstration data so far. Demo build and demo workspace: the screen unchanged. Live
 * workspace: the screen is never mounted (so it requests nothing) and an honest state is shown under its title.
 */
export function SeededPage({ view, children }: { view: string; children: ReactNode }) {
  const mode = useWorkspaceMode();
  if (mode !== 'live') return <>{children}</>;
  return <LiveUnavailablePage view={view} />;
}

function LiveUnavailablePage({ view }: { view: string }) {
  const t = useT();
  useDocumentTitle(t(view));
  return (
    <div className="space-y-6">
      <PageHeader title={t(view)} />
      <LiveDataUnavailable view={view} />
    </div>
  );
}

/**
 * A screen with a real-data version (P1-2, Unit 10 and later): the live workspace gets `live` (synced data only); the
 * demo build and a demo workspace get `children`, the sample screen, unchanged. Neither is mounted in the other mode.
 */
export function LiveOrSample({ live, children }: { live: ReactNode; children: ReactNode }) {
  const mode = useWorkspaceMode();
  return <>{mode === 'live' ? live : children}</>;
}

/**
 * `/accounts/:accountId` in a live workspace (Batch 14, P1-2): a live workspace has no sample accounts, so the id is a
 * live Instagram connection; its real page is `/accounts/live/:id` (synced profile, insights, history, sync jobs).
 */
export function LiveAccountRedirect() {
  const { accountId = '' } = useParams();
  return <Navigate to={`/accounts/live/${encodeURIComponent(accountId)}`} replace />;
}
