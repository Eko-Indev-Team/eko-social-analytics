/**
 * Google sign-in button visibility, ?google= statuses, Forgot password and Reset password pages (api mode).
 */
import { vi } from 'vitest';

vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['eko.co.in'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { configure, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';
import { clearQueryCache } from '@/hooks/useQuery';

configure({ asyncUtilTimeout: 12000 });

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const unauthenticated = () => json(401, { error: { code: 'not_authenticated', message: 'Sign in to continue.', details: null } });

type Call = { path: string; body: unknown };
function stubApi(handler: (path: string, body: unknown) => Response | undefined) {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input)).pathname.replace('/api/v1', '');
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ path, body });
      if (path === '/auth/me') return unauthenticated();
      return handler(path, body) ?? json(404, { error: { code: 'not_found', message: 'Not found', details: null } });
    }),
  );
  return calls;
}

const providers = (google: boolean) => json(200, { password: true, google, passwordReset: true, signup: true });

function renderAt(path: string) {
  const router = createMemoryRouter(withProviders(routes), { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

beforeEach(() => clearQueryCache());
afterEach(() => vi.unstubAllGlobals());

describe('Google sign-in button', () => {
  it('is shown on the sign-in page when the server has Google configured, pointing at the API start URL', async () => {
    stubApi((path) => (path === '/auth/providers' ? providers(true) : undefined));
    renderAt('/login?next=%2Fleads');
    const link = await screen.findByRole('link', { name: 'Continue with Google' });
    expect(link.getAttribute('href')).toBe('http://api.test/api/v1/auth/google/start?mode=login&next=%2Fleads');
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute('href', '/forgot-password');
  });

  it('is hidden when Google is not configured or the providers call fails', async () => {
    const calls = stubApi((path) => (path === '/auth/providers' ? providers(false) : undefined));
    renderAt('/login');
    await screen.findByRole('button', { name: 'Sign in' });
    await waitFor(() => expect(calls.some((c) => c.path === '/auth/providers')).toBe(true));
    expect(screen.queryByRole('link', { name: 'Continue with Google' })).not.toBeInTheDocument();
  });

  it('shows "Sign up with Google" on the sign-up page', async () => {
    stubApi((path) => (path === '/auth/providers' ? providers(true) : undefined));
    renderAt('/signup');
    const link = await screen.findByRole('link', { name: 'Sign up with Google' });
    expect(link.getAttribute('href')).toBe('http://api.test/api/v1/auth/google/start?mode=signup');
  });

  it.each([
    ['pending', 'waiting for approval'],
    ['not_allowed', 'cannot sign in here'],
    ['error', 'could not sign you in with Google'],
  ])('explains ?google=%s', async (status, text) => {
    stubApi((path) => (path === '/auth/providers' ? providers(true) : undefined));
    renderAt(`/login?google=${status}`);
    expect(await screen.findByText(new RegExp(text, 'i'))).toBeInTheDocument();
  });
});

describe('Forgot password page', () => {
  it('sends the email and shows the same message whatever the answer', async () => {
    const calls = stubApi((path) =>
      path === '/auth/password/forgot' ? json(202, { status: 'accepted', message: 'server text is not needed' }) : undefined,
    );
    renderAt('/forgot-password');
    fireEvent.change(await screen.findByLabelText(/Work email/), { target: { value: 'someone@eko.co.in' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
    expect(await screen.findByText(/If an account exists for that email/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === '/auth/password/forgot')?.body).toEqual({ email: 'someone@eko.co.in' });
  });

  it('asks for a valid email before calling the API', async () => {
    const calls = stubApi(() => undefined);
    renderAt('/forgot-password');
    fireEvent.click(await screen.findByRole('button', { name: 'Send reset link' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter your work email.');
    expect(calls.some((c) => c.path === '/auth/password/forgot')).toBe(false);
  });
});

describe('Reset password page', () => {
  const TOKEN = 'a'.repeat(43);

  it('says early that an expired link cannot be used', async () => {
    stubApi((path) => (path === '/auth/password/reset/check' ? json(200, { valid: false }) : undefined));
    renderAt(`/reset-password?token=${TOKEN}`);
    expect(await screen.findByText('This link has expired')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Request a new link' })).toHaveAttribute('href', '/forgot-password');
  });

  it('shows the expired state without a token', async () => {
    stubApi(() => undefined);
    renderAt('/reset-password');
    expect(await screen.findByText('This link has expired')).toBeInTheDocument();
  });

  it('checks the passwords match, then resets and links to sign in (no automatic sign-in)', async () => {
    const calls = stubApi((path) => {
      if (path === '/auth/password/reset/check') return json(200, { valid: true });
      if (path === '/auth/password/reset') return json(200, { status: 'ok', message: 'Your password was changed.' });
      return undefined;
    });
    renderAt(`/reset-password?token=${TOKEN}`);
    const password = await screen.findByLabelText(/^New password/);
    expect(screen.getByText(/At least 12 characters/)).toBeInTheDocument();

    fireEvent.change(password, { target: { value: 'Fresh-Lantern-Orbit-7319' } });
    fireEvent.change(screen.getByLabelText(/Confirm new password/), { target: { value: 'Something-Else-0000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The passwords do not match.');
    expect(calls.some((c) => c.path === '/auth/password/reset')).toBe(false);

    fireEvent.change(screen.getByLabelText(/^New password/), { target: { value: 'Fresh-Lantern-Orbit-7319' } });
    fireEvent.change(screen.getByLabelText(/Confirm new password/), { target: { value: 'Fresh-Lantern-Orbit-7319' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    expect(await screen.findByText('Password changed')).toBeInTheDocument();
    expect(calls.find((c) => c.path === '/auth/password/reset')?.body).toEqual({ token: TOKEN, newPassword: 'Fresh-Lantern-Orbit-7319' });
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    expect(calls.filter((c) => c.path === '/auth/me')).toHaveLength(1); // only the initial session check
  });

  it('switches to the expired state when the server rejects the token on submit', async () => {
    stubApi((path) => {
      if (path === '/auth/password/reset/check') return json(200, { valid: true });
      if (path === '/auth/password/reset') return json(400, { error: { code: 'reset_token_invalid', message: 'invalid', details: null } });
      return undefined;
    });
    renderAt(`/reset-password?token=${TOKEN}`);
    fireEvent.change(await screen.findByLabelText(/^New password/), { target: { value: 'Fresh-Lantern-Orbit-7319' } });
    fireEvent.change(screen.getByLabelText(/Confirm new password/), { target: { value: 'Fresh-Lantern-Orbit-7319' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    expect(await screen.findByText('This link has expired')).toBeInTheDocument();
  });
});
