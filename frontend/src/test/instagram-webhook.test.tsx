/**
 * P1-23 (api mode): the Instagram webhook subscription on the account page. The toast repeats what Meta confirmed
 * (AC-P1-23b), a shared account's refusal is explained rather than shown as "conflict", and non-Admins get no button
 * (AC-P1-23c; the server's 403 is tested in backend/tests/test_instagram_unified.py).
 */
let canManage = true;
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0 },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));
vi.mock('@/app/AuthContext', () => ({ useAuth: () => ({ can: () => canManage }) }));

import { configure, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ToastProvider } from '@/components/ui/Toast';
import { InstagramWebhookPanel } from '@/features/instagram/InstagramWebhookPanel';
import { I18nProvider } from '@/i18n/I18nContext';
import { setCsrfToken } from '@/lib/api/client';
import type { InstagramConnection } from '@/types/instagram';

configure({ asyncUtilTimeout: 8000 });

const ACCOUNT = {
  id: 'igc_1', source: 'instagram_api', igUserId: '1784', username: 'synthetic', name: null, accountType: 'BUSINESS', profilePictureUrl: null,
  followersCount: 10, followsCount: 1, mediaCount: 3, status: 'connected', grantedScopes: [], connectedAt: '2026-12-01T00:00:00Z', tokenExpiresAt: null,
  lastSyncedAt: null, lastSyncAttemptAt: null, lastSyncStatus: null, lastErrorCode: null, lastErrorMessage: null, insightsAvailable: true,
  commentsAvailable: true, authMode: 'unified', webhookStatus: null, webhookFields: [],
} as InstagramConnection;

const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

function show(account: Partial<InstagramConnection> = {}) {
  render(<I18nProvider><ToastProvider><InstagramWebhookPanel account={{ ...ACCOUNT, ...account }} /></ToastProvider></I18nProvider>);
}

describe('Instagram webhook subscription (api mode)', () => {
  beforeEach(() => {
    canManage = true;
    setCsrfToken('csrf-test-token');
  });
  afterEach(() => vi.unstubAllGlobals());

  it('subscribes and repeats the fields Meta confirmed', async () => {
    const fetchMock = vi.fn(async () => reply(200, { subscribedFields: ['comments', 'mentions'], webhookStatus: 'subscribed' }));
    vi.stubGlobal('fetch', fetchMock);
    show();
    expect(screen.getByTestId('ig-webhook-status')).toHaveTextContent('No subscription recorded by NADIA');
    fireEvent.click(screen.getByTestId('ig-webhook-subscribe'));
    expect(await screen.findByText('Meta confirmed the subscription')).toBeInTheDocument();
    expect(screen.getByText('Subscribed fields: comments, mentions')).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('http://api.test/api/v1/integrations/instagram/accounts/igc_1/webhooks/subscribe');
    expect(init.method).toBe('POST');
  });

  it('explains the shared-account refusal (409) next to the buttons', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => reply(409, { error: { code: 'conflict', message: 'Another workspace also receives…', details: { reason: 'shared_with_another_workspace' } } })));
    show({ webhookStatus: 'subscribed', webhookFields: ['comments'] });
    fireEvent.click(screen.getByTestId('ig-webhook-unsubscribe'));
    expect(await screen.findByTestId('ig-webhook-error')).toHaveTextContent(/Another NADIA workspace also receives this Instagram account’s events/);
  });

  it('shows a provider refusal as the server worded it', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => reply(409, { error: { code: 'conflict', message: 'Meta refused: (#10) permission', details: null } })));
    show();
    fireEvent.click(screen.getByTestId('ig-webhook-subscribe'));
    expect(await screen.findByTestId('ig-webhook-error')).toHaveTextContent('Meta refused: (#10) permission');
  });

  it.each([
    [{ canManage: false, account: {} }, 'Only an Owner or Admin can change subscriptions.'],
    [{ canManage: true, account: { authMode: 'instagram_login' as const } }, /Instagram Login receive webhooks through the Meta app dashboard/],
    [{ canManage: true, account: { status: 'needs_reauth' as const } }, 'Reconnect the account before changing its subscription.'],
  ])('offers no button, with a reason, when it cannot act (%#)', async ({ canManage: allowed, account }, reason) => {
    canManage = allowed;
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    show(account);
    expect(screen.getByTestId('ig-webhook-reason')).toHaveTextContent(reason);
    expect(screen.queryByTestId('ig-webhook-subscribe')).toBeNull();
    await waitFor(() => expect(fetchMock).not.toHaveBeenCalled());
  });
});
