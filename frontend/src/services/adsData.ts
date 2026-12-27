import { demoAdsData, demoAdsDataDetail, demoAdsPeriodTotals } from '@/data/adsData';
import { fromSource } from '@/lib/api/source';
import type { AdsDataDetail, AdsDataLevel, AdsDataList, AdsDataQuery, AdsPeriodTotals } from '@/types/adsData';

/** ADS-DATA-1: every campaign, ad set and ad with metrics over a date range (read only). */
export const adsDataService = {
  list: (q: AdsDataQuery) => {
    const params = new URLSearchParams({ level: q.level, since: q.since, until: q.until });
    if (q.parentId) params.set('parentId', q.parentId);
    return fromSource<AdsDataList>(() => demoAdsData(q), `/ads/data?${params.toString()}`);
  },
  detail: (level: AdsDataLevel, id: string, range: { since: string; until: string }) =>
    fromSource<AdsDataDetail>(() => demoAdsDataDetail(level, id, range), `/ads/data/${level}/${id}?since=${range.since}&until=${range.until}`),
  /** M-9: totals over a range per currency; no range = the last 30 complete days in the workspace timezone. */
  totals: (range: { since?: string; until?: string } = {}) => {
    const params = new URLSearchParams();
    if (range.since) params.set('since', range.since);
    if (range.until) params.set('until', range.until);
    const qs = params.toString();
    return fromSource<AdsPeriodTotals>(() => demoAdsPeriodTotals(range), `/ads/data/totals${qs ? `?${qs}` : ''}`);
  },
};
