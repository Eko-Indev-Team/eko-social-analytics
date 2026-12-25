/**
 * Phase 2 (demo mode, sample data): every agent's own knowledge base. The Knowledge base section of the agent panel
 * (grouped entries, version / source badges, history, edit with confirm, retire, restore, pending proposals), the
 * "Knowledge used" trace on runs and actions, and the before/after card of a propose_kb_change proposal.
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { KnowledgeChange, KnowledgeSection } from '@/features/agents/KnowledgeSection';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsRunsPage from '@/pages/agents/AgentsRunsPage';
import { agentsService } from '@/services/agents';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => clearQueryCache());

describe('knowledge base service (demo)', () => {
  it('every agent has its own entries, and only its own', async () => {
    for (const agent of await agentsService.list()) {
      const kb = await agentsService.knowledge(agent.key);
      expect(kb.entries.length).toBeGreaterThan(0);
      expect(kb.entries.every((e) => e.agentKey === agent.key && e.status === 'active')).toBe(true);
      expect(new Set(kb.entries.map((e) => e.key)).size).toBe(kb.entries.length); // one active version per key
    }
  });

  it("refuses another agent's entry", async () => {
    const other = (await agentsService.knowledge('ads_watchdog')).entries[0];
    await expect(agentsService.retireKnowledge('reporter', other.id)).rejects.toThrow();
  });
});

describe('Knowledge base section', () => {
  it('groups entries by kind with version, source and approval, and shows the history', async () => {
    renderAt('/', <KnowledgeSection agentKey="engagement_responder" canManage />);
    const section = await screen.findByTestId('knowledge-section');
    const entry = await within(section).findByTestId('kb-entry-template.application');
    expect(within(section).getByTestId('kb-group-template')).toBeInTheDocument();
    expect(within(entry).getByText('v2')).toBeInTheDocument();
    expect(within(entry).getByText('Edited by a person')).toBeInTheDocument();
    expect(within(entry).getByText(/Approved by Mansi Kanchan/)).toBeInTheDocument();
    fireEvent.click(within(entry).getByRole('button', { name: /1 earlier version/ }));
    expect(within(entry).getByTestId('kb-version-template.application-v1')).toBeInTheDocument();
  });

  it('edits an entry only after a confirm, as a new version', async () => {
    renderAt('/', <KnowledgeSection agentKey="lead_catcher" canManage />);
    const entry = await screen.findByTestId('kb-entry-template.private_reply');
    fireEvent.click(within(entry).getByRole('button', { name: 'Edit template.private_reply' }));
    const editor = within(entry).getByTestId('kb-editor-template.private_reply');
    const field = within(editor).getAllByRole('textbox')[0];
    fireEvent.change(field, { target: { value: 'Namaste {name}! Apply here: {link}' } });
    fireEvent.click(within(editor).getByRole('button', { name: /Save new version/ }));
    expect(within(editor).getByRole('alertdialog')).toHaveTextContent('Save as version 2?');
    fireEvent.click(within(editor).getByRole('button', { name: 'Confirm' }));
    await waitFor(async () => {
      const current = (await agentsService.knowledge('lead_catcher')).entries.find((e) => e.key === 'template.private_reply');
      expect(current?.version).toBe(2);
      expect(current?.source).toBe('manual');
    });
    expect(await within(await screen.findByTestId('kb-entry-template.private_reply')).findByText('v2')).toBeInTheDocument();
  });

  it('retires an entry and restores it from the history', async () => {
    renderAt('/', <KnowledgeSection agentKey="funnel_roi" canManage />);
    const entry = await screen.findByTestId('kb-entry-rule.column_aliases');
    fireEvent.click(within(entry).getByRole('button', { name: 'Retire rule.column_aliases' }));
    fireEvent.click(within(within(entry).getByRole('alertdialog')).getByRole('button', { name: 'Retire' }));
    const retired = await screen.findByTestId('kb-retired-rule.column_aliases');
    fireEvent.click(within(retired).getByRole('button', { name: 'Restore rule.column_aliases v1' }));
    expect(await screen.findByTestId('kb-entry-rule.column_aliases')).toBeInTheDocument();
  });

  it('people who cannot manage settings only read', async () => {
    renderAt('/', <KnowledgeSection agentKey="reporter" canManage={false} />);
    const entry = await screen.findByTestId('kb-entry-template.subject');
    expect(within(entry).queryByRole('button', { name: /Edit/ })).toBeNull();
    expect(screen.getByText('Only Admins and the Owner can edit the knowledge base.')).toBeInTheDocument();
  });

  it("shows the agent's pending proposal with before and after", async () => {
    renderAt('/', <KnowledgeSection agentKey="ads_watchdog" canManage />);
    const pending = await screen.findByTestId('kb-pending');
    const change = within(pending).getByTestId('kb-change');
    expect(within(change).getByText('playbook.fatigue')).toBeInTheDocument();
    expect(within(change).getByText('Before')).toBeInTheDocument();
    expect(within(change).getByText(/new opening hook/)).toBeInTheDocument();
  });

  it('a retire proposal says the built-in default applies', () => {
    renderAt('/', <KnowledgeChange payload={{ op: 'retire', key: 'template.x', before: { text: 'Old' }, after: null, baseVersion: 3 }} />);
    expect(screen.getByText('Retired: the built-in default applies')).toBeInTheDocument();
    expect(screen.getByText('v3 → v4')).toBeInTheDocument();
  });
});

describe('Knowledge used', () => {
  it('the run trace lists the knowledge versions the run read', async () => {
    renderAt('/agents/runs', <AgentsRunsPage />);
    const run = await screen.findByTestId('run-agr_demo_01');
    fireEvent.click(within(run).getByRole('button', { name: 'Thinking trace' }));
    const used = await within(run).findByTestId('knowledge-used');
    expect(within(used).getByText('fix_link.instagram v1')).toBeInTheDocument();
  });

  it("the run's actions carry the same trace as evidence", async () => {
    const actions = (await agentsService.inbox('all')).filter((a) => a.runId === 'agr_demo_01');
    expect(actions.length).toBeGreaterThan(0);
    for (const a of actions) expect(a.evidence.some((e) => e.label === 'Knowledge used' && e.kb?.length)).toBe(true);
  });
});
