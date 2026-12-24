/**
 * The redesigned approval inbox (counts, filters, bulk approve, keyboard) and the agents added on 2026-12-24
 * (lead_catcher private reply, content_calendar weekly plan, follow_through digest), in demo mode.
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsInboxPage from '@/pages/agents/AgentsInboxPage';
import { agentsService } from '@/services/agents';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => clearQueryCache());

describe('new agents in the inbox', () => {
  it('shows the private reply with the comment, a live preview and the 7-day window', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_lc_private');
    expect(within(card).getByTestId('private-reply-summary')).toBeInTheDocument();
    expect(within(card).getByText('PIN 273001')).toBeInTheDocument();
    expect(within(card).getByText('Medium risk')).toBeInTheDocument();
    const box = within(card).getByLabelText('Reply');
    fireEvent.change(box, { target: { value: 'Namaste! Apply here: https://kiosk.eko.in' } });
    expect(within(within(card).getByTestId('message-preview')).getByText('Namaste! Apply here: https://kiosk.eko.in')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Edit & approve' }));
    await waitFor(async () => {
      const done = (await agentsService.inbox('all')).find((a) => a.id === 'aga_demo_lc_private');
      expect(done?.finalPayload?.message).toBe('Namaste! Apply here: https://kiosk.eko.in');
    });
  });

  it('shows the weekly content plan as a calendar and the follow-through numbers', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const plan = await screen.findByTestId('inbox-card-aga_demo_cc_plan');
    const grid = within(plan).getByTestId('content-plan-summary');
    expect(within(grid).getAllByRole('listitem')).toHaveLength(6);
    expect(within(grid).getByText('How to apply')).toBeInTheDocument();
    const digest = screen.getByTestId('inbox-card-aga_demo_ft_digest');
    expect(within(within(digest).getByTestId('alert-meta')).getByText('Unanswered comments')).toBeInTheDocument();
  });
});

describe('inbox redesign', () => {
  it('counts waiting items and filters by type, risk and search', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    await screen.findByTestId('inbox-card-aga_demo_lc_task');
    const waiting = (await agentsService.inbox('proposed')).length;
    await waitFor(() => expect(within(screen.getByTestId('inbox-kpis')).getByText(String(waiting))).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^Tasks & leads/ }));
    expect(screen.getByTestId('inbox-card-aga_demo_lc_task')).toBeInTheDocument();
    expect(screen.queryByTestId('inbox-card-aga_demo_cc_plan')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /^All types/ }));
    fireEvent.change(screen.getByLabelText('Search the inbox'), { target: { value: 'zzz-no-match' } });
    expect(await screen.findByText('Nothing matches these filters')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
    expect(await screen.findByTestId('inbox-card-aga_demo_cc_plan')).toBeInTheDocument();
  });

  it('approves selected items in bulk', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const a = await screen.findByTestId('inbox-card-aga_demo_cc_plan');
    const b = screen.getByTestId('inbox-card-aga_demo_ft_digest');
    fireEvent.click(within(a).getByRole('checkbox', { name: 'Select this item' }));
    fireEvent.click(within(b).getByRole('checkbox', { name: 'Select this item' }));
    fireEvent.click(within(screen.getByTestId('bulk-bar')).getByRole('button', { name: 'Approve selected (2)' }));
    await waitFor(() => expect(screen.queryByTestId('inbox-card-aga_demo_cc_plan')).not.toBeInTheDocument());
    expect(screen.queryByTestId('inbox-card-aga_demo_ft_digest')).not.toBeInTheDocument();
    const all = await agentsService.inbox('all');
    expect(all.find((x) => x.id === 'aga_demo_cc_plan')?.status).toBe('done');
    expect(all.find((x) => x.id === 'aga_demo_ft_digest')?.status).toBe('done');
  });

  it('rejects the focused item from the keyboard', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_lc_task');
    fireEvent.mouseDown(card);
    fireEvent.keyDown(window, { key: 'r' });
    const reason = await within(card).findByLabelText('Reason for rejecting');
    fireEvent.change(reason, { target: { value: 'Already called' } });
    fireEvent.keyDown(reason, { key: 'Enter' });
    await waitFor(() => expect(screen.queryByTestId('inbox-card-aga_demo_lc_task')).not.toBeInTheDocument());
    const rejected = (await agentsService.inbox('rejected')).find((x) => x.id === 'aga_demo_lc_task');
    expect(rejected?.result).toEqual({ reason: 'Already called' });
  });
});
