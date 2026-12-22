/** X-6: "Copy text" on an agent proposal copies the text and records the copy signal (POST /agents/actions/{id}/copy). */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0 },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ToastProvider } from '@/components/ui/Toast';
import { demoAgentActions } from '@/data/agents';
import { InboxCard } from '@/features/agents/InboxCard';
import { setCsrfToken } from '@/lib/api/client';

describe('agent proposal copy signal (api mode)', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('copies the proposed text, then posts the copy signal', async () => {
    setCsrfToken('csrf-test-token');
    const action = demoAgentActions.find((a) => a.editableFields.includes('body'))!;
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const noop = () => undefined;
    render(
      <MemoryRouter>
        <ToastProvider>
          <InboxCard action={action} canDecide={false} onApprove={noop} onModify={noop} onReject={noop} onUndo={noop} />
        </ToastProvider>
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('agent-action-copy'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining(String(action.payload.body)));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`http://api.test/api/v1/agents/actions/${action.id}/copy`);
    expect(init.method).toBe('POST');
  });

  it('does not post the signal when the copy itself fails', async () => {
    const action = demoAgentActions.find((a) => a.editableFields.includes('body'))!;
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => { throw new Error('denied'); }) } });
    const noop = () => undefined;
    render(
      <MemoryRouter>
        <ToastProvider>
          <InboxCard action={action} canDecide={false} onApprove={noop} onModify={noop} onReject={noop} onUndo={noop} />
        </ToastProvider>
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('agent-action-copy'));
    expect(await screen.findByText('Copy failed')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
