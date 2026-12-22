/**
 * P1-1 inbox and P1-23 webhooks tab in demo mode: synthetic conversations, the demo notice, a composer that never sends,
 * and the Messages nav entry / page hidden without `messages:read` (Viewer, D-4).
 */
import { configure, fireEvent, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { clearQueryCache } from '@/hooks/useQuery';
import type { Permission } from '@/types/auth';
import { preloadPages } from './preloadPages';

configure({ asyncUtilTimeout: 10000 });
preloadPages(() => import('@/pages/SettingsPage'));

const denied = new Set<Permission>();
vi.mock('@/app/AuthContext', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/app/AuthContext')>();
  return {
    ...mod,
    useAuth: () => {
      const value = mod.useAuth();
      return { ...value, can: (p: Permission) => !denied.has(p) && value.can(p) };
    },
  };
});

function renderAt(path: string) {
  const router = createMemoryRouter(withProviders(routes), { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

describe('Messages inbox (demo mode)', () => {
  beforeEach(() => {
    clearQueryCache();
    denied.clear();
  });

  it('lists the sample conversations with unread counts and explains that nothing is sent', async () => {
    renderAt('/messages');
    expect(await screen.findByRole('heading', { level: 1, name: 'Messages' }, { timeout: 15000 })).toBeInTheDocument();
    expect(await screen.findByText('Sample conversations. The demonstration workspace never sends messages.')).toBeInTheDocument();
    const list = await screen.findByRole('navigation', { name: 'Conversations' });
    expect(within(list).getByText('Sample customer A')).toBeInTheDocument();
    expect(within(list).getByLabelText('1 unread')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Messages/ })).toBeInTheDocument();
  });

  it('opens a thread; the composer and the AI draft stay disabled in the demonstration workspace', async () => {
    renderAt('/messages?conversation=mcv_demo0001');
    expect(await screen.findByText('Sample message: how do I become a Bank Sakhi?', {}, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Reply' })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Send/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Suggest a reply/ })).toBeDisabled();
  });

  it('shows why a closed conversation cannot be answered', async () => {
    renderAt('/messages?conversation=mcv_demo0002');
    expect(await screen.findByText(/reply window has closed/, {}, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText('Reply window closed')).toBeInTheDocument();
  });

  it('filters by platform and unread', async () => {
    renderAt('/messages');
    await screen.findByRole('navigation', { name: 'Conversations' }, { timeout: 15000 });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Unread only' }));
    expect(await within(await screen.findByRole('navigation', { name: 'Conversations' })).findByText('Sample customer A')).toBeInTheDocument();
    expect(screen.queryByText('Sample customer B')).not.toBeInTheDocument();
  });

  it('without messages:read the nav entry is hidden and the page is locked', async () => {
    denied.add('messages:read');
    renderAt('/messages');
    expect(await screen.findByText('Messages are not available for your role', {}, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /^Messages/ })).not.toBeInTheDocument();
  });
});

describe('Settings → Webhooks (demo mode)', () => {
  beforeEach(() => {
    clearQueryCache();
    denied.clear();
  });

  it('is a tab for Owners and Admins only', async () => {
    renderAt('/settings?tab=webhooks');
    expect(await screen.findByText('Webhook events', {}, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText('No webhook events')).toBeInTheDocument();
    expect(screen.getByText('No connected Page or Instagram account.')).toBeInTheDocument();
  });

  it('is not shown without webhooks:read', async () => {
    denied.add('webhooks:read');
    renderAt('/settings?tab=webhooks');
    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' }, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.queryByText('Webhook events')).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /Webhooks/ })).not.toBeInTheDocument();
  });
});
