/**
 * Settings → Privacy in api mode (P0-5, P0-6): retention switched off by default, unconfigured classes kept, Owner-only
 * changes, the preview as a dry run (no purge button while purges are off), legal holds with release switched off,
 * deletion requests as counts for this workspace only, and request bodies that match the server's strict schemas.
 */
const get = vi.fn();
const put = vi.fn();
const post = vi.fn();
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));
vi.mock('@/lib/api/client', () => ({ apiClient: { get: (...a: unknown[]) => get(...a), put: (...a: unknown[]) => put(...a), post: (...a: unknown[]) => post(...a) } }));

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { PrivacyTab } from '@/features/settings/PrivacyTab';
import { I18nProvider } from '@/i18n/I18nContext';

const cls = (name: string, kind: string, extra: object = {}) => ({
  name, kind, label: name, tables: [], actions: kind === 'configurable' ? ['retain', 'delete'] : [], purgeable: name !== 'platform_content',
  note: '', floorDays: null, activeHolds: 0, policy: null, effectiveAction: kind === 'mandatory' ? 'delete_on_request' : 'retain', ...extra,
});
const overview = (over: object = {}) => ({
  purgeEnabled: false, holdReleaseEnabled: false, maxRowsPerRun: 1000, demoWorkspace: false, canManage: true,
  classes: [cls('provider_credentials', 'mandatory'), cls('platform_content', 'configurable'), cls('audience_content', 'configurable'),
    cls('lead_pii', 'configurable', { actions: ['retain', 'delete', 'anonymise'] }), cls('advertising_journal', 'protected')],
  holds: [], deletionRequests: [], ...over,
});
const plan = (data_class: string, status: string, eligible = 0) => ({
  data_class, label: data_class, action: 'delete', retain_days: 30, status, cutoff: '2026-11-16T00:00:00+00:00', eligible, held: 0,
  active_holds: 0, cap: 1000, over_cap: false, digest: 'a'.repeat(64), policy_version: 1, tables: [],
});
const show = () => render(<I18nProvider><PrivacyTab /></I18nProvider>);

beforeEach(() => { get.mockReset(); put.mockReset(); post.mockReset(); });

describe('Privacy settings', () => {
  it('shows purges switched off and every configurable class kept until a policy is approved', async () => {
    get.mockResolvedValue(overview());
    show();
    expect(await screen.findByText(/Retention purges are switched off/)).toBeInTheDocument();
    expect(screen.getAllByText('Not configured (kept)')).toHaveLength(3);
    expect(screen.getByText('Meta access tokens')).toBeInTheDocument();
    expect(screen.getByText('Advertising operations and drafts')).toBeInTheDocument();
    expect(screen.getByText('No deletion requests have reached this workspace.')).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith('/privacy');
  });

  it('hides every change control from an Admin who cannot manage', async () => {
    get.mockResolvedValue(overview({ canManage: false }));
    show();
    await screen.findByText('Retention policies');
    expect(screen.queryByRole('button', { name: 'Change' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Place hold' })).not.toBeInTheDocument();
  });

  it('runs the preview as a dry run and offers no purge while purges are off', async () => {
    get.mockImplementation((path: string) => Promise.resolve(path === '/privacy' ? overview()
      : { generatedAt: 'now', purgeEnabled: false, protected: { unresolved_advertising_operations: 2, open_or_unknown_revocations: 1 },
        classes: [plan('lead_pii', 'ready', 4), plan('audience_content', 'retain')] }));
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    const results = await screen.findByLabelText('Preview results');
    expect(within(results).getByText(/Ready/)).toBeInTheDocument();
    expect(within(results).getByText(/Would remove: 4/)).toBeInTheDocument();
    expect(within(results).getByText(/unresolved ad changes 2/)).toBeInTheDocument();
    expect(within(results).queryByRole('button', { name: 'Run this purge' })).not.toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it('needs the typed class name before a purge, and sends the previewed digest and cutoff', async () => {
    get.mockImplementation((path: string) => Promise.resolve(path === '/privacy' ? overview({ purgeEnabled: true })
      : { generatedAt: 'now', purgeEnabled: true, protected: {}, classes: [plan('lead_pii', 'ready', 4)] }));
    post.mockResolvedValue({ status: 'purged', counts: { ads_leads: 4 } });
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Run this purge' }));
    const confirm = screen.getByRole('button', { name: 'Delete permanently' });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Type lead_pii to confirm'), { target: { value: 'lead_pii' } });
    fireEvent.click(confirm);
    await waitFor(() => expect(post).toHaveBeenCalledWith('/privacy/retention/run',
      { dataClass: 'lead_pii', digest: 'a'.repeat(64), cutoff: '2026-11-16T00:00:00+00:00', confirm: 'lead_pii' }));
  });

  it('sends a strict integer period, the approval reference and the expected version', async () => {
    get.mockResolvedValue(overview());
    put.mockResolvedValue({});
    show();
    const row = (await screen.findAllByRole('row')).find((r) => r.getAttribute('data-class') === 'lead_pii')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Change' }));
    fireEvent.change(screen.getByLabelText('Policy'), { target: { value: 'anonymise' } });
    fireEvent.change(screen.getByLabelText(/Remove after/), { target: { value: '1.5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save policy' }));
    expect(await screen.findByText('Enter a whole number of days, at least 1.')).toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/Remove after/), { target: { value: '90' } });
    fireEvent.change(screen.getByLabelText(/Approval reference/), { target: { value: 'EKO-PRIV-1' } });
    fireEvent.change(screen.getByLabelText(/to confirm a stricter policy/), { target: { value: 'lead_pii' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save policy' }));
    await waitFor(() => expect(put).toHaveBeenCalledWith('/privacy/policies/lead_pii',
      { action: 'anonymise', retainDays: 90, approvalReference: 'EKO-PRIV-1', confirm: 'lead_pii', expectedVersion: null }));
  });

  it('lists holds, says release is switched off and places a new hold', async () => {
    get.mockResolvedValue(overview({ holds: [{ id: 'h1', dataClass: 'lead_pii', reason: 'litigation', note: null, placedBy: 'Mansi',
      placedAt: '2026-12-15T10:00:00+00:00', releasedAt: null }] }));
    post.mockResolvedValue({});
    show();
    const list = await screen.findByRole('list', { name: 'Legal holds' });
    expect(within(list).getByText(/Lead and signup contact details · Litigation · Mansi · 2026-12-15 · Active/)).toBeInTheDocument();
    expect(screen.getByText(/Releasing holds is switched off/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Release/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Hold reason'), { target: { value: 'regulatory' } });
    fireEvent.click(screen.getByRole('button', { name: 'Place hold' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/privacy/holds', { dataClass: null, reason: 'regulatory', note: null }));
  });

  it('shows deletion requests as this workspace’s counts and keeps pending and partial apart', async () => {
    get.mockResolvedValue(overview({ deletionRequests: [
      { provider: 'facebook', state: 'partially_retained', requestedAt: '2026-12-10T00:00:00+00:00', completedAt: '2026-12-10T00:00:01+00:00',
        classes: [{ dataClass: 'audience_content', label: 'x', deleted: 0, anonymised: 0, retained: 3, reasons: ['legal_hold'] },
          { dataClass: 'provider_credentials', label: 'x', deleted: 1, anonymised: 0, retained: 0, reasons: [] }] },
      { provider: 'instagram', state: 'pending', requestedAt: '2026-12-11T00:00:00+00:00', completedAt: null, classes: [] },
    ] }));
    show();
    expect(await screen.findByText(/facebook · Partly kept/)).toBeInTheDocument();
    expect(screen.getByText(/Comments and commenter names: deleted 0, kept 3 \(legal hold\)/)).toBeInTheDocument();
    expect(screen.getByText(/instagram · Pending: no matching connection/)).toBeInTheDocument();
    expect(screen.queryByText(/Completed/)).not.toBeInTheDocument();
  });

  it('reports a load failure instead of showing empty privacy data', async () => {
    get.mockRejectedValue(new Error('Forbidden'));
    show();
    expect(await screen.findByRole('alert')).toHaveTextContent('Privacy settings could not be loaded.');
    expect(screen.queryByText('Retention policies')).not.toBeInTheDocument();
  });
});
