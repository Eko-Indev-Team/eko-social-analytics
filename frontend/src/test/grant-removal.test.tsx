import { render, screen } from '@testing-library/react';
import { GrantStatus } from '@/features/accounts/GrantRemoval';
import { I18nProvider } from '@/i18n/I18nContext';

describe('provider access after disconnect', () => {
  it.each([
    ['confirmed', 'Meta confirmed removal'], ['failed', 'Meta refused removal'],
    ['unknown', 'Removal unconfirmed. Reconnect blocked.'], ['pending', 'Pending'], ['in_progress', 'Pending'],
    ['manually_resolved', 'Manually recorded'], ['skipped_shared', 'Another connection uses this login'],
    ['not_supported', 'No removal request sent'], ['local_only', 'No removal request sent'],
  ])('keeps local and provider results distinct for %s', (state, label) => {
    render(<I18nProvider><GrantStatus entry={{id: 'r', label: 'Example', state, contract: 'instagram_login',
      canRecord: ['unknown', 'not_supported'].includes(state), canCheck: state === 'unknown'}} /></I18nProvider>);
    expect(screen.getByText(/Disconnected in NADIA/)).toBeInTheDocument();
    expect(screen.getByText(label)).toBeInTheDocument();
    if (state === 'unknown') {
      expect(screen.getByText('Check again')).toBeInTheDocument();
      expect(screen.queryByText('Meta confirmed removal')).not.toBeInTheDocument();
    }
    if (state === 'not_supported') expect(screen.getByText(/Apps and websites/)).toBeInTheDocument();
  });
});
