/**
 * Ad Studio setup through the real API (the same calls the New campaign flow makes), so a browser test can start from a
 * draft at a given stage. Everything goes to the simulated Meta; no real campaign, ad or spend exists.
 */
import type { Api } from './fixtures';

/** The smallest valid PNG header the server's image check accepts (as in the backend tests). */
export const PNG = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.alloc(200)]);

function must<T>(res: { status: number; json: any }, expected: number, what: string): T {
  if (res.status !== expected) throw new Error(`${what}: expected ${expected}, got ${res.status} ${JSON.stringify(res.json).slice(0, 400)}`);
  return res.json as T;
}

export type Draft = { id: string; status: string; operation?: { state: string; operation: string } | null; [k: string]: unknown };

export async function draft(api: Api, dailyBudget = 400): Promise<Draft> {
  const copy = must<any>(await api.post('/ads/studio/copy', { mode: 'locked', captionIndex: 3, brief: { objective: 'leads', angle: 'women_first' } }), 200, 'locked copy');
  return must<Draft>(await api.post('/ads/studio/drafts', {
    brief: { objective: 'leads', angle: 'women_first' },
    copy: { ...copy, source: 'locked_caption', captionIndex: 3 },
    targeting: { districts: ['Testpur', 'Kheri'], villageCodes: ['V-001'], dailyBudget, gender: 'female' },
    destination: { url: 'kiosk.eko.in/signup', number: '+91 70000 00000' },
    targetCpa: 150,
  }), 201, 'create draft');
}

export async function withPicture(api: Api, d: Draft) {
  must(await api.putBytes(`/ads/studio/drafts/${d.id}/image`, PNG, 'image/png'), 200, 'upload picture');
}

export async function declareNone(api: Api, d: Draft) {
  must(await api.post(`/ads/studio/drafts/${d.id}/special-ad-category`, {
    categories: ['NONE'], statement: 'Synthetic E2E declaration (no real campaign).', confirm: true }), 200, 'declare category');
}

export async function spendingLimit(api: Api, amount: number | null) {
  must(await api.put('/ads/studio/spending-policy', { maxDailyBudget: amount, confirm: true }), 200, 'spending limit');
}

/** Ready to publish: picture + declared special ad category. */
export async function ready(api: Api, dailyBudget = 400) {
  const d = await draft(api, dailyBudget);
  await withPicture(api, d);
  await declareNone(api, d);
  return d;
}

export async function published(api: Api, dailyBudget = 400): Promise<Draft> {
  const d = await ready(api, dailyBudget);
  return must<Draft>(await api.post(`/ads/studio/drafts/${d.id}/publish`), 200, 'publish');
}

export async function running(api: Api, dailyBudget = 400): Promise<Draft> {
  const d = await published(api, dailyBudget);
  await spendingLimit(api, 1000);
  return must<Draft>(await api.post(`/ads/studio/drafts/${d.id}/activate`, { confirmDailyBudget: dailyBudget }), 200, 'activate');
}
