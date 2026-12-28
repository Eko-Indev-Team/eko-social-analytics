/**
 * Messaging in api mode: real `/messaging/*` and `/webhooks/*` paths, one idempotency key per composed reply (re-used on a
 * retry, never on a new reply), server refusals shown with their reason, and an AI draft that only fills the composer.
 */
const get = vi.fn();
const post = vi.fn();
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));
vi.mock('@/lib/api/client', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/lib/api/client')>();
  return { ...mod, apiClient: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) } };
});
vi.mock('@/app/AuthContext', () => ({ useAuth: () => ({ can: () => true }) }));

import { configure, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { PreviewStateProvider } from '@/app/PreviewStateContext';
import { ToastProvider } from '@/components/ui/Toast';
import { WebhooksTab } from '@/features/settings/WebhooksTab';
import { clearQueryCache } from '@/hooks/useQuery';
import { I18nProvider } from '@/i18n/I18nContext';
import { ApiError } from '@/lib/api/client';
import MessagesPage from '@/pages/MessagesPage';
import { messagingService, refusalReason } from '@/services/messaging';

configure({ asyncUtilTimeout: 8000 });

const STATUS = { enabled: true, readOnly: false, demoWorkspace: false, humanAgentApproved: false, aiDraftsAvailable: true, aiDraftsReason: null, canReply: true };
const CONV = {
  id: 'mcv_aa01', platform: 'facebook', accountRef: 'fbpg_1', participantName: 'Synthetic Person', lastMessageAt: '2026-12-19T10:00:00Z',
  lastInboundAt: '2026-12-19T10:00:00Z', unreadCount: 0, window: { open: true, tag: null, endsAt: '2026-12-20T10:00:00Z', reason: null },
};
const MSG = { id: 'msg_1', direction: 'inbound', origin: 'customer', text: 'Synthetic question', status: 'received', sentAt: '2026-12-19T10:00:00Z',
  messageTag: null, failureCode: null, failureMessage: null, hasAttachments: false, attachmentTypes: [] };

function routeGets(overrides: Record<string, unknown> = {}) {
  get.mockImplementation(async (path: string) => {
    for (const [prefix, body] of Object.entries(overrides)) if (path.startsWith(prefix)) return body;
    if (path.startsWith('/messaging/status')) return STATUS;
    if (path.startsWith('/messaging/import')) return { run: null, deduplicated: false };
    if (path.startsWith('/messaging/conversations/')) return { conversation: CONV, messages: [MSG] };
    if (path.startsWith('/messaging/conversations')) return { items: [CONV], total: 1, unreadTotal: 0, page: 1, pageSize: 50 };
    throw new Error(`unexpected GET ${path}`);
  });
}

const showInbox = () =>
  render(
    <I18nProvider>
      <ToastProvider>
        <MemoryRouter initialEntries={['/messages?conversation=mcv_aa01']}>
          <PreviewStateProvider>
            <MessagesPage />
          </PreviewStateProvider>
        </MemoryRouter>
      </ToastProvider>
    </I18nProvider>,
  );

beforeEach(() => {
  clearQueryCache();
  get.mockReset();
  post.mockReset();
});

describe('messagingService (api mode)', () => {
  it('uses the server routes and filters', async () => {
    routeGets({ '/webhooks/events': { items: [], total: 0, page: 1, pageSize: 50, counts: {}, retentionDays: 30 } });
    await messagingService.conversations({ platform: 'instagram', unread: true, page: 2 });
    await messagingService.webhookEvents({ source: 'facebook', field: 'messages', status: 'failed', page: 1 });
    expect(get.mock.calls.map((c) => c[0])).toEqual(['/messaging/conversations?platform=instagram&unread=true&page=2', '/webhooks/events?source=facebook&field=messages&status=failed&page=1']);
  });

  it('reads the refusal reason from the error envelope', () => {
    const err = new ApiError('No', 409, 'conflict', { error: { code: 'conflict', details: { reason: 'outside_window' } } });
    expect(refusalReason(err)).toBe('outside_window');
    expect(refusalReason(new ApiError('Demo', 409, 'demo_workspace'))).toBe('demo_workspace');
  });
});

describe('Messages composer (api mode)', () => {
  it('sends a typed reply once with an idempotency key and re-uses that key on a retry of the same reply', async () => {
    routeGets();
    post.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    post.mockResolvedValueOnce({ message: { ...MSG, id: 'msg_2', direction: 'outbound', origin: 'staff', status: 'sent' }, conversation: CONV });
    showInbox();
    const box = await screen.findByRole('textbox', { name: 'Reply' });
    fireEvent.change(box, { target: { value: 'Synthetic answer' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/ }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    await screen.findByText('Failed to fetch');
    fireEvent.click(screen.getByRole('button', { name: /Send/ }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    const [first, second] = post.mock.calls;
    expect(first[0]).toBe('/messaging/conversations/mcv_aa01/messages');
    expect(first[1]).toMatchObject({ text: 'Synthetic answer', origin: 'staff' });
    expect(first[1].idempotencyKey).toMatch(/^ui-[a-f0-9]{32}$/);
    expect(second[1].idempotencyKey).toBe(first[1].idempotencyKey);
    await waitFor(() => expect(box).toHaveValue(''));
  });

  it('explains a server refusal with its reason', async () => {
    routeGets();
    post.mockRejectedValueOnce(new ApiError('Refused', 409, 'conflict', { error: { code: 'conflict', details: { reason: 'messaging_disabled' } } }));
    showInbox();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Reply' }), { target: { value: 'Hello' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/ }));
    expect(await screen.findByText('Messaging is switched off on this server (MESSAGING_ENABLED). Nothing was sent.')).toBeInTheDocument();
  });

  it('an AI draft only fills the composer; sending it is a separate human click marked ai_draft', async () => {
    routeGets();
    post.mockImplementation(async (path: string) => {
      if (path.endsWith('/draft')) return { text: 'Synthetic draft', uncertainty: 'low', injectionSuspected: false, requiresHumanSend: true };
      return { message: { ...MSG, id: 'msg_3', direction: 'outbound', origin: 'ai_draft', status: 'sent' }, conversation: CONV };
    });
    showInbox();
    fireEvent.click(await screen.findByRole('button', { name: /Suggest a reply/ }));
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Reply' })).toHaveValue('Synthetic draft'));
    expect(screen.getByText('AI draft: read and edit it. Nothing is sent until you press Send.')).toBeInTheDocument();
    expect(post.mock.calls.map((c) => c[0])).toEqual(['/messaging/conversations/mcv_aa01/draft']);
    fireEvent.click(screen.getByRole('button', { name: /Send/ }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(post.mock.calls[1][1]).toMatchObject({ text: 'Synthetic draft', origin: 'ai_draft' });
  });

  it('blocks the composer when the server says replies are off (read-only mode)', async () => {
    routeGets({ '/messaging/status': { ...STATUS, readOnly: true, canReply: false } });
    showInbox();
    expect(await screen.findByText('NADIA is in read-only integration mode: you can read conversations, but replies are not sent.')).toBeInTheDocument();
    expect(await screen.findByRole('textbox', { name: 'Reply' })).toBeDisabled();
  });
});

describe('WebhooksTab (api mode)', () => {
  it('shows this workspace’s events with counts, and explains why a subscription cannot be changed', async () => {
    get.mockImplementation(async (path: string) => {
      if (path.startsWith('/webhooks/events'))
        return { items: [{ id: 'mwh_1', source: 'instagram', object: 'instagram', field: 'messages', status: 'failed', attempts: 2, resultCode: 'token_expired',
          errorMessage: null, receivedAt: '2026-12-19T09:00:00Z', processedAt: null, nextAttemptAt: null }], total: 1, page: 1, pageSize: 50, counts: { failed: 1 }, retentionDays: 30 };
      if (path.startsWith('/webhooks/status'))
        return { messagingEnabled: false, subscriptions: [{ source: 'instagram', endpointConfigured: true, account: 'igc_1', accountLabel: '@synthetic', subscribedFields: [],
          messagingFieldSubscribed: false, canSubscribe: false, refusal: 'instagram_login_dashboard', refusalMessage: 'x' }] };
      if (path.startsWith('/ops/status')) return { generatedAt: '2026-12-19T09:00:00Z', background: { configured: true, workerLastSeen: null, schedulerLastSeen: null, appRateLimitPausedUntil: null } };
      throw new Error(`unexpected GET ${path}`);
    });
    render(<I18nProvider><ToastProvider><MemoryRouter><PreviewStateProvider><WebhooksTab /></PreviewStateProvider></MemoryRouter></ToastProvider></I18nProvider>);
    expect(await screen.findByText('token_expired')).toBeInTheDocument();
    expect(screen.getByText(/Failed: 1/)).toBeInTheDocument();
    expect(screen.getByText(/Instagram Login receive webhooks through the Meta app dashboard/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Subscribe' })).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'failed' } });
    await waitFor(() => expect(get.mock.calls.some((c) => c[0] === '/webhooks/events?status=failed&page=1')).toBe(true));
  });
});

describe('Import old conversations', () => {
  const RUN = { id: 'mir_1', status: 'queued', queuedAt: '2026-12-28T10:00:00Z', startedAt: null, finishedAt: null,
    counts: { accounts: [], conversations: 0, messagesSaved: 0, duplicates: 0, skipped: 0, capped: false }, errorCode: null, errorMessage: null };
  const DONE = { ...RUN, status: 'succeeded', finishedAt: '2026-12-28T10:01:00Z',
    counts: { accounts: [{ platform: 'instagram', accountRef: 'igc_1', status: 'unsupported_setup', conversations: 0, messagesSaved: 0 }],
      conversations: 3, messagesSaved: 7, duplicates: 2, skipped: 0, capped: false } };

  it('starts the import, shows the counts when it ends and refreshes the conversation list', async () => {
    let current: unknown = { run: null, deduplicated: false };
    routeGets();
    get.mockImplementation(((base) => async (path: string) => (path === '/messaging/import' ? current : base(path)))(get.getMockImplementation()!));
    post.mockImplementation(async (path: string) => {
      expect(path).toBe('/messaging/import');
      current = { run: RUN, deduplicated: false };
      return current;
    });
    showInbox();
    const button = await screen.findByRole('button', { name: /Import old conversations/ });
    expect(button).toBeEnabled();
    const listCalls = () => get.mock.calls.filter((c) => /^\/messaging\/conversations(\?|$)/.test(String(c[0]))).length;
    fireEvent.click(button);
    expect(await screen.findByText('Importing old conversations…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Importing…/ })).toBeDisabled();
    const before = listCalls();
    current = { run: DONE, deduplicated: false };
    expect(await screen.findByText('Last import: 3 conversations, 7 messages saved, 2 already here.', {}, { timeout: 8000 })).toBeInTheDocument();
    expect(screen.getByText(/Instagram account skipped: Instagram accounts connected through Facebook Login/)).toBeInTheDocument();
    await waitFor(() => expect(listCalls()).toBeGreaterThan(before));
    expect(post).toHaveBeenCalledTimes(1);
  }, 20000);

  it('is disabled with the reason while messaging is off', async () => {
    routeGets({ '/messaging/status': { ...STATUS, enabled: false, canReply: false } });
    showInbox();
    const button = await screen.findByRole('button', { name: /Import old conversations/ });
    expect(button).toBeDisabled();
    expect(screen.getByText('Messaging is switched off on this server (MESSAGING_ENABLED), so old conversations cannot be imported.')).toBeInTheDocument();
    fireEvent.click(button);
    expect(post).not.toHaveBeenCalled();
  });

  it('shows the notice above the inbox in readable theme colours (not the pale amber text)', async () => {
    routeGets({ '/messaging/status': { ...STATUS, enabled: false, readOnly: true, canReply: false } });
    showInbox();
    const note = await screen.findByText(/Messaging is switched off on this server: new messages are not fetched/);
    const box = note.closest('[role="status"]') as HTMLElement;
    expect(box).toHaveClass('text-text-primary', 'bg-status-paused-subtle');
    expect(box.className).not.toMatch(/amber/);
  });
});
