/**
 * Phase 3 (2026-12-25), demo mode: the four new agents (Goal Keeper, Link Keeper, Ad Launcher, DM Responder) start
 * off, have their own settings panels, show "waiting for Meta permission", and their inbox cards (DM reply, paused launch).
 */
import { configure, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { AgentCard } from '@/features/agents/AgentCard';
import { AGENT_SETTINGS_PANELS } from '@/features/agents/settings';
import { phase3DemoAgents } from '@/data/agentsPhase3';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsInboxPage from '@/pages/agents/AgentsInboxPage';
import { agentsService } from '@/services/agents';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

beforeEach(() => clearQueryCache());

const NEW = ['goal_keeper', 'link_keeper', 'ad_launcher', 'dm_responder'];

describe('phase 3 agents', () => {
  it('are listed switched off at level 1, each with its own settings panel', async () => {
    const agents = await agentsService.list();
    for (const key of NEW) {
      const a = agents.find((x) => x.key === key);
      expect(a?.enabled).toBe(false);
      expect(a?.autonomyLevel).toBe(1);
      expect(AGENT_SETTINGS_PANELS[key]).toBeDefined();
    }
    const Panel = AGENT_SETTINGS_PANELS.dm_responder;
    renderAt('/', <Panel value={{}} onChange={() => undefined} readOnly={false} />);
    const panel = await screen.findByTestId('settings-panel-dm_responder');
    expect(within(panel).getByText(/instagram_manage_messages/)).toBeInTheDocument();
    expect(within(panel).getByText(/Every reply waits for a person/)).toBeInTheDocument();
  });

  it('an agent waiting for a Meta permission says which one on its card', async () => {
    const dm = { ...phase3DemoAgents.find((a) => a.key === 'dm_responder')!, enabled: true, status: 'active' as const, waitingFor: ['pages_messaging'] };
    renderAt('/', <AgentCard agent={dm} canManage={false} onAutonomy={() => undefined} onRunNow={() => undefined} onPause={() => undefined} onKill={() => undefined} onSettings={() => undefined} />);
    const badge = await screen.findByTestId('agent-waiting-dm_responder');
    expect(within(badge).getByText('pages_messaging')).toBeInTheDocument();
  });

  it('shows the DM being answered and a paused launch in the inbox', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const dm = await screen.findByTestId('inbox-card-aga_demo_dm_reply');
    expect(within(within(dm).getByTestId('dm-incoming')).getByText(/apply kaise karein/)).toBeInTheDocument();
    expect(within(dm).getByText('Hinglish')).toBeInTheDocument();
    const launch = screen.getByTestId('inbox-card-aga_demo_launch');
    expect(within(launch).getByText('Created paused')).toBeInTheDocument();
    expect(within(launch).getByRole('link', { name: /Open the draft/ })).toHaveAttribute('href', '/campaigns/new?draft=ads_demo_1');
  });
});
