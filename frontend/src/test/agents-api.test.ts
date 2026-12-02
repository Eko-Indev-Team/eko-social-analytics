/** Agents service in api mode: real `/agents` paths and bodies, and never sample data. */
vi.mock('@/lib/config', () => ({
  config: { dataSource: 'api', apiBaseUrl: 'http://api.test/api/v1', demoLatencyMs: 0 },
  isDemoMode: false,
  modeText: (_demo: string, api: string) => api,
}));

import { agentsService } from '@/services/agents';

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn().mockImplementation(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fn);
  return fn;
}

describe('agentsService in api mode', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('reads the inbox from GET /agents/actions and returns an empty inbox as empty', async () => {
    const fetchMock = mockFetch(200, []);
    await expect(agentsService.inbox('proposed', 'ops_watchdog')).resolves.toEqual([]);
    expect(fetchMock.mock.calls[0][0]).toBe('http://api.test/api/v1/agents/actions?status=proposed&agent=ops_watchdog');
  });

  it('posts approve, modify (payload) and reject (reason) to the action routes', async () => {
    const fetchMock = mockFetch(200, { id: 'aga_1', status: 'done' });
    await agentsService.approve('aga_1');
    await agentsService.modify('aga_1', { title: 'New' });
    await agentsService.reject('aga_1', 'Wrong');
    const calls = fetchMock.mock.calls.map(([url, init]) => [url, init.method, init.body]);
    expect(calls).toEqual([
      ['http://api.test/api/v1/agents/actions/aga_1/approve', 'POST', undefined],
      ['http://api.test/api/v1/agents/actions/aga_1/modify', 'POST', JSON.stringify({ payload: { title: 'New' } })],
      ['http://api.test/api/v1/agents/actions/aga_1/reject', 'POST', JSON.stringify({ reason: 'Wrong' })],
    ]);
  });

  it('patches settings, runs now and kills through the agent routes', async () => {
    const fetchMock = mockFetch(200, {});
    await agentsService.update('ops_watchdog', { autonomyLevel: 2 });
    await agentsService.runNow('ops_watchdog');
    await agentsService.kill('ops_watchdog');
    expect(fetchMock.mock.calls.map(([url, init]) => `${init.method} ${url}`)).toEqual([
      'PATCH http://api.test/api/v1/agents/ops_watchdog',
      'POST http://api.test/api/v1/agents/ops_watchdog/run',
      'POST http://api.test/api/v1/agents/ops_watchdog/kill',
    ]);
  });

  it('surfaces a server error instead of falling back to sample data', async () => {
    mockFetch(403, { error: { code: 'forbidden', message: 'Your role (Viewer) does not allow this action.' } });
    await expect(agentsService.list()).rejects.toThrow(/Viewer/);
  });
});
