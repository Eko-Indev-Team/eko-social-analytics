/**
 * P2-5 (api mode): none of the controls that used to only show a toast does so any more. Each one acts, or is disabled
 * with its reason in `title` (sample screens, which a live workspace never mounts, and features not built yet).
 * TopBar sync is X-9, Resend invite is P2-4, Excel export is P2-3, Slack / test e-mail are P2-1 (their own tests).
 */
let workspaceMode: 'live' | 'demo' = 'demo';
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0 },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));
vi.mock('@/app/AuthContext', () => ({
  useAuth: () => ({ can: () => true, user: null, member: null, workspaceName: 'Test' }),
  // DemoBadge reads the workspace softly (null outside <AuthProvider>): mirror the mode this test sets.
  useOptionalAuth: () => ({ me: { workspace: { isDemo: workspaceMode !== 'live' } } }),
}));
vi.mock('@/features/live/workspaceMode', async (orig) => ({ ...(await orig<typeof import('@/features/live/workspaceMode')>()), useWorkspaceMode: () => workspaceMode }));
const invalidated: string[] = [];
vi.mock('@/hooks/useQuery', async (orig) => {
  const real = await orig<typeof import('@/hooks/useQuery')>();
  return { ...real, invalidateQueries: (prefix: string) => (invalidated.push(prefix), real.invalidateQueries(prefix)) };
});
vi.mock('@/features/instagram/LiveConnectionsSection', () => ({ LiveConnectionsSection: () => <div data-testid="live-connections" /> }));

import { fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ToastProvider } from '@/components/ui/Toast';
import { scopeCatalog, accountTelemetry, syncLogs } from '@/data/accountDetails';
import { accounts } from '@/data/accounts';
import { campaignDetailExtras } from '@/data/campaignDetail';
import { campaigns } from '@/data/campaigns';
import { commentSummary, sentimentTrend } from '@/data/comments';
import { contentItems } from '@/data/content';
import { contentAnalytics } from '@/data/contentAnalytics';
import { recommendedActions } from '@/data/insights';
import { accountOverview } from '@/data/overview';
import { ScopesCard } from '@/features/accounts/detail/ScopesCard';
import { SyncHistoryLog } from '@/features/accounts/detail/SyncHistoryLog';
import { RecommendedActionsTable } from '@/features/ai-insights/RecommendedActionsTable';
import { CommentsSnapshot } from '@/features/campaigns/detail/CommentsSnapshot';
import { SentimentPanel } from '@/features/comments/SentimentPanel';
import { PerformanceAuditCard } from '@/features/content/analytics/AuditAndFooter';
import type { AnalyticsPageData } from '@/features/content/analytics/model';
import { ReelHeader } from '@/features/content/analytics/ReelHeader';
import { ReelPreviewCard } from '@/features/content/analytics/ReelPreviewCard';
import { InstagramTab } from '@/features/settings/InstagramTab';
import { MenuItem } from '@/components/ui/Controls';
import { I18nProvider } from '@/i18n/I18nContext';
import ActivityLogPage, { ACTIVITY_POLL_MS } from '@/pages/ActivityLogPage';
import { act } from '@testing-library/react';

const wrap = (ui: ReactNode) =>
  render(<I18nProvider><ToastProvider><MemoryRouter initialEntries={['/x']}><Routes><Route path="/x" element={ui} /><Route path="/comments" element={<p>comments page</p>} /></Routes></MemoryRouter></ToastProvider></I18nProvider>);

const video = contentItems.find((c) => c.type === 'reel' && contentAnalytics[c.id]) ?? contentItems.find((c) => contentAnalytics[c.id])!;
const page: AnalyticsPageData = {
  item: video, analytics: contentAnalytics[video.id] ?? null, allContent: contentItems, overview: accountOverview,
  campaign: campaigns.find((c) => c.id === video.campaignId) ?? null, account: accounts.find((a) => a.id === video.accountId) ?? null,
};

/** Disabled with a non-empty reason, and clicking it shows no toast. */
function expectDisabledWithReason(el: HTMLElement) {
  expect(el).toBeDisabled();
  expect(el.getAttribute('title')?.length).toBeGreaterThan(10);
  fireEvent.click(el);
  expect(screen.queryByRole('status', { name: /notification/i })).toBeNull();
}

describe('P2-5 toast-only controls (api mode)', () => {
  beforeEach(() => { workspaceMode = 'demo'; });

  it('AI insights "Rules" is disabled with its reason', () => {
    wrap(<RecommendedActionsTable actions={recommendedActions} />);
    expectDisabledWithReason(screen.getByTestId('ai-rules'));
  });

  it('Content "Write a script" is disabled with its reason', () => {
    wrap(<PerformanceAuditCard data={page} />);
    expectDisabledWithReason(screen.getByTestId('ai-script'));
  });

  it('"Open on Instagram" on a sample post is disabled with its reason', () => {
    wrap(<ReelHeader data={page} />);
    expectDisabledWithReason(screen.getByTestId('open-on-instagram'));
  });

  it('the sample video preview is disabled with its reason', () => {
    wrap(<ReelPreviewCard data={page} />);
    const play = screen.queryByTestId('play-preview');
    if (play) expectDisabledWithReason(play); // only reels show a play button
  });

  it('a sample account\'s "Check login" and "Retry failed" are disabled with their reasons', () => {
    wrap(<><ScopesCard telemetry={accountTelemetry[0]} catalog={scopeCatalog} handle="sample" /><SyncHistoryLog entries={syncLogs} handle="sample" totalRuns={syncLogs.length} /></>);
    expectDisabledWithReason(screen.getByTestId('check-login'));
    expectDisabledWithReason(screen.getByTestId('retry-failed'));
  });

  it('"Test connection" menu items can be disabled with a reason', () => {
    const onClick = vi.fn();
    render(<MenuItem onClick={onClick} disabled title="A sample account has no real login to check.">Test connection</MenuItem>);
    const item = screen.getByRole('menuitem');
    expectDisabledWithReason(item);
    expect(onClick).not.toHaveBeenCalled();
  });

  it('Comments sentiment offers no 90-day range the API cannot answer', () => {
    wrap(<SentimentPanel summary={commentSummary} trend={sentimentTrend} onDeepDive={() => undefined} />);
    expect(screen.queryByRole('radio', { name: '90 days' }) ?? screen.queryByText('90 days')).toBeNull();
    expect(screen.getByText('30 days')).toBeInTheDocument();
  });

  it('campaign comment snapshot opens the Comments page instead of a local-only hide', () => {
    const extras = campaignDetailExtras.find((x) => x.comments?.items.some((i) => i.action === 'archive'))!;
    wrap(<CommentsSnapshot campaign={campaigns.find((c) => c.id === extras.campaignId)!} snapshot={extras.comments} />);
    expect(screen.queryByRole('button', { name: 'Hide' })).toBeNull();
    fireEvent.click(screen.getAllByTestId('snapshot-open-comments')[0]);
    expect(screen.getByText('comments page')).toBeInTheDocument();
  });

  it('Settings → Instagram: a live workspace manages its real connections (OAuth reconnect)', () => {
    workspaceMode = 'live';
    wrap(<InstagramTab />);
    expect(screen.getByTestId('live-connections')).toBeInTheDocument();
  });
  it('Activity "Live" re-reads the log every 30 seconds, and stops when switched off', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', vi.fn(async () => new Response('[]', { status: 200, headers: { 'Content-Type': 'application/json' } })));
    try {
      invalidated.length = 0;
      wrap(<ActivityLogPage />);
      expect(ACTIVITY_POLL_MS).toBe(30_000);
      await act(async () => { vi.advanceTimersByTime(ACTIVITY_POLL_MS); });
      expect(invalidated).toEqual(['activity']);
      fireEvent.click(screen.getByRole('switch'));
      await act(async () => { vi.advanceTimersByTime(ACTIVITY_POLL_MS * 3); });
      expect(invalidated).toEqual(['activity']);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });
});
