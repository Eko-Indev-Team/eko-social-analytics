import { lazy, Suspense, type ReactNode } from 'react';
import { LiveAccountRedirect, LiveOrSample } from '@/features/live/SeededView';
import { Navigate, useLocation, useParams, type RouteObject } from 'react-router-dom';
import { AppShell } from '@/components/layout/AppShell';
import { RequireAuth } from '@/components/layout/RequireAuth';
import NotFoundPage from '@/pages/NotFoundPage';
import { isDemoMode } from '@/lib/config';

import { facebookRoutes } from '@/features/facebook/routes';

const DashboardPage = lazy(() => import('@/pages/DashboardPage'));
const DashboardSamplesPage = lazy(() => import('@/pages/DashboardSamplesPage'));
const CampaignsPage = lazy(() => import('@/pages/campaigns/CampaignsPage'));
const NewCampaignPage = lazy(() => import('@/pages/campaigns/NewCampaignPage'));
const AddAdsPage = lazy(() => import('@/pages/campaigns/AddAdsPage'));
const CampaignDetailPage = lazy(() => import('@/pages/campaigns/CampaignDetailPage'));
const ContentLibraryPage = lazy(() => import('@/pages/content/ContentLibraryPage'));
const ReelAnalyticsPage = lazy(() => import('@/pages/content/ReelAnalyticsPage'));
const LiveAudiencePage = lazy(() => import('@/features/audience/live/LiveAudiencePage').then((m) => ({ default: m.LiveAudiencePage })));
const LiveReportsPage = lazy(() => import('@/features/reports/live/LiveReports').then((m) => ({ default: m.LiveReportsPage })));
const LiveReportDetail = lazy(() => import('@/features/reports/live/LiveReports').then((m) => ({ default: m.LiveReportDetail })));
const SavedLiveReportDetail = lazy(() => import('@/features/reports/live/SavedLiveReports').then((m) => ({ default: m.SavedLiveReportDetail })));
const LiveContentLibrary = lazy(() => import('@/features/synced/LiveContentLibrary').then((m) => ({ default: m.LiveContentLibrary })));
const LiveContentDetail = lazy(() => import('@/features/synced/LiveContentDetail').then((m) => ({ default: m.LiveContentDetail })));
const AudiencePage = lazy(() => import('@/pages/AudiencePage'));
const CommentsPage = lazy(() => import('@/pages/CommentsPage'));
const MessagesPage = lazy(() => import('@/pages/MessagesPage'));
const LeadsPage = lazy(() => import('@/pages/LeadsPage'));
const AiInsightsPage = lazy(() => import('@/pages/ai-insights/AiInsightsPage'));
const AiInsightDetailPage = lazy(() => import('@/pages/ai-insights/AiInsightDetailPage'));
const ReportsPage = lazy(() => import('@/pages/reports/ReportsPage'));
const ReportDetailPage = lazy(() => import('@/pages/reports/ReportDetailPage'));
const AccountsPage = lazy(() => import('@/pages/accounts/AccountsPage'));
const ConnectAccountPage = lazy(() => import('@/pages/accounts/ConnectAccountPage'));
const AccountDetailPage = lazy(() => import('@/pages/accounts/AccountDetailPage'));
const LiveAccountDetailPage = lazy(() => import('@/pages/accounts/LiveAccountDetailPage'));
const PublishPage = lazy(() => import('@/pages/instagram/PublishPage'));
const CalendarPage = lazy(() => import('@/pages/publishing/CalendarPage'));
const CreatePostPage = lazy(() => import('@/pages/publishing/CreatePostPage'));
const NotificationsPage = lazy(() => import('@/pages/NotificationsPage'));
const ActivityLogPage = lazy(() => import('@/pages/ActivityLogPage'));
const SettingsPage = lazy(() => import('@/pages/SettingsPage'));
const AdsDashboardPage = lazy(() => import('@/pages/ads/AdsDashboardPage'));
const AdsPerformancePage = lazy(() => import('@/pages/ads/AdsPerformancePage'));
const AdsExperimentsPage = lazy(() => import('@/pages/ads/AdsExperimentsPage'));
const AdsSignupsPage = lazy(() => import('@/pages/ads/AdsSignupsPage'));
const AdsOverviewPage = lazy(() => import('@/pages/ads/AdsOverviewPage'));
const AdsDataPage = lazy(() => import('@/pages/ads/AdsDataPage'));
const AgentsPage = lazy(() => import('@/pages/agents/AgentsPage'));
const AgentsInboxPage = lazy(() => import('@/pages/agents/AgentsInboxPage'));
const AgentsRunsPage = lazy(() => import('@/pages/agents/AgentsRunsPage'));
const AgentsMetricsPage = lazy(() => import('@/pages/agents/AgentsMetricsPage'));
const LegalPage = lazy(() => import('@/pages/LegalPage'));
const LoginPage = lazy(() => import('@/pages/auth/LoginPage'));
const SignupPage = lazy(() => import('@/pages/auth/SignupPage'));
const AcceptInvitePage = lazy(() => import('@/pages/auth/AcceptInvitePage'));
const ForgotPasswordPage = lazy(() => import('@/pages/auth/ForgotPasswordPage'));
const ResetPasswordPage = lazy(() => import('@/pages/auth/ResetPasswordPage'));

/** Old Ad Studio link → the New campaign flow; `?draft=<id>` (and any other query) is kept. */
function AdStudioRedirect() {
  const { search } = useLocation();
  return <Navigate to={`/campaigns/new${search}`} replace />;
}

/** Old Ads → Ad leads page → the one Leads page, Facebook tab (a `?status=` qualification filter is kept). */
function AdLeadsRedirect() {
  const { search } = useLocation();
  const old = new URLSearchParams(search);
  const params = new URLSearchParams({ platform: 'facebook' });
  const status = old.get('status');
  if (status) params.set('qualification', status);
  return <Navigate to={`/leads?${params.toString()}`} replace />;
}

/** Sample account pages exist only in the demo build; the live build sends their links back to /accounts. */
function DemoOnlyAccountRoute({ children }: { children: ReactNode }) {
  return isDemoMode ? children : <Navigate to="/accounts" replace />;
}

/**
 * `/accounts/:accountId`: the sample account page in the demo build and a demo workspace. In a live workspace an old
 * sample link (`acc-…`) goes back to /accounts, and any other id is a live connection, so it opens its synced page
 * (Batch 14, P1-2).
 */
function AccountDetailRoute() {
  const { accountId = '' } = useParams();
  const live = accountId.startsWith('acc-') ? <Navigate to="/accounts" replace /> : <LiveAccountRedirect />;
  return <LiveOrSample live={live}><AccountDetailPage /></LiveOrSample>;
}

/** Route table. Each path maps to a screen in design-reference/ (see README "Screen map"). */
export const routes: RouteObject[] = [
  // Public screens. In demo mode sign-in / sign-up are shown read-only (there are no accounts without the API).
  { path: '/privacy-policy', element: <Suspense fallback={null}><LegalPage page="privacy-policy" /></Suspense> },
  { path: '/terms-of-service', element: <Suspense fallback={null}><LegalPage page="terms-of-service" /></Suspense> },
  { path: '/data-deletion', element: <Suspense fallback={null}><LegalPage page="data-deletion" /></Suspense> },
  { path: '/login', element: <Suspense fallback={null}><LoginPage /></Suspense> },
  { path: '/signup', element: <Suspense fallback={null}><SignupPage /></Suspense> },
  { path: '/accept-invite', element: <Suspense fallback={null}><AcceptInvitePage /></Suspense> },
  { path: '/forgot-password', element: <Suspense fallback={null}><ForgotPasswordPage /></Suspense> },
  { path: '/reset-password', element: <Suspense fallback={null}><ResetPasswordPage /></Suspense> },
  {
    path: '/',
    // Every workspace screen requires a verified session in api mode (demo mode passes straight through).
    element: (
      <RequireAuth>
        <AppShell />
      </RequireAuth>
    ),
    children: [
      { index: true, element: <Navigate to="/dashboard" replace /> },
      { path: 'dashboard', element: <DashboardPage /> },
      // Display samples for choosing the dashboard's look (not in the menu).
      { path: 'dashboard/samples', element: <DashboardSamplesPage /> },
      { path: 'campaigns', element: <CampaignsPage /> },
      { path: 'campaigns/new', element: <NewCampaignPage /> },
      { path: 'campaigns/add-ads', element: <AddAdsPage /> },
      { path: 'campaigns/:campaignId', element: <CampaignDetailPage /> },
      { path: 'content', element: <LiveOrSample live={<LiveContentLibrary />}><ContentLibraryPage /></LiveOrSample> },
      { path: 'content/:contentId', element: <LiveOrSample live={<LiveContentDetail />}><ReelAnalyticsPage /></LiveOrSample> },
      { path: 'audience', element: <LiveOrSample live={<LiveAudiencePage />}><AudiencePage /></LiveOrSample> },
      { path: 'comments', element: <CommentsPage /> },
      { path: 'messages', element: <MessagesPage /> },
      { path: 'leads', element: <LeadsPage /> },
      { path: 'ads', element: <AdsDashboardPage /> },
      { path: 'ads/leads', element: <AdLeadsRedirect /> },
      { path: 'ads/performance', element: <AdsPerformancePage /> },
      { path: 'ads/experiments', element: <AdsExperimentsPage /> },
      { path: 'ads/signups', element: <AdsSignupsPage /> },
      { path: 'ads/overview', element: <AdsOverviewPage /> },
      { path: 'ads/data', element: <AdsDataPage /> },
      { path: 'ads/studio', element: <AdStudioRedirect /> },
      { path: 'ai-insights', element: <AiInsightsPage /> },
      { path: 'ai-insights/:insightId', element: <AiInsightDetailPage /> },
      { path: 'reports', element: <LiveOrSample live={<LiveReportsPage />}><ReportsPage /></LiveOrSample> },
      { path: 'reports/saved/:savedId', element: <LiveOrSample live={<SavedLiveReportDetail />}><Navigate to="/reports" replace /></LiveOrSample> },
      { path: 'reports/:reportId', element: <LiveOrSample live={<LiveReportDetail />}><ReportDetailPage /></LiveOrSample> },
      { path: 'accounts', element: <AccountsPage /> },
      { path: 'accounts/connect', element: <DemoOnlyAccountRoute><ConnectAccountPage /></DemoOnlyAccountRoute> },
      { path: 'accounts/live/:connectionId', element: <LiveAccountDetailPage /> },
      // Sample account pages: demo build / demo workspace only; a live workspace has /accounts/live/:connectionId instead.
      { path: 'accounts/:accountId', element: <AccountDetailRoute /> },
      { path: 'instagram/publish', element: <PublishPage /> },
      { path: 'publishing/calendar', element: <CalendarPage /> },
      { path: 'publishing/create', element: <CreatePostPage /> },
      { path: 'agents', element: <AgentsPage /> },
      { path: 'agents/inbox', element: <AgentsInboxPage /> },
      { path: 'agents/runs', element: <AgentsRunsPage /> },
      { path: 'agents/metrics', element: <AgentsMetricsPage /> },
      { path: 'notifications', element: <NotificationsPage /> },
      { path: 'activity', element: <ActivityLogPage /> },
      { path: 'settings', element: <SettingsPage /> },
      ...facebookRoutes,
      { path: '*', element: <NotFoundPage /> },
    ],
  },
];
