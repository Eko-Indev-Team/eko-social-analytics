/** Sample data for the Campaign data page (demo mode only; synthetic ids, never real Meta objects). */
import type { AdsDataDetail, AdsDataEntity, AdsDataList, AdsDataQuery, AdsPeriodTotals, RangeMetrics } from '@/types/adsData';

const metrics = (scale: number, days: number): RangeMetrics => {
  const impressions = 1200 * scale * days;
  const clicks = 54 * scale * days;
  const leads = 3 * scale * days;
  const spend = Math.round(410 * scale * days * 100) / 100;
  return {
    impressions, clicks, linkClicks: Math.round(clicks * 0.8), leads, spend,
    ctr: Math.round((clicks * 10000) / impressions) / 100, cpc: Math.round((spend / clicks) * 100) / 100,
    cpm: Math.round((spend * 100000) / impressions) / 100, cpl: Math.round((spend / leads) * 100) / 100,
    reach: days === 1 ? Math.round(impressions * 0.7) : null, reachStatus: days === 1 ? 'reported' : 'not_additive', daysWithData: days,
  };
};

const entity = (level: AdsDataEntity['level'], id: string, name: string, children: number, scale: number, days: number, parent: Partial<AdsDataEntity> = {}): AdsDataEntity => ({
  level, id, accountId: '100000001', name, status: 'ACTIVE', effectiveStatus: 'ACTIVE', objective: level === 'campaign' ? 'OUTCOME_LEADS' : null,
  lastSeenAt: '2026-12-18T06:00:00Z', children, metrics: metrics(scale, days), ...parent,
});

function dayCount(q: { since: string; until: string }): number {
  return Math.max(1, Math.round((Date.parse(q.until) - Date.parse(q.since)) / 86400000) + 1);
}

export function demoAdsData(q: AdsDataQuery): AdsDataList {
  const days = dayCount(q);
  let items: AdsDataEntity[];
  if (q.level === 'campaign') {
    items = [entity('campaign', '200000001', 'Sample: Bank Sakhi leads', 2, 2, days), entity('campaign', '200000002', 'Sample: Website signups', 1, 1, days)];
  } else if (q.level === 'adset') {
    items = [1, 2].map((n) => entity('adset', `${q.parentId}0${n}`, `Sample ad set ${n}`, 2, 1, days, { campaignId: q.parentId }));
  } else {
    items = [1, 2].map((n) => entity('ad', `${q.parentId}0${n}`, `Sample ad ${n}`, 0, 0.5, days, { adsetId: q.parentId }));
  }
  return {
    since: q.since, until: q.until, total: items.length, items,
    accounts: [{ accountId: '100000001', currency: 'INR', state: 'complete', coverage: 'full', insightsFrom: q.since, insightsThrough: q.until, metrics: metrics(3, days) }],
  };
}

export function demoAdsDataDetail(level: AdsDataEntity['level'], id: string, q: { since: string; until: string }): AdsDataDetail {
  const n = dayCount(q);
  const start = Date.parse(q.since);
  return {
    since: q.since, until: q.until, entity: entity(level, id, 'Sample', 0, 1, n),
    account: { accountId: '100000001', currency: 'INR', state: 'complete', coverage: 'full' },
    days: Array.from({ length: n }, (_, i) => ({
      day: new Date(start + i * 86400000).toISOString().slice(0, 10), impressions: 1200, clicks: 54, linkClicks: 43, leads: 3,
      spend: 380 + ((i * 37) % 90), reach: 840,
    })),
  };
}

/** Sample period totals for the Ads dashboard (demo mode only). */
export function demoAdsPeriodTotals(q: { since?: string; until?: string } = {}): AdsPeriodTotals {
  const day = (n: number) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);
  const until = q.until ?? day(1);
  const since = q.since ?? day(30);
  const days = dayCount({ since, until });
  return {
    since, until, defaultRange: !q.since && !q.until, timezone: 'Asia/Kolkata', dayBasis: 'ad_account_timezone', complete: true,
    groups: [{ currency: 'INR', accountIds: ['100000001'], coverage: 'full', metrics: metrics(3, days) }],
    accounts: [{ accountId: '100000001', currency: 'INR', state: 'complete', coverage: 'full', insightsFrom: since, insightsThrough: until }],
  };
}
