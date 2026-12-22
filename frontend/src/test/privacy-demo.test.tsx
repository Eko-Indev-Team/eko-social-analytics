/** Demo mode shows no privacy data at all and never calls the API (nothing fabricated; P0-5, P0-6). */
const get = vi.fn();
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'demo', apiBaseUrl: '', demoLatencyMs: 0, allowedEmailDomains: ['example.test'] },
  isDemoMode: true,
  modeText: (demo: string) => demo,
}));
vi.mock('@/lib/api/client', () => ({ apiClient: { get: (...a: unknown[]) => get(...a) } }));

import { render, screen } from '@testing-library/react';
import { PrivacyTab } from '@/features/settings/PrivacyTab';
import { I18nProvider } from '@/i18n/I18nContext';

it('explains that privacy controls need the live API and shows no sample results', () => {
  render(<I18nProvider><PrivacyTab /></I18nProvider>);
  expect(screen.getByText('Privacy controls need the live API. The demo shows no privacy data.')).toBeInTheDocument();
  expect(screen.queryByText('Retention policies')).not.toBeInTheDocument();
  expect(screen.queryByText(/Would remove/)).not.toBeInTheDocument();
  expect(get).not.toHaveBeenCalled();
});
