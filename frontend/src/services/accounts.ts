import { accounts, primaryAccountId } from '@/data/accounts';
import { accountOverview, dailyTrends } from '@/data/overview';
import { fromSource, mutateSource, NotFoundError } from '@/lib/api/source';
import { config } from '@/lib/config';
import type { InstagramAccount } from '@/types/domain';
import { instagramService } from './instagram';

/** An Instagram account a campaign can be planned on (the campaign form's "Instagram account" dropdown). */
export interface CampaignAccountOption {
  id: string;
  displayName: string;
  handle: string;
  /** Only 'connected' can be picked; anything else is shown disabled. */
  status: string;
}

const store: InstagramAccount[] = structuredClone(accounts);

export const accountService = {
  list: () => fromSource(() => store, '/accounts'),

  get: (id: string) =>
    fromSource(() => {
      const found = store.find((a) => a.id === id);
      if (!found) throw new NotFoundError('Instagram account', id);
      return found;
    }, `/accounts/${id}`),

  primaryId: primaryAccountId,

  /**
   * Accounts a campaign can use: the demo workspace's sample accounts (`/accounts`) plus, in api mode, the live
   * workspace's connected Instagram accounts (`/integrations/instagram/accounts`). A live workspace has no sample
   * accounts and the demo workspace no connections, so each sees its own; the server accepts either id as `accountId`.
   */
  campaignOptions: async (): Promise<CampaignAccountOption[]> => {
    const samples = await fromSource(() => store, '/accounts');
    const options: CampaignAccountOption[] = samples.map((a) => ({ id: a.id, displayName: a.displayName, handle: a.handle, status: a.status }));
    if (config.dataSource !== 'api') return options;
    const live = await instagramService.accounts();
    return [...options, ...live.map((c) => ({ id: c.id, displayName: c.name || c.username, handle: c.username, status: c.status }))];
  },

  overview: () => fromSource(() => accountOverview, `/accounts/${primaryAccountId}/overview`),

  trends: () => fromSource(() => dailyTrends, `/accounts/${primaryAccountId}/trends`),

  /**
   * Prototype "sync": no Instagram/Meta call is made. In demo mode it only refreshes the
   * local "last synced" label so the UI can show feedback.
   */
  requestSync: (id: string) =>
    mutateSource(
      () => {
        const found = store.find((a) => a.id === id);
        if (!found) throw new NotFoundError('Instagram account', id);
        if (found.status === 'connected') found.lastSyncedAt = 'Just now (demo)';
        return found;
      },
      { method: 'post', path: `/accounts/${id}/sync` },
    ),

  /** Removes an account from the local demo list only. */
  disconnect: (id: string) =>
    mutateSource(
      () => {
        const idx = store.findIndex((a) => a.id === id);
        if (idx >= 0) store.splice(idx, 1);
        return { id };
      },
      { method: 'delete', path: `/accounts/${id}` },
    ),
};
