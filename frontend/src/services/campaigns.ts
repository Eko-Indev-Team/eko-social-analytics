import { campaignDetailExtras } from '@/data/campaignDetail';
import { campaigns } from '@/data/campaigns';
import { fromSource, mutateSource, NotFoundError } from '@/lib/api/source';
import { ApiError, apiClient } from '@/lib/api/client';
import { config } from '@/lib/config';
import type { Campaign, CampaignObjective, CampaignStatus } from '@/types/domain';
import { matchesPlatform, type Platform, type PlatformFilter } from '@/types/platform';

export interface NewCampaignInput {
  name: string;
  objective: CampaignObjective;
  startDate: string;
  endDate: string;
  /** Facebook / Instagram / Both. */
  platform: Platform;
  /** Instagram account; null for a Facebook-only campaign. */
  accountId: string | null;
  targetRegions: string[];
  hashtags: string[];
  budgetInr?: number;
  leadGoal?: number;
  primaryAgeGroup?: string;
  /** Prototype only ever saves drafts or schedules locally — nothing is published to Instagram. */
  status: Extract<CampaignStatus, 'draft' | 'scheduled'>;
}

/** Editable campaign fields (Edit Campaign modal). Status changes go through `setStatus`. */
export type CampaignUpdateInput = Partial<
  Pick<Campaign, 'name' | 'objective' | 'startDate' | 'endDate' | 'platform' | 'accountId' | 'targetRegions' | 'hashtags' | 'budgetInr' | 'leadGoal' | 'primaryAgeGroup'>
>;

/**
 * Allowed status changes — the same rules the FastAPI backend enforces (409 otherwise), so demo mode
 * behaves like api mode. These are NADIA planning states; nothing changes on Instagram.
 */
export const CAMPAIGN_TRANSITIONS: Record<CampaignStatus, CampaignStatus[]> = {
  draft: ['scheduled'],
  scheduled: ['draft', 'active', 'paused'],
  active: ['paused', 'completed'],
  paused: ['active', 'completed'],
  completed: [],
};

function assertTransition(campaign: Campaign, to: CampaignStatus) {
  if (campaign.status === to) return;
  if (!CAMPAIGN_TRANSITIONS[campaign.status].includes(to)) throw new Error(`A ${campaign.status} campaign cannot be moved to ${to}.`);
  if (to === 'scheduled' && !(campaign.startDate && campaign.endDate)) throw new Error('Set a start date and end date before scheduling this campaign.');
}

/** In-memory store so prototype edits (create, pause, resume) persist for the session. */
const store: Campaign[] = structuredClone(campaigns);

/** Demo mode: remembers the Ad Studio draft made for a campaign in the New campaign flow (the API links it on draft create). */
export function linkDemoCampaignDraft(campaignId: string, draftId: string) {
  const found = store.find((c) => c.id === campaignId);
  if (found) found.studioDraftId = draftId;
}

export const campaignService = {
  /** All campaigns, or only those on one platform (`both` campaigns match Facebook and Instagram, as in the API). */
  list: (platform: PlatformFilter = 'all') =>
    fromSource(() => store.filter((c) => matchesPlatform(c.platform, platform)), platform === 'all' ? '/campaigns' : `/campaigns?platform=${platform}`),

  get: (id: string) =>
    fromSource(() => {
      const found = store.find((c) => c.id === id);
      if (!found) throw new NotFoundError('Campaign', id);
      return found;
    }, `/campaigns/${id}`),

  create: (input: NewCampaignInput) =>
    mutateSource(
      () => {
        const nextCode = 8856 + store.filter((c) => c.id.startsWith('local-')).length;
        const campaign: Campaign = {
          id: `local-${Date.now().toString(36)}`,
          code: `#CAM-${nextCode}`,
          name: input.name,
          objective: input.objective,
          focus: input.objective,
          status: input.status,
          startDate: input.startDate || null,
          endDate: input.endDate || null,
          platform: input.platform,
          accountId: input.platform === 'facebook' ? null : input.accountId,
          studioDraftId: null,
          creativesCount: 0,
          creativesNote: input.status === 'draft' ? 'Draft — no creatives yet' : 'Awaiting creatives',
          owner: 'Mansi Kanchan',
          budgetInr: input.budgetInr,
          leadGoal: input.leadGoal,
          primaryAgeGroup: input.primaryAgeGroup,
          targetRegions: input.targetRegions,
          hashtags: input.hashtags,
          metrics: null,
          health: null,
        };
        store.unshift(campaign);
        return campaign;
      },
      { method: 'post', path: '/campaigns', body: input },
    ),

  /** Updates editable fields in the local store only (nothing is changed on Instagram). */
  update: (id: string, patch: CampaignUpdateInput) =>
    mutateSource(
      () => {
        const found = store.find((c) => c.id === id);
        if (!found) throw new NotFoundError('Campaign', id);
        Object.assign(found, patch);
        return found;
      },
      { method: 'patch', path: `/campaigns/${id}`, body: patch },
    ),

  /** Campaign-specific detail extras (progression series, AI analysis, comments snapshot); null when not in the dataset. */
  detail: (id: string) => fromSource(() => campaignDetailExtras.find((d) => d.campaignId === id) ?? null, `/campaigns/${id}/detail`),

  /** Unit 5: pause / resume a campaign whose ad is on Meta, through Meta (the status follows Meta's confirmation). */
  metaStatus: (id: string, status: 'active' | 'paused', idempotencyKey: string, confirmDailyBudget?: number) => {
    if (config.dataSource !== 'api')
      return Promise.reject(new ApiError('Sample data: nothing is sent to Meta.', 409, 'demo_workspace'));
    return apiClient.post<Campaign>(`/campaigns/${encodeURIComponent(id)}/meta-status`, { status, ...(confirmDailyBudget ? { confirmDailyBudget } : {}) }, {
      headers: { 'Idempotency-Key': idempotencyKey },
    });
  },

  /** A local draft copy; its ad (if any) is copied as a dry run. Nothing is created on Meta, no Meta ids are copied. */
  duplicate: (c: Campaign) =>
    config.dataSource === 'api'
      ? apiClient.post<Campaign>(`/campaigns/${encodeURIComponent(c.id)}/duplicate`)
      : campaignService.create({
          name: `${c.name} (Copy)`,
          objective: c.objective,
          startDate: c.startDate ?? '',
          endDate: c.endDate ?? '',
          platform: c.platform,
          accountId: c.accountId,
          targetRegions: c.targetRegions,
          hashtags: c.hashtags,
          budgetInr: c.budgetInr,
          leadGoal: c.leadGoal,
          primaryAgeGroup: c.primaryAgeGroup,
          status: 'draft',
        }),

  setStatus: (id: string, status: CampaignStatus) =>
    mutateSource(
      () => {
        const found = store.find((c) => c.id === id);
        if (!found) throw new NotFoundError('Campaign', id);
        assertTransition(found, status);
        found.status = status;
        return found;
      },
      { method: 'patch', path: `/campaigns/${id}`, body: { status } },
    ),
};
