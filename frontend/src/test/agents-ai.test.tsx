/**
 * AI fallback in the Agents screens (demo mode, where AI is never called): the card line "AI: on/off · N calls today /
 * limit", the AI toggle in the settings drawer, and the AI usage card on the Metrics page.
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsMetricsPage from '@/pages/agents/AgentsMetricsPage';
import AgentsPage from '@/pages/agents/AgentsPage';
import { agentsService } from '@/services/agents';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => clearQueryCache());

describe('Agents AI', () => {
  it('shows the AI line only on agents with an AI fallback', async () => {
    renderAt('/agents', <AgentsPage />);
    await screen.findByTestId('agent-card-ops_watchdog');
    expect(screen.getByTestId('agent-ai-engagement_responder')).toHaveTextContent('AI: off');
    expect(screen.getByTestId('agent-ai-engagement_responder')).toHaveTextContent('0 calls today / 20');
    expect(screen.queryByTestId('agent-ai-reporter')).not.toBeInTheDocument();
  });

  it('turns the AI toggle on in the settings drawer', async () => {
    renderAt('/agents', <AgentsPage />);
    const card = await screen.findByTestId('agent-card-ops_watchdog');
    fireEvent.click(within(card).getByRole('button', { name: /Settings for/ }));
    const drawer = await screen.findByRole('dialog');
    expect(within(drawer).getByText('AI is not configured on this server, so templates are always used.')).toBeInTheDocument();
    fireEvent.click(within(drawer).getByRole('switch', { name: /Use AI for cases the rules cannot handle/ }));
    fireEvent.click(within(drawer).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect((await agentsService.list()).find((a) => a.key === 'ops_watchdog')?.settings.ai).toBe(true));
  });

  it('shows the AI usage card on the metrics page', async () => {
    renderAt('/agents/metrics', <AgentsMetricsPage />);
    const card = await screen.findByTestId('agents-ai-usage');
    expect(within(card).getByText('AI calls today')).toBeInTheDocument();
    expect(within(card).getByText('AI calls this hour')).toBeInTheDocument();
    expect(within(card).getByText('Cache hits today')).toBeInTheDocument();
    expect(within(card).getByText('No agent needed AI in this period.')).toBeInTheDocument();
  });
});
