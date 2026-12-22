import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { GrantStatus } from '@/features/accounts/GrantRemoval';
import { I18nProvider } from '@/i18n/I18nContext';

describe('provider access after disconnect', () => {
  it.each([
    ['confirmed', 'Meta confirmed removal'], ['failed', 'Meta refused removal'],
    ['unknown', 'Removal unconfirmed. Reconnect blocked.'], ['pending', 'Pending'], ['in_progress', 'Pending'],
    ['manually_resolved', 'Manually recorded'], ['skipped_shared', 'Another connection uses this login'],
    ['not_supported', 'No removal request sent'], ['local_only', 'No removal request sent'],
  ])('keeps local and provider results distinct for %s', (state, label) => {
    render(<I18nProvider><GrantStatus entry={{id: 'r', label: 'Example', state, contract: 'instagram_login',
      canRecord: ['unknown', 'not_supported'].includes(state), canCheck: state === 'unknown'}} /></I18nProvider>);
    expect(screen.getByText(/Disconnected in NADIA/)).toBeInTheDocument();
    expect(screen.getByText(label)).toBeInTheDocument();
    if (state === 'unknown') {
      expect(screen.getByText('Check again')).toBeInTheDocument();
      expect(screen.queryByText('Meta confirmed removal')).not.toBeInTheDocument();
    }
    if (state === 'not_supported') expect(screen.getByText(/Apps and websites/)).toBeInTheDocument();
  });
});

describe('X-6: send a failed removal again', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('asks for confirmation, then posts POST /revocations/{id}/retry with confirm', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({}), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(<I18nProvider><GrantStatus entry={{id: 'rev_1', label: 'Example', state: 'failed', contract: 'instagram_login',
      canRecord: true, canCheck: false, canRetry: true}} /></I18nProvider>);
    fireEvent.click(screen.getByTestId('revocation-retry'));
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Yes, ask Meta again'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(String(url)).toMatch(/\/revocations\/rev_1\/retry$/);
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ confirm: true });
  });

  it('offers no retry when the server says it is not allowed', () => {
    render(<I18nProvider><GrantStatus entry={{id: 'rev_2', label: 'Example', state: 'confirmed', contract: 'instagram_login',
      canRecord: false, canCheck: false, canRetry: false}} /></I18nProvider>);
    expect(screen.queryByTestId('revocation-retry')).toBeNull();
  });
});
