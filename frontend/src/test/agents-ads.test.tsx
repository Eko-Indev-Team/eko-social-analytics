/**
 * Team C ads agents UI: settings panels (watchdog thresholds, planner limits, creative template library with guardrail
 * checks) and the inbox summaries (budget before → after, pause with ad name and CPL, draft link, variant preview).
 */
import { configure, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { adsDemoActions } from '@/data/agentsAds';
import { ACTION_SUMMARIES } from '@/features/agents/inbox';
import { AGENT_SETTINGS_PANELS } from '@/features/agents/settings';
import { DEFAULT_CREATIVE_TEMPLATES, templateProblems } from '@/features/agents/settings/creativeTemplates';
import { clearQueryCache } from '@/hooks/useQuery';

configure({ asyncUtilTimeout: 8000 });
beforeEach(() => clearQueryCache());

function renderEl(element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path: '/', element }]), { initialEntries: ['/'] });
  return render(<RouterProvider router={router} />);
}

let latest: Record<string, unknown> = {};
function PanelHost({ agentKey, initial = {} }: { agentKey: string; initial?: Record<string, unknown> }) {
  const Panel = AGENT_SETTINGS_PANELS[agentKey];
  const [value, setValue] = useState<Record<string, unknown>>(initial);
  return (
    <Panel
      value={value}
      readOnly={false}
      onChange={(next) => {
        latest = next;
        setValue(next);
      }}
    />
  );
}

describe('ads agents settings panels', () => {
  it('watchdog shows defaults and saves only what changed', async () => {
    renderEl(<PanelHost agentKey="ads_watchdog" />);
    const field = await screen.findByLabelText('Pause when CPL is above (% of median)');
    expect(field).toHaveValue(150);
    fireEvent.change(field, { target: { value: '200' } });
    expect(latest).toEqual({ cplThresholdPct: 200 });
  });

  it('planner edits the goal and the districts to exclude', async () => {
    renderEl(<PanelHost agentKey="campaign_planner" />);
    fireEvent.change(await screen.findByLabelText('Lead goal per week'), { target: { value: '120' } });
    fireEvent.change(screen.getByLabelText('Districts to exclude'), { target: { value: 'Kheri, Thane' } });
    expect(latest).toEqual({ weeklyLeadGoal: 120, excludeDistricts: ['Kheri', 'Thane'] });
  });

  it('creative template library is grouped by angle and flags guardrail breaks', async () => {
    renderEl(<PanelHost agentKey="creative_studio" />);
    const tpl = await screen.findByTestId('template-earn-hi');
    expect(within(tpl).getByText('Guardrails OK')).toBeInTheDocument();
    fireEvent.change(within(tpl).getByLabelText('Primary text'), { target: { value: 'Check Eligibility today' } });
    expect(within(screen.getByTestId('template-earn-hi')).getByText('Breaks the guardrails')).toBeInTheDocument();
    const saved = latest.templates as { id: string; primaryText: string }[];
    expect(saved.find((t) => t.id === 'earn-hi')?.primaryText).toBe('Check Eligibility today');
    expect(saved).toHaveLength(DEFAULT_CREATIVE_TEMPLATES.length);
  });

  it('default templates pass the client-side guardrails', () => {
    for (const t of DEFAULT_CREATIVE_TEMPLATES) expect(templateProblems(t)).toEqual([]);
    expect(templateProblems({ ...DEFAULT_CREATIVE_TEMPLATES[0], ctaText: 'Apply now' }).length).toBe(1);
  });
});

describe('ads inbox summaries', () => {
  const find = (id: string) => adsDemoActions.find((a) => a.id === id)!;
  const show = (id: string) => {
    const action = find(id);
    const Summary = ACTION_SUMMARIES[action.kind];
    return renderEl(<Summary action={action} payload={action.payload} />);
  };

  it('budget change shows before → after', async () => {
    show('aga_demo_budget');
    const box = await screen.findByTestId('summary-change_budget-aga_demo_budget');
    expect(within(box).getByText('₹1,500')).toBeInTheDocument();
    expect(within(box).getByText('₹1,800')).toBeInTheDocument();
    expect(within(box).getByText(/\+\s*20/)).toBeInTheDocument();
  });

  it('pause shows the ad name and its CPL', async () => {
    show('aga_demo_pause');
    const box = await screen.findByTestId('summary-pause_ad-aga_demo_pause');
    expect(within(box).getByText('SBI CSP – Deoria – Women (sample)')).toBeInTheDocument();
    expect(within(box).getByText(/₹612\.5/)).toBeInTheDocument();
  });

  it('an external ad (made in Ads Manager) is labelled and its undo never resumes it (Wave 0 B2)', async () => {
    const action = find('aga_demo_pause');
    const Summary = ACTION_SUMMARIES[action.kind];
    renderEl(<Summary action={action} payload={{ ...action.payload, external: true }} />);
    const box = await screen.findByTestId('summary-pause_ad-aga_demo_pause');
    expect(within(box).getByText('External campaign created in Ads Manager')).toBeInTheDocument();
    expect(within(box).getByText('NADIA does not resume external ads: resume it in Ads Manager if needed.')).toBeInTheDocument();
  });

  it('a NADIA ad carries no external label', async () => {
    show('aga_demo_pause');
    const box = await screen.findByTestId('summary-pause_ad-aga_demo_pause');
    expect(within(box).queryByText('External campaign created in Ads Manager')).not.toBeInTheDocument();
  });

  it('a done draft links to the draft', async () => {
    show('aga_demo_plan_done');
    const link = await screen.findByRole('link', { name: /Open the draft/ });
    expect(link).toHaveAttribute('href', '/campaigns/new?draft=ads_demo');
  });

  it('variant shows the copy and the approved CTA', async () => {
    show('aga_demo_variant');
    const box = await screen.findByTestId('summary-add_draft_variant-aga_demo_variant');
    expect(within(box).getByText('अभी आवेदन करें')).toBeInTheDocument();
  });
});
