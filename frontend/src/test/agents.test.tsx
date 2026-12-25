/**
 * Agents screens in demo mode (sample data): the Agents page (cards, autonomy, settings drawer, kill switch), the inbox
 * actions (approve, edit & approve with edit distance, reject with a reason, undo) and the runs timeline trace.
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsInboxPage from '@/pages/agents/AgentsInboxPage';
import AgentsMetricsPage from '@/pages/agents/AgentsMetricsPage';
import AgentsPage from '@/pages/agents/AgentsPage';
import AgentsRunsPage from '@/pages/agents/AgentsRunsPage';
import { agentsService, editDistance } from '@/services/agents';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => clearQueryCache());

describe('editDistance', () => {
  it('counts character edits like the server', () => {
    expect(editDistance('kitten', 'sitting')).toBe(3);
    expect(editDistance('Hello world', 'Hello there')).toBe(5);
    expect(editDistance('', 'abc')).toBe(3);
  });
});

describe('Agents page', () => {
  it('shows all seventeen agents, marks sample data, and only ops_watchdog is live', async () => {
    renderAt('/agents', <AgentsPage />);
    const ops = await screen.findByTestId('agent-card-ops_watchdog');
    expect(screen.getAllByTestId(/^agent-card-/)).toHaveLength(17);
    expect(screen.getAllByText('Sample data').length).toBeGreaterThan(0);
    expect(within(ops).getByText('Active')).toBeInTheDocument();
    // Any agent that is still a stub (Phase 1 teams build the others) is "Coming soon" and cannot run.
    const stub = (await agentsService.list()).find((a) => !a.implemented);
    if (stub) {
      const card = screen.getByTestId(`agent-card-${stub.key}`);
      expect(within(card).getByText('Coming soon')).toBeInTheDocument();
      expect(within(card).getByRole('button', { name: 'Run now' })).toBeDisabled();
    }
  });

  it('changes autonomy and saves limits from the settings drawer', async () => {
    renderAt('/agents', <AgentsPage />);
    const ops = await screen.findByTestId('agent-card-ops_watchdog');
    fireEvent.change(within(ops).getByRole('combobox', { name: /Autonomy level/ }), { target: { value: '2' } });
    await waitFor(async () => expect((await agentsService.list()).find((a) => a.key === 'ops_watchdog')?.autonomyLevel).toBe(2));

    fireEvent.click(within(ops).getByRole('button', { name: /Settings for/ }));
    const drawer = await screen.findByRole('dialog');
    expect(within(drawer).getByLabelText('Schedule')).toHaveValue('every 15m');
    fireEvent.change(within(drawer).getByLabelText('Max actions per day'), { target: { value: '30' } });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect((await agentsService.list()).find((a) => a.key === 'ops_watchdog')?.limits.daily_action_cap).toBe(30));

  });
});

describe('Agents inbox', () => {
  it('lists waiting actions with the why panel, confidence and risk', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_token');
    expect(within(card).getByText('Why')).toBeInTheDocument();
    expect(within(card).getByText('A requested scope is missing from the granted scopes.')).toBeInTheDocument();
    expect(within(card).getByText('Confidence 97%')).toBeInTheDocument();
    expect(within(card).getByText('Low risk')).toBeInTheDocument();
    expect(within(card).getByRole('link', { name: /How to fix/ })).toHaveAttribute('href', '/settings?tab=instagram');
  });

  it('approves an action as drafted', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_zero_leads');
    fireEvent.click(within(card).getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(screen.queryByTestId('inbox-card-aga_demo_zero_leads')).not.toBeInTheDocument());
    const done = (await agentsService.inbox('done')).find((a) => a.id === 'aga_demo_zero_leads');
    expect(done?.status).toBe('done');
    expect(done?.canUndo).toBe(true);
  });

  it('edits then approves, storing the final payload', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_token');
    expect(within(card).getByRole('button', { name: 'Edit & approve' })).toBeDisabled();
    fireEvent.change(within(card).getByLabelText('Title'), { target: { value: 'Reconnect @ekoindia this week' } });
    expect(within(card).getByRole('button', { name: 'Approve' })).toBeDisabled();
    fireEvent.click(within(card).getByRole('button', { name: 'Edit & approve' }));
    await waitFor(() => expect(screen.queryByTestId('inbox-card-aga_demo_token')).not.toBeInTheDocument());
    const done = (await agentsService.inbox('all')).find((a) => a.id === 'aga_demo_token');
    expect(done?.finalPayload?.title).toBe('Reconnect @ekoindia this week');
    expect(done?.payload.title).toBe('Instagram @ekoindia is missing the comments permission');
  });

  it('rejects with a reason', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_spike');
    fireEvent.click(within(card).getByRole('button', { name: 'Reject' }));
    fireEvent.change(within(card).getByLabelText('Reason for rejecting'), { target: { value: 'Planned festival budget' } });
    fireEvent.click(within(card).getByRole('button', { name: 'Confirm reject' }));
    await waitFor(() => expect(screen.queryByTestId('inbox-card-aga_demo_spike')).not.toBeInTheDocument());
    const rejected = (await agentsService.inbox('rejected')).find((a) => a.id === 'aga_demo_spike');
    expect(rejected?.result).toEqual({ reason: 'Planned festival budget' });
  });

  it('undoes a done action from the Done tab', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    await screen.findByRole('tablist', { name: 'Status' });
    fireEvent.click(screen.getByRole('tab', { name: 'Done' }));
    const card = await screen.findByTestId('inbox-card-aga_demo_fb_sync');
    fireEvent.click(within(card).getByRole('button', { name: 'Undo' }));
    await waitFor(async () => expect((await agentsService.inbox('undone')).some((a) => a.id === 'aga_demo_fb_sync')).toBe(true));
  });
});

describe('Agents activity and metrics', () => {
  it('opens the thinking trace of a run', async () => {
    renderAt('/agents/runs', <AgentsRunsPage />);
    const run = await screen.findByTestId('run-agr_demo_01');
    fireEvent.click(within(run).getByRole('button', { name: 'Thinking trace' }));
    expect(await within(run).findByText('1. What it saw')).toBeInTheDocument();
    expect(within(run).getByText('2. What it proposed and what happened')).toBeInTheDocument();
    expect(within(run).getAllByText(/already raised, skipped/).length).toBeGreaterThan(0);
  });

  it('shows the KPI cards and runs the evaluation', async () => {
    renderAt('/agents/metrics', <AgentsMetricsPage />);
    expect(await screen.findByText('Acceptance rate')).toBeInTheDocument();
    expect(screen.getByText('Avg. edit distance')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Run evaluation' }));
    expect(await screen.findByText('5/5 passed')).toBeInTheDocument();
  });
});

describe('kill switch (runs last: it cancels the sample proposals)', () => {
  it('stops an agent and cancels its open proposals', async () => {
    renderAt('/agents', <AgentsPage />);
    await screen.findByTestId('agent-card-ops_watchdog');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.click(within(await screen.findByTestId('agent-card-ops_watchdog')).getByRole('button', { name: 'Kill' }));
    await waitFor(async () => expect((await agentsService.list()).find((a) => a.key === 'ops_watchdog')?.enabled).toBe(false));
    expect(confirm).toHaveBeenCalled();
    confirm.mockRestore();
    expect(await agentsService.inbox('proposed', 'ops_watchdog')).toEqual([]);
  });
});
