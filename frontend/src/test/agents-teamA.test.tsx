/**
 * Team A agents in demo mode (sample data): lead_followup settings (templates with preview, callers), funnel_roi settings
 * (goal, CSV upload with matched / unmatched summary, funnel summary) and how their actions render in the inbox.
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { FunnelRoiSettings } from '@/features/agents/settings/FunnelRoiSettings';
import { LeadFollowupSettings, previewMessages, LEAD_FOLLOWUP_DEFAULT_TEMPLATES, renderTemplate } from '@/features/agents/settings/LeadFollowupSettings';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsInboxPage from '@/pages/agents/AgentsInboxPage';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

let lastValue: Record<string, unknown> = {};
function Harness({ panel: Panel, initial }: { panel: typeof LeadFollowupSettings; initial: Record<string, unknown> }) {
  const [value, setValue] = useState(initial);
  return (
    <Panel
      value={value}
      readOnly={false}
      onChange={(next) => {
        lastValue = next;
        setValue(next);
      }}
    />
  );
}

beforeEach(() => {
  clearQueryCache();
  lastValue = {};
});

describe('template rendering', () => {
  it('fills placeholders and keeps unknown ones', () => {
    expect(renderTemplate('Hi {name}, {x}', { name: 'Asha' })).toBe('Hi Asha, {x}');
    const p = previewMessages(LEAD_FOLLOWUP_DEFAULT_TEMPLATES, 'en');
    expect(p.ask).toContain('your area PIN code and your highest education');
    expect(p.reminder.startsWith('Reminder: ')).toBe(true);
  });
});

describe('Lead follow-up settings', () => {
  it('picks callers; the message templates are in the knowledge base, not settings', async () => {
    renderAt('/', <Harness panel={LeadFollowupSettings} initial={{ defaultLanguage: 'en', callers: [] }} />);
    const panel = await screen.findByTestId('settings-lead_followup');
    // Phase 2: the templates moved to the agent's own knowledge base (KnowledgeSection), so no editor here.
    expect(within(panel).queryByLabelText('ESAF pitch (en)')).toBeNull();
    expect(within(panel).getByText(/Knowledge base below/)).toBeInTheDocument();
    const callers = await within(panel).findByRole('group', { name: 'Callers' });
    const boxes = await within(callers).findAllByRole('checkbox');
    fireEvent.click(boxes[0]);
    await waitFor(() => expect((lastValue.callers as string[]).length).toBe(1));
  });
});

describe('Funnel ROI settings', () => {
  it('shows the sample funnel summary and uploads a CSV with a matched / not matched summary', async () => {
    renderAt('/', <Harness panel={FunnelRoiSettings} initial={{}} />);
    const summary = await screen.findByTestId('fr-summary');
    expect(await within(summary).findByText('By campaign')).toBeInTheDocument();
    expect(within(summary).getByText(/not configured/)).toBeInTheDocument();
    // Phase 3: the goal belongs to Goal Keeper; Funnel ROI keeps the off-track margin.
    expect(screen.queryByLabelText('Goal (₹)')).toBeNull();
    expect(screen.getByText('The goal now belongs to Goal Keeper')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Alert when behind pace by (points)'), { target: { value: '15' } });
    expect(lastValue.offTrackMarginPct).toBe(15);
    const csv = 'phone,application_date\n9876543210,2026-11-20\n9123456789,2026-11-21\nbad,2026-11-22\n';
    const file = new File([csv], 'outcomes.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Outcome CSV file'), { target: { files: [file] } });
    const result = await screen.findByTestId('fr-upload-result');
    expect(within(result).getByText('2 rows')).toBeInTheDocument();
    expect(within(result).getByText('1 rejected')).toBeInTheDocument();
  });
});

describe('Inbox cards for lead actions', () => {
  it('shows the message, the channel and a link to the lead', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_lf_call');
    expect(within(card).getByText('Call task')).toBeInTheDocument();
    expect(within(card).getByRole('link', { name: /Open lead/ })).toHaveAttribute('href', '/leads?lead=ad:demo_meta_lead_1042');
    expect((within(card).getByLabelText('Message') as HTMLTextAreaElement).value).toContain('पिन कोड');
    const dm = screen.getByTestId('inbox-card-aga_demo_lf_dm');
    expect(within(dm).getByText('Instagram DM')).toBeInTheDocument();
    expect(within(dm).getByText('Medium risk')).toBeInTheDocument();
    const assign = screen.getByTestId('inbox-card-aga_demo_lf_assign');
    expect(within(assign).getByText('Caller: Ananya Rao')).toBeInTheDocument();
  });
});
