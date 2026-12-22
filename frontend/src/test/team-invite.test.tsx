/**
 * P2-4 in api mode (mocked fetch): "Resend" on a pending invitation asks the server for a new one-time link (the old
 * link stops working server-side) and shows it; when SMTP e-mailed it the dialog says so, otherwise the copy-link
 * fallback is the only way to send it. Never a toast-only control.
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { configure, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { TeamTab } from '@/features/settings/TeamTab';
import { clearQueryCache } from '@/hooks/useQuery';
import { setCsrfToken } from '@/lib/api/client';

configure({ asyncUtilTimeout: 8000 });

const me = (permissions: string[]) => ({
  user: { id: 'usr_1', name: 'Olivia Owner', email: 'owner@example.test', isPlatformAdmin: false },
  member: { id: 'm1', name: 'Olivia Owner', email: 'owner@example.test', role: 'Owner', access: 'Owner', status: 'active', lastActive: 'now' },
  workspace: { id: 'ws-1', name: 'Test Workspace' },
  role: 'Owner',
  permissions,
  csrfToken: 'csrf-test-token',
  session: { id: 's1', createdAt: '2026-11-01T00:00:00Z', lastSeenAt: '2026-11-01T00:00:00Z', idleExpiresAt: '2026-11-01T02:00:00Z', absoluteExpiresAt: '2026-11-02T00:00:00Z', current: true },
});
const team = [
  { id: 'm1', name: 'Olivia Owner', email: 'owner@example.test', role: 'Owner', access: 'Owner', status: 'active', lastActive: 'now' },
  { id: 'usr-pending', name: 'Priya', email: 'priya@example.test', role: 'Analyst', access: 'Viewer', status: 'invited', lastActive: 'Invite pending' },
];
const json = (code: number, body: unknown) => new Response(JSON.stringify(body), { status: code, headers: { 'Content-Type': 'application/json' } });

function mockFetch(resend: { status?: number; body: unknown }, permissions = ['read', 'write', 'team:manage', 'admins:manage']) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.endsWith('/auth/me')) return json(200, me(permissions));
    if (url.endsWith('/workspace/members/usr-pending/invitation') && init?.method === 'POST') return json(resend.status ?? 200, resend.body);
    if (url.endsWith('/workspace/members')) return json(200, team);
    return json(404, { error: { code: 'not_found', message: 'Not found' } });
  }));
  return calls;
}

function renderTeam() {
  const router = createMemoryRouter(withProviders([{ path: '/settings', element: <TeamTab /> }]), { initialEntries: ['/settings'] });
  return render(<RouterProvider router={router} />);
}

const reissued = (emailSent: boolean) => ({ ...team[1], inviteUrl: 'https://app.example.test/accept-invite#token=NEWTOKEN', inviteExpiresInHours: 72, emailSent });

beforeEach(() => {
  clearQueryCache();
  setCsrfToken(null);
});
afterEach(() => vi.unstubAllGlobals());

describe('Resend invitation (P2-4, api mode)', () => {
  it('without SMTP: asks the server for a new link and shows the copy-link fallback', async () => {
    const calls = mockFetch({ body: reissued(false) });
    renderTeam();
    fireEvent.click(await screen.findByRole('button', { name: 'Resend' }));
    expect(await screen.findByText('Invitation ready')).toBeInTheDocument();
    expect(screen.getByDisplayValue('https://app.example.test/accept-invite#token=NEWTOKEN')).toBeInTheDocument();
    expect(screen.getByTestId('invite-link-note')).toHaveTextContent('No email was sent');
    expect(screen.getByText('The previous invitation link no longer works.')).toBeInTheDocument();
    expect(calls.filter((c) => c.url.endsWith('/workspace/members/usr-pending/invitation') && c.init?.method === 'POST')).toHaveLength(1);
  });

  it('with SMTP: says the new link was e-mailed', async () => {
    mockFetch({ body: reissued(true) });
    renderTeam();
    fireEvent.click(await screen.findByRole('button', { name: 'Resend' }));
    expect(await screen.findByText('Invitation e-mailed')).toBeInTheDocument();
    expect(screen.getByText('We e-mailed a one-time link to priya@example.test.')).toBeInTheDocument();
  });

  it('shows the server error when the resend is refused', async () => {
    mockFetch({ status: 409, body: { error: { code: 'conflict', message: 'priya@example.test has no pending invitation to resend.' } } });
    renderTeam();
    fireEvent.click(await screen.findByRole('button', { name: 'Resend' }));
    expect(await screen.findByText('Could not resend the invitation')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Invitation ready')).not.toBeInTheDocument());
  });
});
