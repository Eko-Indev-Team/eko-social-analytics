import { render, screen } from '@testing-library/react';
import { IntegrationModeBanner } from '@/components/layout/IntegrationModeBanner';
import type { WorkspaceMode } from '@/features/live/workspaceMode';

/** Wave 0 B5: the server's integration mode (from /auth/me) decides whether a live workspace explains read-only mode. */
const state: { mode: WorkspaceMode; integrationMode: 'read_only' | 'live' | undefined; signedIn: boolean } = {
  mode: 'live', integrationMode: 'read_only', signedIn: true,
};
vi.mock('@/app/AuthContext', () => ({
  useAuth: () => ({ me: state.signedIn ? { integrationMode: state.integrationMode } : null }),
}));
vi.mock('@/features/live/workspaceMode', () => ({ useWorkspaceMode: () => state.mode }));

const TITLE = 'Read-only integration mode';

describe('IntegrationModeBanner', () => {
  beforeEach(() => {
    Object.assign(state, { mode: 'live', integrationMode: 'read_only', signedIn: true });
  });

  it('explains read-only mode in a live workspace on a read-only server', () => {
    render(<IntegrationModeBanner />);
    expect(screen.getByTestId('integration-read-only')).toBeInTheDocument();
    expect(screen.getByText(TITLE)).toBeInTheDocument();
    expect(screen.getByText(/does not change anything there/)).toBeInTheDocument();
  });

  it('fails closed: a server that does not report the mode is treated as read-only', () => {
    state.integrationMode = undefined;
    render(<IntegrationModeBanner />);
    expect(screen.getByText(TITLE)).toBeInTheDocument();
    state.signedIn = false; // no session details at all
    render(<IntegrationModeBanner />);
    expect(screen.getAllByText(TITLE)).toHaveLength(2);
  });

  it('stays hidden when the server is live', () => {
    state.integrationMode = 'live';
    render(<IntegrationModeBanner />);
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
  });

  it('stays hidden in sample-data workspaces and the demo build (they never reach Meta anyway)', () => {
    for (const mode of ['demo-workspace', 'demo-build'] as const) {
      state.mode = mode;
      const { unmount } = render(<IntegrationModeBanner />);
      expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
      unmount();
    }
  });
});
