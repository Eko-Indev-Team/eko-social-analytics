/**
 * Unit 9 (P1-18, P1-17, X-3): the ad-lead follow-up panel saves for real (PATCH with only the changed fields and the
 * version), never shows success before the server answers, explains a 409, is read-only without `write`; the origin
 * filter is the server's; "No ESAF pitch" only for a known below-12th lead; ad leads are never estimated from spend.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { Permission } from '@/types/auth';

const perms = new Set<Permission>(['read', 'write', 'ads:leads']);
vi.mock('@/app/AuthContext', () => ({ useAuth: () => ({ can: (p: Permission) => perms.has(p) }) }));

import { PlatformKpis } from '@/features/dashboard/PlatformKpis';
import { AdLeadWorkflow, workflowPatch } from '@/features/leads/AdLeadWorkflow';
import { UnifiedEsafPitch } from '@/features/leads/UnifiedLeadsTable';
import { clearQueryCache } from '@/hooks/useQuery';
import { ApiError } from '@/lib/api/client';
import { adsService, demoAdLeadStore } from '@/services/ads';
import { demoDashboardSummary } from '@/services/dashboard';
import { demoUnifiedLeads } from '@/services/unifiedLeads';
import { workspaceService } from '@/services/workspace';
import type { AdLead } from '@/types/ads';
import type { TeamMember } from '@/types/domain';
import type { UnifiedLead } from '@/types/unifiedLeads';

const TEAM: TeamMember[] = [
  { id: 'm-editor', name: 'Ananya Editor', email: 'a@example.test', role: 'Caller', access: 'Editor', status: 'active', lastActive: 'now' },
  { id: 'm-viewer', name: 'Vik Viewer', email: 'v@example.test', role: 'Analyst', access: 'Viewer', status: 'active', lastActive: 'now' },
  { id: 'm-gone', name: 'Sus Pended', email: 's@example.test', role: 'Caller', access: 'Editor', status: 'suspended', lastActive: 'now' },
];

function adLead(over: Partial<AdLead> = {}): AdLead {
  return {
    ...structuredClone(demoAdLeadStore()[0]),
    id: '9101',
    status: 'new',
    notes: null,
    assigneeMemberId: null,
    assigneeName: null,
    assigneeActive: null,
    workflowVersion: 3,
    statusChangedAt: null,
    metaCampaignId: null,
    metaAdsetId: null,
    campaignAttribution: null,
    ...over,
  };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  clearQueryCache();
  perms.clear();
  (['read', 'write', 'ads:leads'] as Permission[]).forEach((p) => perms.add(p));
  vi.spyOn(workspaceService, 'team').mockResolvedValue(TEAM);
});
afterEach(() => vi.restoreAllMocks());

describe('workflowPatch', () => {
  it('sends only what changed, with the version; blank notes and no assignee clear', () => {
    const lead = adLead({ notes: 'old', assigneeMemberId: 'm-editor' });
    expect(workflowPatch(lead, { status: 'new', assigneeMemberId: 'm-editor', notes: 'old' })).toBeNull();
    expect(workflowPatch(lead, { status: 'contacted', assigneeMemberId: 'm-editor', notes: '  old  ' })).toEqual({ status: 'contacted', expectedVersion: 3 });
    expect(workflowPatch(lead, { status: 'new', assigneeMemberId: '', notes: '   ' })).toEqual({ assigneeMemberId: null, notes: null, expectedVersion: 3 });
  });
});

describe('ad lead follow-up panel', () => {
  it('saves status, assignee and notes through the API and shows success only after it answers', async () => {
    const pending = deferred<AdLead>();
    const update = vi.spyOn(adsService, 'updateLead').mockReturnValue(pending.promise);
    render(<AdLeadWorkflow lead={adLead()} />);
    const assignee = screen.getByRole('combobox', { name: 'Assigned to' });
    await waitFor(() => expect(assignee).toBeEnabled());
    // Only active non-Viewer members are offered.
    expect(within(assignee).getAllByRole('option').map((o) => o.textContent)).toEqual(['Not assigned', 'Ananya Editor']);
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'contacted' } });
    fireEvent.change(assignee, { target: { value: 'm-editor' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Notes' }), { target: { value: '  Call after 6pm ' } });
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save follow-up' }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(1));
    expect(update).toHaveBeenCalledWith('9101', { status: 'contacted', assigneeMemberId: 'm-editor', notes: 'Call after 6pm', expectedVersion: 3 });
    // While the server has not answered: saving state, controls locked, nothing claims success.
    expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled();
    expect(screen.getByRole('combobox', { name: 'Status' })).toBeDisabled();
    await act(async () => pending.resolve(adLead({ status: 'contacted', workflowVersion: 4 })));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Saving…' })).not.toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('explains a stale save (409) and keeps the typed values instead of pretending it saved', async () => {
    vi.spyOn(adsService, 'updateLead').mockRejectedValue(new ApiError('This lead was changed by someone else.', 409, 'conflict'));
    render(<AdLeadWorkflow lead={adLead()} />);
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'lost' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save follow-up' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Someone else changed this lead while you were editing.');
    expect(within(alert).getByRole('button', { name: 'Load the latest version' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Status' })).toHaveValue('lost');
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
  });

  it('keeps typed changes when newer data arrives, and saves them against the version they started from', async () => {
    const update = vi.spyOn(adsService, 'updateLead').mockRejectedValue(new ApiError('stale', 409, 'conflict'));
    const { rerender } = render(<AdLeadWorkflow lead={adLead()} />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Notes' }), { target: { value: 'Typed, not saved' } });
    rerender(<AdLeadWorkflow lead={adLead({ status: 'qualified', workflowVersion: 4 })} />); // someone else saved
    expect(screen.getByRole('textbox', { name: 'Notes' })).toHaveValue('Typed, not saved');
    fireEvent.click(screen.getByRole('button', { name: 'Save follow-up' }));
    await waitFor(() => expect(update).toHaveBeenCalledWith('9101', { notes: 'Typed, not saved', expectedVersion: 3 }));
    const alert = await screen.findByRole('alert');
    fireEvent.click(within(alert).getByRole('button', { name: 'Load the latest version' }));
    rerender(<AdLeadWorkflow lead={adLead({ status: 'qualified', workflowVersion: 5 })} />); // the reload arrives
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Status' })).toHaveValue('qualified'));
    expect(screen.getByRole('textbox', { name: 'Notes' })).toHaveValue('');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows newer data at once when nothing is being edited', () => {
    const { rerender } = render(<AdLeadWorkflow lead={adLead()} />);
    rerender(<AdLeadWorkflow lead={adLead({ status: 'converted', notes: 'Joined', workflowVersion: 4 })} />);
    expect(screen.getByRole('combobox', { name: 'Status' })).toHaveValue('converted');
    expect(screen.getByRole('textbox', { name: 'Notes' })).toHaveValue('Joined');
    expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument();
  });

  it('shows a validation error from the server (e.g. an assignee who is no longer allowed)', async () => {
    vi.spyOn(adsService, 'updateLead').mockRejectedValue(new ApiError('That person is not an active member of this workspace.', 422, 'unprocessable'));
    render(<AdLeadWorkflow lead={adLead()} />);
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'qualified' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save follow-up' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('not an active member');
  });

  it('keeps a suspended assignee visible and flagged', async () => {
    render(<AdLeadWorkflow lead={adLead({ assigneeMemberId: 'm-gone', assigneeName: 'Sus Pended', assigneeActive: false })} />);
    const assignee = screen.getByRole('combobox', { name: 'Assigned to' });
    await waitFor(() => expect(assignee).toBeEnabled());
    expect(assignee).toHaveValue('m-gone');
    expect(screen.getByText('This person is no longer active. Assign the lead to someone else.')).toBeInTheDocument();
  });

  it('is read-only without write permission and never shows hidden notes', () => {
    perms.delete('write');
    perms.delete('ads:leads');
    const update = vi.spyOn(adsService, 'updateLead');
    render(<AdLeadWorkflow lead={adLead({ status: 'contacted', assigneeName: 'Ananya Editor' })} />);
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save follow-up' })).not.toBeInTheDocument();
    expect(screen.getByText('Contacted')).toBeInTheDocument();
    expect(screen.getByText('Assigned to Ananya Editor')).toBeInTheDocument();
    expect(screen.getByText('Notes are visible to editors and admins only.')).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });
});

describe('demo mode follows the API rules', () => {
  it('refuses a stale version and a Viewer assignee, and bumps the version once per real change', async () => {
    const lead = demoAdLeadStore()[1];
    const v = lead.workflowVersion;
    await expect(adsService.updateLead(lead.id, { status: 'lost', expectedVersion: v + 5 })).rejects.toMatchObject({ status: 409 });
    const viewer = (await import('@/data/workspace')).teamMembers.find((m) => m.access === 'Viewer');
    if (viewer) await expect(adsService.updateLead(lead.id, { assigneeMemberId: viewer.id })).rejects.toMatchObject({ status: 422 });
    const saved = await adsService.updateLead(lead.id, { status: 'converted', notes: '  ok ', expectedVersion: v });
    expect(saved).toMatchObject({ status: 'converted', notes: 'ok', workflowVersion: v + 1 });
    const same = await adsService.updateLead(lead.id, { status: 'converted' });
    expect(same.workflowVersion).toBe(v + 1);
    const esaf = await adsService.updateLead(lead.id, { esafResponse: lead.esafResponse === 'yes' ? 'no' : 'yes' });
    expect(esaf.workflowVersion).toBe(v + 1); // an ESAF answer alone does not change the follow-up version
  });
});

describe('origin and ESAF', () => {
  it('demo origin filter counts the whole store, like the server', () => {
    const all = demoUnifiedLeads({ pageSize: 1000 }).items;
    for (const origin of ['ad_form', 'comment', 'dm', 'website', 'other'] as const) {
      const page = demoUnifiedLeads({ origin, pageSize: 2 });
      expect(page.total).toBe(all.filter((l) => l.origin === origin).length);
      expect(page.items.every((l) => l.origin === origin)).toBe(true);
    }
    expect(all.filter((l) => l.kind === 'ad').every((l) => l.assignable && typeof l.status === 'string')).toBe(true);
  });

  const unified = (over: Partial<UnifiedLead>): UnifiedLead => ({
    id: 'ad:1', kind: 'ad', platform: 'facebook', name: 'X', phoneMasked: null, location: null, pincode: null, sourceLabel: 'Facebook lead form',
    campaignId: null, campaignName: null, adName: null, createdAt: null, status: 'new', qualificationStatus: 'not_qualified', esafResponse: null,
    educationOk: null, ...over,
  });

  it('says "No ESAF pitch" only when the education is known to be below 12th', () => {
    const { unmount } = render(<UnifiedEsafPitch lead={unified({ educationOk: false })} />);
    expect(screen.getByText('No ESAF pitch (below 12th)')).toBeInTheDocument();
    unmount();
    render(<UnifiedEsafPitch lead={unified({ educationOk: null })} />);
    expect(screen.queryByText('No ESAF pitch (below 12th)')).not.toBeInTheDocument();
    expect(screen.getByText('—')).toBeInTheDocument();
  });
});

describe('ad leads KPI', () => {
  it('shows the server count and never estimates it from spend ÷ cost per lead', () => {
    const summary = demoDashboardSummary('all');
    const k = { ...summary.kpis, adSpendInr: 10000, costPerLeadInr: 100, adLeads: null };
    const card = () => screen.getAllByText('Ad leads').map((el) => el.closest('.kpi-card')!)[0];
    const { unmount } = render(<PlatformKpis summary={{ ...summary, kpis: k }} platform="all" />, { wrapper: MemoryRouter });
    expect(card()).toHaveTextContent('—');
    expect(card()).not.toHaveTextContent('100'); // 10000 / 100 would have been "100"
    unmount();
    render(<PlatformKpis summary={{ ...summary, kpis: { ...k, adLeads: 37 } }} platform="all" />, { wrapper: MemoryRouter });
    expect(card()).toHaveTextContent('37');
  });
});
