/**
 * P2-1 (api mode): Settings show only what takes effect. The sync switch and interval and the AI switch and its three
 * working categories stay editable (the server applies them; backend tests/test_workspace_prefs.py proves the effect).
 * Settings nothing applies yet are disabled with the reason; the alert rules say they are not applied and link to the
 * notification preferences that are; Send a test and Slack are disabled with the reason.
 */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0 },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { ToastProvider } from '@/components/ui/Toast';
import { defaultWorkspaceSettings } from '@/data/settings';
import { AiTab } from '@/features/settings/AiTab';
import { DataSyncTab } from '@/features/settings/DataSyncTab';
import { NotificationsTab } from '@/features/settings/NotificationsTab';
import { I18nProvider } from '@/i18n/I18nContext';

const props = { s: structuredClone(defaultWorkspaceSettings), update: vi.fn(), errors: {} };
const wrap = (ui: ReactNode) => render(<I18nProvider><ToastProvider><MemoryRouter>{ui}</MemoryRouter></ToastProvider></I18nProvider>);
const reason = 'Saved, but not applied yet.';

describe('P2-1 settings that take effect (api mode)', () => {
  it('Data sync: switch and interval stay editable; streams, retention and auto-retry are disabled with the reason', () => {
    wrap(<DataSyncTab {...props} />);
    expect(screen.getByRole('switch', { name: 'Auto sync' })).toBeEnabled();
    expect(screen.getByLabelText('How often')).toBeEnabled();
    expect(screen.getByTestId('sync-interval-note')).toHaveTextContent('never more often than the server allows');
    const retention = screen.getByLabelText('Keep data for');
    expect(retention).toBeDisabled();
    expect(retention).toHaveAttribute('title', reason);
    for (const box of screen.getAllByRole('checkbox')) {
      expect(box).toBeDisabled(); // the four streams and automatic retry
      expect(box).toHaveAttribute('title', reason);
    }
  });

  it('AI: switch and the three working categories stay editable; tired-content alerts and thresholds are disabled', () => {
    wrap(<AiTab {...props} />);
    expect(screen.getByRole('switch', { name: 'AI insights' })).toBeEnabled();
    const boxes = screen.getAllByRole('checkbox');
    const disabled = boxes.filter((b) => (b as HTMLInputElement).disabled);
    expect(boxes.length - disabled.length).toBe(3);
    expect(disabled).toHaveLength(1);
    expect(disabled[0].closest('label')).toHaveTextContent('Tired content alerts');
    expect(disabled[0]).toHaveAttribute('title', reason);
    for (const label of ['How sure the AI must be', 'Minimum data needed']) {
      expect(screen.getByLabelText(label)).toBeDisabled();
      expect(screen.getByLabelText(label)).toHaveAttribute('title', reason);
    }
  });

  it('Notifications: rules say they are not applied and link to preferences; test and Slack are disabled with reasons', () => {
    wrap(<NotificationsTab {...props} />);
    const note = screen.getByTestId('alert-rules-not-applied');
    expect(within(note).getByRole('link')).toHaveAttribute('href', '/notifications');
    expect(screen.getByTestId('digest-test')).toBeDisabled();
    expect(screen.getByTestId('digest-test').getAttribute('title')).toMatch(/not sent yet/);
    fireEvent.click(screen.getByRole('button', { name: /Edit rules/ }));
    for (const id of ['slack-show', 'slack-new']) {
      expect(screen.getByTestId(id)).toBeDisabled();
      expect(screen.getByTestId(id)).toHaveAttribute('title', 'There is no Slack connection yet.');
    }
  });
});
