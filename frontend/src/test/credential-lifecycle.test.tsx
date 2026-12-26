/**
 * Unit 4 (P1-20, SYNC-1, ambiguous ads outcomes) in the interface: what the scheduled credential check found, the
 * Page's durable sync job, an unconfirmed Meta change, and the "a newer sign-in was kept" callback. Nothing claims
 * more than the server reported: no invented expiry, and a queued or running sync is never shown as completed.
 */
import { render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { DraftStatusBadges } from '@/features/ad-studio/studioUi';
import { CredentialHealthLine, PageSyncLine } from '@/features/connections/CredentialHealthLine';
import { facebookCallbackReasons } from '@/features/facebook/facebookMeta';
import { callbackReasons } from '@/features/instagram/liveMeta';
import { I18nProvider } from '@/i18n/I18nContext';
import type { CredentialHealth, PageSync, SyncJob } from '@/types/credentials';

const health = (over: Partial<CredentialHealth> = {}): CredentialHealth => ({
  status: 'valid',
  checkedAt: '2026-12-10T05:00:00Z',
  attemptedAt: '2026-12-10T05:00:00Z',
  expiresAt: null,
  dataAccessExpiresAt: null,
  missingScopes: [],
  errorCode: null,
  method: 'debug_token',
  nextCheckAt: '2026-12-11T05:00:00Z',
  ...over,
});

const job = (over: Partial<SyncJob> = {}): SyncJob => ({
  id: 'fbj_1',
  status: 'queued',
  trigger: 'manual',
  queuedAt: '2026-12-10T05:00:00Z',
  startedAt: null,
  finishedAt: null,
  retryCount: 0,
  maxRetries: 3,
  nextRetryAt: null,
  errorCategory: null,
  errorMessage: null,
  ...over,
});

const inEnglish = (node: ReactNode) => render(<I18nProvider initial="en">{node}</I18nProvider>);

describe('CredentialHealthLine', () => {
  it('renders nothing when the server sent no health (older server or disconnected connection)', () => {
    const { container } = inEnglish(<CredentialHealthLine health={null} />);
    expect(container.textContent).toBe('');
  });

  it('not checked yet: says so and claims no expiry', () => {
    inEnglish(<CredentialHealthLine health={health({ status: 'unknown', checkedAt: null, method: null })} />);
    const line = screen.getByTestId('credential-health');
    expect(line).toHaveTextContent('Authorization not checked yet');
    expect(line).not.toHaveTextContent(/Expires|No expiry|Checked/);
  });

  it('valid with no expiry reported: says Meta reported none (never "expired")', () => {
    inEnglish(<CredentialHealthLine health={health()} />);
    const line = screen.getByTestId('credential-health');
    expect(line).toHaveTextContent('Authorization valid');
    expect(line).toHaveTextContent('Checked Dec 10, 2026');
    expect(line).toHaveTextContent('No expiry reported by Meta');
  });

  it('expiring: shows the earliest date Meta reported', () => {
    inEnglish(<CredentialHealthLine health={health({ status: 'expiring', expiresAt: '2027-02-01T00:00:00Z', dataAccessExpiresAt: '2026-12-13T00:00:00Z' })} />);
    const line = screen.getByTestId('credential-health');
    expect(line).toHaveTextContent('Authorization expires soon: reconnect before it does');
    expect(line).toHaveTextContent('Expires Dec 13, 2026');
    expect(line).not.toHaveTextContent('No expiry');
  });

  it('invalid and missing permissions ask for a reconnect; permissions are named', () => {
    const { unmount } = inEnglish(<CredentialHealthLine health={health({ status: 'invalid', errorCode: 'token_invalid' })} />);
    expect(screen.getByTestId('credential-health')).toHaveTextContent('Authorization no longer valid: reconnect required');
    expect(screen.getByTestId('credential-health')).not.toHaveTextContent('No expiry');
    unmount();
    inEnglish(<CredentialHealthLine health={health({ status: 'insufficient_permissions', missingScopes: ['read_insights', 'pages_manage_posts'] })} />);
    const line = screen.getByTestId('credential-health');
    expect(line).toHaveTextContent('Permissions missing: reconnect required');
    expect(line).toHaveTextContent('read_insights, pages_manage_posts');
  });

  it('a check that got no answer is not a verdict: no expiry claim, says it will retry', () => {
    inEnglish(<CredentialHealthLine health={health({ status: 'unavailable', checkedAt: null, errorCode: 'rate_limited', expiresAt: '2027-01-01T00:00:00Z' })} />);
    const line = screen.getByTestId('credential-health');
    expect(line).toHaveTextContent('Authorization check temporarily unavailable; it will retry');
    expect(line).not.toHaveTextContent(/Expires|No expiry|valid/);
  });

  it('is translated (Hindi)', async () => {
    render(
      <I18nProvider initial="hi">
        <CredentialHealthLine health={health()} />
      </I18nProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('credential-health')).toHaveTextContent('ऑथराइज़ेशन मान्य')); // dictionary loads async
    const line = screen.getByTestId('credential-health');
    expect(line).toHaveTextContent('Meta ने कोई एक्सपायरी नहीं बताई');
    expect(line).toHaveTextContent('Dec 10, 2026 को जाँचा गया');
  });
});

describe('PageSyncLine', () => {
  it('renders nothing without a job', () => {
    const { container } = inEnglish(<PageSyncLine sync={{ active: null, last: null }} />);
    expect(container.textContent).toBe('');
  });

  it('an active job wins over the last finished one and is never shown as completed', () => {
    const sync: PageSync = { active: job({ status: 'running' }), last: job({ id: 'fbj_0', status: 'succeeded', finishedAt: '2026-12-09T05:00:00Z' }) };
    inEnglish(<PageSyncLine sync={sync} />);
    const line = screen.getByTestId('page-sync-status');
    expect(line).toHaveTextContent('Syncing now');
    expect(line).not.toHaveTextContent(/completed|Dec 09/);
  });

  it.each([
    ['queued', 'Sync queued'],
    ['retrying', 'Sync retry scheduled'],
  ] as const)('active %s job', (status, label) => {
    inEnglish(<PageSyncLine sync={{ active: job({ status }), last: null }} />);
    expect(screen.getByTestId('page-sync-status')).toHaveTextContent(label);
  });

  it.each([
    ['succeeded', 'Last sync completed'],
    ['failed', 'Last sync failed'],
    ['cancelled', 'Last sync cancelled'],
    ['stale', 'Last sync stopped: the authorization changed'],
  ] as const)('last %s job shows its finish date', (status, label) => {
    inEnglish(<PageSyncLine sync={{ active: null, last: job({ status, finishedAt: '2026-12-09T05:00:00Z' }) }} />);
    const line = screen.getByTestId('page-sync-status');
    expect(line).toHaveTextContent(label);
    expect(line).toHaveTextContent('Dec 09, 2026');
  });
});

describe('unconfirmed Meta changes and superseded sign-ins', () => {
  it('an unresolved draft is labelled "Unconfirmed", not failed or running', () => {
    inEnglish(<DraftStatusBadges status="unresolved" mode="live" />);
    expect(screen.getByText('Unconfirmed')).toBeInTheDocument();
    expect(screen.queryByText(/Failed|Running/)).toBeNull();
  });

  it('a superseded OAuth callback has an explanation for Facebook and Instagram', () => {
    for (const reasons of [facebookCallbackReasons, callbackReasons]) {
      expect(reasons.superseded.title).toBe('A newer connection was kept');
      expect(reasons.superseded.detail).toMatch(/Another sign-in finished after this one started/);
    }
  });
});
