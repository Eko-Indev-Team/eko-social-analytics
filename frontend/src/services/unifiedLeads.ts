import { campaigns } from '@/data/campaigns';
import { fromSource } from '@/lib/api/source';
import { demoAdLeadStore } from '@/services/ads';
import { demoInstagramLeadStore } from '@/services/leads';
import type { AdLead } from '@/types/ads';
import type { Lead, LeadSource } from '@/types/domain';
import { leadOrigin, type UnifiedLead, type UnifiedLeadsPage, type UnifiedLeadsQuery } from '@/types/unifiedLeads';

/* ------------------------------- Demo helpers ------------------------------- */

const IG_SOURCE: Record<LeadSource, string> = {
  comment: 'Instagram comment',
  dm: 'Instagram DM',
  bio_link: 'Instagram bio link',
  profile_visit: 'Instagram profile visit',
};

/** "18m ago" / "2h ago" / "3d ago" / "Just now" → an ISO time, so both kinds sort on one clock in demo mode. */
function agoToIso(label: string): string | null {
  const m = /^(\d+)\s*([mhd])/i.exec(label.trim());
  const minutes = m ? Number(m[1]) * (m[2].toLowerCase() === 'm' ? 1 : m[2].toLowerCase() === 'h' ? 60 : 1440) : /just now/i.test(label) ? 0 : null;
  return minutes === null ? null : new Date(Date.now() - minutes * 60_000).toISOString();
}

const campaignName = (id: string | null | undefined) => (id ? (campaigns.find((c) => c.id === id)?.name ?? null) : null);

function fromInstagram(l: Lead): UnifiedLead {
  return {
    id: `ig:${l.id}`,
    kind: 'instagram',
    platform: 'instagram',
    name: l.name,
    phoneMasked: l.phoneMasked ?? null,
    location: l.location,
    pincode: l.pincode ?? null,
    sourceLabel: IG_SOURCE[l.source] ?? 'Instagram',
    campaignId: l.campaignId,
    campaignName: campaignName(l.campaignId),
    adName: null,
    createdAt: agoToIso(l.lastContact),
    status: l.status,
    qualificationStatus: l.qualificationStatus ?? null,
    esafResponse: l.esafResponse ?? null,
    educationOk: l.educationOk ?? null,
  };
}

function fromAd(l: AdLead): UnifiedLead {
  const platform = l.platform ?? null;
  return {
    id: `ad:${l.id}`,
    kind: 'ad',
    platform,
    name: l.name,
    phoneMasked: l.phone,
    location: null,
    pincode: l.submittedPincode,
    sourceLabel: platform === 'instagram' ? 'Instagram lead form' : platform === 'facebook' ? 'Facebook lead form' : 'Meta lead form',
    campaignId: null,
    campaignName: l.campaignName,
    adName: l.adName,
    createdAt: l.createdTime ? new Date(l.createdTime.replace(/([+-]\d{2})(\d{2})$/, '$1:$2')).toISOString() : null,
    status: null,
    qualificationStatus: l.qualificationStatus,
    esafResponse: l.esafResponse,
    educationOk: l.educationOk,
  };
}

/** Same filters, counts and paging as GET /leads/unified, over the demo stores. */
export function demoUnifiedLeads(query: UnifiedLeadsQuery = {}): UnifiedLeadsPage {
  const { platform = 'all', q = '', status, qualification, origin, page = 1, pageSize = 25 } = query;
  const needle = q.trim().toLowerCase();
  const rows = [...demoInstagramLeadStore().map(fromInstagram), ...demoAdLeadStore().map(fromAd)]
    .filter(
      (l) =>
        (!needle || [l.name, l.phoneMasked, l.location, l.pincode, l.campaignName, l.adName, l.sourceLabel].some((v) => v?.toLowerCase().includes(needle))) &&
        (!status || l.status === status) &&
        (!origin || leadOrigin(l) === origin) &&
        (!qualification || (qualification === 'unchecked' ? !l.qualificationStatus : l.qualificationStatus === qualification)),
    )
    .sort((a, b) => (b.createdAt ?? '').localeCompare(a.createdAt ?? ''));
  const counts = {
    all: rows.length,
    facebook: rows.filter((l) => l.platform === 'facebook').length,
    instagram: rows.filter((l) => l.platform === 'instagram').length,
    kiosk: 0, // the demo has no Kiosk Application Form applicants
  };
  const onPlatform = platform === 'all' ? rows : platform === 'kiosk' ? [] : rows.filter((l) => l.platform === platform);
  const start = (Math.max(1, page) - 1) * pageSize;
  return {
    items: onPlatform.slice(start, start + pageSize),
    total: onPlatform.length,
    counts,
    kioskConfigured: false,
  };
}

function toQueryString(query: UnifiedLeadsQuery): string {
  const qs = new URLSearchParams();
  qs.set('platform', query.platform ?? 'all');
  if (query.q?.trim()) qs.set('q', query.q.trim());
  if (query.status) qs.set('status', query.status);
  if (query.qualification) qs.set('qualification', query.qualification);
  if (query.origin) qs.set('origin', query.origin);
  qs.set('page', String(query.page ?? 1));
  qs.set('pageSize', String(query.pageSize ?? 25));
  return qs.toString();
}

/* --------------------------------- Service ---------------------------------- */

/** One Leads page for both platforms: Instagram leads and Meta lead-form leads (docs/UNIFIED_PLATFORM_PLAN.md). */
export const unifiedLeadsService = {
  list: async (query: UnifiedLeadsQuery = {}) => {
    const page = await fromSource<UnifiedLeadsPage>(() => demoUnifiedLeads(query), `/leads/unified?${toQueryString(query)}`);
    // Until the API filters by origin itself, keep only matching rows of the page it returned.
    return query.origin ? { ...page, items: page.items.filter((l) => leadOrigin(l) === query.origin) } : page;
  },
};
