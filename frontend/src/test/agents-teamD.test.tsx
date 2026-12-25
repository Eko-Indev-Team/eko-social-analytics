/**
 * Team D (demo mode, sample data): content_scheduler + reporter. Scheduled-post inbox cards (platform, time, caption
 * preview, editable caption), the agent-specific settings panels and the report preview.
 */
import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { parseSlots, ContentSchedulerSettings } from '@/features/agents/settings/ContentSchedulerSettings';
import { ContentCalendarSettings } from '@/features/agents/settings/GrowthAgentsSettings';
import { parseRecipients, ReporterSettings } from '@/features/agents/settings/ReporterSettings';
import { AGENT_SETTINGS_PANELS } from '@/features/agents/settings';
import { formatIst } from '@/features/agents/inbox/ContentActionSummary';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsInboxPage from '@/pages/agents/AgentsInboxPage';
import { agentsService } from '@/services/agents';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

function Harness({ Panel, initial, onChange }: { Panel: typeof ReporterSettings; initial: Record<string, unknown>; onChange: (v: Record<string, unknown>) => void }) {
  const [value, setValue] = useState(initial);
  return (
    <Panel
      value={value}
      readOnly={false}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

beforeEach(() => clearQueryCache());

describe('helpers', () => {
  it('parses slots and recipients', () => {
    expect(parseSlots('Tue 19:00, sat 11:00\nfoo')).toEqual({ slots: ['tue 19:00', 'sat 11:00'], invalid: ['foo'] });
    expect(parseRecipients('A@eko.co.in, b@eko.co.in; a@eko.co.in nope')).toEqual(['a@eko.co.in', 'b@eko.co.in']);
    expect(formatIst('2026-12-04T12:30:00Z')).toMatch(/18:00 IST$/);
    expect(AGENT_SETTINGS_PANELS.content_scheduler).toBe(ContentSchedulerSettings);
    expect(AGENT_SETTINGS_PANELS.reporter).toBe(ReporterSettings);
  });
});

describe('demo agents', () => {
  it('content_scheduler and reporter are built in the sample', async () => {
    const agents = await agentsService.list();
    const byKey = Object.fromEntries(agents.map((a) => [a.key, a]));
    expect(byKey.content_scheduler.implemented && byKey.reporter.implemented).toBe(true);
    expect(byKey.reporter.autonomyLevel).toBe(2);
    expect(byKey.content_scheduler.tools).toContain('schedule_facebook_post');
  });
});

describe('inbox: scheduled posts', () => {
  it('shows platform, time and caption preview, and the caption is editable', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_fb_repost');
    const summary = within(card).getByTestId('scheduled-post-summary');
    expect(within(summary).getByText('Facebook Page')).toBeInTheDocument();
    expect(within(summary).getByText(/IST$/)).toBeInTheDocument();
    expect(within(summary).getByTestId('caption-preview').textContent).toContain('Meet Sunita');
    const caption = within(card).getByLabelText('Caption') as HTMLTextAreaElement;
    expect(caption.tagName).toBe('TEXTAREA');
    fireEvent.change(caption, { target: { value: 'Edited caption for the Page' } });
    fireEvent.click(within(card).getByRole('button', { name: /Edit & approve/ }));
    await waitFor(async () => {
      const done = (await agentsService.inbox('all')).find((a) => a.id === 'aga_demo_fb_repost');
      expect(done?.finalPayload?.caption).toBe('Edited caption for the Page');
    });
  });
});

describe('settings panels', () => {
  it('the content calendar owns posts per week and slots; the scheduler has no slot or template editor', () => {
    const onCalendar = vi.fn();
    renderAt('/', <Harness Panel={ContentCalendarSettings} initial={{}} onChange={onCalendar} />);
    fireEvent.change(screen.getByLabelText('Instagram: posts per week'), { target: { value: '6' } });
    expect(onCalendar.mock.lastCall![0].postsPerWeek).toEqual({ instagram: 6, facebook: 3 });
    cleanup();
    const onChange = vi.fn();
    renderAt('/', <Harness Panel={ContentSchedulerSettings} initial={{}} onChange={onChange} />);
    expect(screen.queryByLabelText('Instagram: posts per week')).toBeNull();
    // Phase 3: captions moved to the Creative studio; the scheduler waits for an approved caption.
    expect(screen.queryByRole('button', { name: /Add template/ })).toBeNull();
    expect(screen.getByText(/Captions are written by the Creative studio/)).toBeInTheDocument();
  });

  it('reporter toggles sections and previews the report without sending', async () => {
    const onChange = vi.fn();
    renderAt('/', <Harness Panel={ReporterSettings} initial={{}} onChange={onChange} />);
    fireEvent.click(screen.getByRole('switch', { name: 'Top posts' }));
    expect(onChange.mock.lastCall![0].sections.topPosts).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: /Preview weekly report/ }));
    const preview = await screen.findByTestId('report-preview');
    expect(within(preview).getByText(/NADIA weekly report/)).toBeInTheDocument();
    expect(within(preview).getByTitle('Report preview').getAttribute('sandbox')).toBe('');
  });
});
