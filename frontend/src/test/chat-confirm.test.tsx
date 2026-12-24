/**
 * Chat with NADIA: after an agent is switched on/off from the chat's confirm card, every open view of agent state
 * (Agents page, inbox, runs, metrics, activity) refetches, so the open Agents page shows the new state without a reload.
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { AGENT_STATE_QUERY_PREFIXES, confirmChatAction } from '@/features/chat/NadiaChat';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsPage from '@/pages/agents/AgentsPage';
import { agentsService } from '@/services/agents';
import { chatService, type ChatReply } from '@/services/chat';

const reply: ChatReply = { tier: 'instant', lang: 'en', text: 'Reporter is on.', cards: [], ms: 1, suggestions: [] };
const action = { kind: 'agent_toggle', key: 'ops_watchdog', enabled: true } as const;

function renderAgents() {
  const router = createMemoryRouter(withProviders([{ path: '/agents', element: <AgentsPage /> }]), { initialEntries: ['/agents'] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => clearQueryCache());
afterEach(() => vi.restoreAllMocks());

describe('chat confirm refreshes agent views', () => {
  it('covers the Agents page, inbox, runs, metrics and activity keys', () => {
    for (const key of ['agents:list', 'agents:inbox:all:', 'agents:runs:', 'agents:metrics', 'activity:list'])
      expect(AGENT_STATE_QUERY_PREFIXES.some((p) => key.startsWith(p))).toBe(true);
  });

  it('refetches the open Agents page after a successful /chat/confirm', async () => {
    const original = agentsService.list;
    const list = vi.spyOn(agentsService, 'list').mockImplementation(() => original());
    const confirm = vi.spyOn(chatService, 'confirm').mockResolvedValue(reply);
    renderAgents();
    await screen.findByTestId('agent-card-ops_watchdog');
    const before = list.mock.calls.length;

    await act(async () => {
      await expect(confirmChatAction(action)).resolves.toEqual(reply);
    });
    expect(confirm).toHaveBeenCalledWith({ ...action, lang: 'en' });
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(before));
  });

  it('does not refetch when the confirm fails', async () => {
    const original = agentsService.list;
    const list = vi.spyOn(agentsService, 'list').mockImplementation(() => original());
    vi.spyOn(chatService, 'confirm').mockRejectedValue(new Error('403'));
    renderAgents();
    await screen.findByTestId('agent-card-ops_watchdog');
    const before = list.mock.calls.length;

    await act(async () => {
      await expect(confirmChatAction(action)).rejects.toThrow('403');
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(list.mock.calls.length).toBe(before);
  });
});
