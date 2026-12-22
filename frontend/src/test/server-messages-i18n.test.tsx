import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { I18nProvider, useT } from '@/i18n/I18nContext';
import { SERVER_MESSAGES } from '@/i18n/serverMessages';
import { apiClient } from '@/lib/api/client';
import hi from '@/i18n/locales/hi.json';

const READ_ONLY = SERVER_MESSAGES.find((m) => m.startsWith('NADIA is in read-only integration mode'))!;

function respond(message: string) {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    new Response(JSON.stringify({ error: { code: 'integration_read_only', message, details: null } }), { status: 409 }),
  );
}

/** Renders once the Hindi dictionary has loaded (a translated word is on screen). */
function Probe() {
  const t = useT();
  return <span>{t('Dismiss')}</span>;
}

afterEach(() => vi.restoreAllMocks());

describe('server refusal messages (I18N-SRV-1)', () => {
  it('every listed server message has a Hindi translation (extract checks all 9 locales)', async () => {
    const dict = hi as Record<string, string>;
    expect(SERVER_MESSAGES.length).toBeGreaterThan(0);
    expect(SERVER_MESSAGES.filter((m) => !dict[m])).toEqual([]);
  });

  it('the API client shows a listed refusal in the chosen language and keeps the code', async () => {
    render(<I18nProvider initial="hi"><Probe /></I18nProvider>);
    await screen.findByText((hi as Record<string, string>)['Dismiss']);
    respond(READ_ONLY);
    const error = (await apiClient.post('/ads/x', {}).catch((e: unknown) => e)) as { message: string; code?: string };
    expect(error.code).toBe('integration_read_only');
    expect(error.message).toBe((hi as Record<string, string>)[READ_ONLY]);
  });

  it('a message that is not listed stays as the server sent it', async () => {
    render(<I18nProvider initial="hi"><Probe /></I18nProvider>);
    await screen.findByText((hi as Record<string, string>)['Dismiss']);
    respond('Campaign 42 was not found');
    const error = (await apiClient.post('/ads/x', {}).catch((e: unknown) => e)) as { message: string };
    expect(error.message).toBe('Campaign 42 was not found');
  });
});
