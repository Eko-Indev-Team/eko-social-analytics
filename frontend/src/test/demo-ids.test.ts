/**
 * X-4: demo record ids must not leak into live code paths as hidden fallbacks.
 *
 * Demo data lives in src/data/. Outside it, a demo id may appear only in the files below. Each one is a known
 * remainder, tracked by a later backlog task in NADIA_IMPLEMENTATION_TRACKER.md, and is removed by that task. A
 * new occurrence anywhere else fails this test.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

const SRC = join(__dirname, '..');
const DEMO_IDS = /['"`](sbi-csp-october|sbi-csp-mitra-recruitment|acc-ekoindia)['"`/]/;

const KNOWN_REMAINDERS: Record<string, string> = {
  'features/audience/PreferencesAndComparison.tsx': 'P1-2 real-data Audience',
  'features/campaigns/campaignUtils.ts': 'P3-4 configurable SBI/ESAF campaign templates',
  'features/reports/reportOptions.ts': 'P2-3 server-side reports',
  'features/reports/ReportsFilters.tsx': 'P2-3 server-side reports',
  'pages/reports/ReportsPage.tsx': 'P2-3 server-side reports',
  'pages/campaigns/CampaignDetailPage.tsx': 'P1-2 real-data campaign metrics',
  'services/leads.ts': 'demo-mode branch only (inside fromSource demo callback)',
};

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return ['data', 'test', 'i18n'].includes(name) ? [] : files(path);
    return /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

describe('demo ids outside src/data (X-4)', () => {
  const offenders = files(SRC)
    .filter((path) => DEMO_IDS.test(readFileSync(path, 'utf8')))
    .map((path) => relative(SRC, path).split(sep).join('/'))
    .sort();

  it('only appear in tracked, known remainders', () => {
    expect(offenders.filter((f) => !(f in KNOWN_REMAINDERS))).toEqual([]);
  });

  it('are gone from the comment-to-lead action', () => {
    expect(offenders).not.toContain('features/content/analytics/CommentsLeadsCards.tsx');
  });
});
