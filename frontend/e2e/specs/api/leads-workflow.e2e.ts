/**
 * Unit 9 — lead integrity and the ad-lead workflow (P1-18, P1-17, X-3), against the real API and database:
 * the origin filter runs on the server across pages; an ad lead's status, assignee and notes are saved for real and
 * survive a reload and a new sign-in; a stale save is refused; Viewers, missing CSRF and other workspaces are refused;
 * attribution says where it came from or "Unavailable"; the Ad leads number is the stored count; ESAF stays honest.
 */
import { API_ORIGIN, expect, test } from '../../support/fixtures';
import { LEADS, PEOPLE } from '../../support/identities';

const RAVI = '910000000000002'; // Alpha, esaf_pitch
const ASHA = '910000000000001'; // Alpha, attributed from "Meta's lead record" by the Unit 9 seed
const MEERA = '910000000000003'; // Alpha, attributed from the ad by the backfill
const BHARAT = '920000000000001'; // Beta

const drawer = (page: import('@playwright/test').Page) => page.getByRole('dialog');

test('the origin filter is applied by the server before totals and paging', async ({ page, signIn, api, control }) => {
  expect(await control.seedUnit9()).toMatchObject({ adLeads: 30, instagramLeads: 5 });
  await signIn(page, PEOPLE.alphaOwner);
  const request = page.waitForRequest((r) => r.url().includes('/leads/unified') && new URL(r.url()).searchParams.get('origin') === 'ad_form');
  await page.goto('/leads?origin=ad_form');
  await request;
  await expect(page.getByText('Showing 1–25 of 30')).toBeVisible();
  await expect(page.getByRole('tab', { name: 'All leads 30' })).toBeVisible();
  await page.getByRole('navigation', { name: 'Pages' }).getByRole('button', { name: 'Next' }).click();
  await expect(page.getByText('Showing 26–30 of 30')).toBeVisible();
  await expect(page.getByTestId('lead-origin-chip').filter({ hasNotText: 'Ad form' })).toHaveCount(0);

  await page.getByRole('combobox', { name: 'Filter by origin' }).selectOption('comment');
  await expect(page.getByText('Showing 1–3 of 3')).toBeVisible();
  await expect(page.getByTestId('lead-origin-chip').filter({ hasNotText: 'Comment' })).toHaveCount(0);

  const alpha = await api(page);
  const second = await alpha.get('/leads/unified?origin=comment&pageSize=2&page=2');
  expect([second.status, second.json.total, second.json.items.length, second.json.counts.all]).toEqual([200, 3, 1, 3]);
  const website = await alpha.get('/leads/unified?origin=website');
  expect(website.json.items.map((i: { name: string }) => i.name)).toEqual(['Om Website']);
  expect((await alpha.get('/leads/unified?origin=email')).status).toBe(422);
  const all = await alpha.get('/leads/unified?pageSize=100');
  expect(all.json.total).toBe(35);
});

test('an Editor saves status, assignee and notes; they survive a reload and a new sign-in, and the audit has no note text', async ({ page, signIn, control }) => {
  await signIn(page, PEOPLE.alphaEditor);
  await page.goto(`/leads?lead=ad:${RAVI}`);
  const panel = drawer(page).getByRole('region', { name: 'Follow-up' });
  await expect(panel.getByRole('combobox', { name: 'Assigned to' })).toBeEnabled();
  await panel.getByRole('combobox', { name: 'Status' }).selectOption('contacted');
  await panel.getByRole('combobox', { name: 'Assigned to' }).selectOption({ label: 'Adam Admin' });
  // A Viewer cannot be chosen: only active Owners, Admins and Editors are offered.
  await expect(panel.getByRole('combobox', { name: 'Assigned to' }).getByRole('option', { name: 'Victor Viewer' })).toHaveCount(0);
  await panel.getByRole('textbox', { name: 'Notes' }).fill('Call after 6pm, prefers Hindi');
  await panel.getByRole('button', { name: 'Save follow-up' }).click();
  await expect(page.getByText('Lead follow-up saved').first()).toBeVisible();

  const row = async () =>
    (await control.sql<{ status: string; notes: string; assignee_member_id: string; workflow_version: number }>(
      'select status, notes, assignee_member_id, workflow_version from ads_leads where meta_lead_id = :id', { id: RAVI }))[0];
  expect(await row()).toEqual({ status: 'contacted', notes: 'Call after 6pm, prefers Hindi', assignee_member_id: 'mem-e2e-alpha-admin', workflow_version: 1 });

  await page.reload();
  await expect(panel.getByRole('combobox', { name: 'Status' })).toHaveValue('contacted');
  await expect(panel.getByRole('combobox', { name: 'Assigned to' })).toHaveValue('mem-e2e-alpha-admin');
  await expect(panel.getByRole('textbox', { name: 'Notes' })).toHaveValue('Call after 6pm, prefers Hindi');

  await page.context().clearCookies();
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto('/leads');
  const listed = page.getByRole('row', { name: /Ravi Synthetic/ });
  await expect(listed.getByText('Contacted')).toBeVisible();
  await expect(listed.getByText('Adam Admin')).toBeVisible();

  const leaked = await control.sql<{ n: number }>(
    "select count(*)::int as n from activity_events where payload::text like '%prefers Hindi%' or coalesce(diff::text, '') like '%prefers Hindi%' " +
      "or summary like '%prefers Hindi%' or narrative like '%prefers Hindi%'");
  expect(leaked).toEqual([{ n: 0 }]);
  const audited = await control.sql<{ n: number }>("select count(*)::int as n from activity_events where payload->>'type' = 'AD_LEAD_UPDATED' and payload->>'lead_id' = :id", { id: RAVI });
  expect(audited).toEqual([{ n: 1 }]);
});

test('a save based on an old version is refused and the latest version can be loaded', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaEditor);
  await page.goto(`/leads?lead=ad:${RAVI}`);
  const panel = drawer(page).getByRole('region', { name: 'Follow-up' });
  await panel.getByRole('combobox', { name: 'Status' }).selectOption('lost');
  // Meanwhile someone else saves (same version 0 the open form is based on).
  const other = await api(page);
  expect((await other.patch(`/ads/leads/${RAVI}`, { status: 'qualified', expectedVersion: 0 })).status).toBe(200);
  await panel.getByRole('button', { name: 'Save follow-up' }).click();
  const alert = panel.getByRole('alert');
  await expect(alert).toContainText('Someone else changed this lead while you were editing.');
  expect(await control.sql('select status, workflow_version from ads_leads where meta_lead_id = :id', { id: RAVI })).toEqual([{ status: 'qualified', workflow_version: 1 }]);
  await alert.getByRole('button', { name: 'Load the latest version' }).click();
  await expect(panel.getByRole('combobox', { name: 'Status' })).toHaveValue('qualified');
});

test('Viewers, requests without CSRF and other workspaces cannot change ad leads', async ({ page, signIn, api, control }) => {
  await signIn(page, PEOPLE.alphaViewer);
  await page.goto(`/leads?lead=ad:${RAVI}`);
  const panel = drawer(page).getByRole('region', { name: 'Follow-up' });
  await expect(panel.getByText('Notes are visible to editors and admins only.')).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Save follow-up' })).toHaveCount(0);
  await expect(panel.getByRole('combobox')).toHaveCount(0);
  const viewer = await api(page);
  const denied = await viewer.patch(`/ads/leads/${RAVI}`, { status: 'lost' });
  expect(denied.status).toBe(403);
  await page.context().clearCookies();

  await signIn(page, PEOPLE.alphaEditor);
  const noCsrf = await page.request.patch(`${API_ORIGIN}/api/v1/ads/leads/${RAVI}`, { data: { status: 'lost' } });
  expect(noCsrf.status()).toBe(403);
  const editor = await api(page);
  // Another workspace's lead is not found; another workspace's member cannot be assigned (same message as unknown ids).
  expect((await editor.patch(`/ads/leads/${BHARAT}`, { status: 'lost' })).status).toBe(404);
  const foreign = await editor.patch(`/ads/leads/${RAVI}`, { assigneeMemberId: 'mem-e2e-beta-owner' });
  const unknown = await editor.patch(`/ads/leads/${RAVI}`, { assigneeMemberId: 'mem-e2e-nobody' });
  expect([foreign.status, unknown.status]).toEqual([422, 422]);
  expect(foreign.json.error.message).toBe(unknown.json.error.message);
  const viewerAssignee = await editor.patch(`/ads/leads/${RAVI}`, { assigneeMemberId: 'mem-e2e-alpha-viewer' });
  expect(viewerAssignee.status).toBe(422);
  expect(await control.sql('select status, assignee_member_id, workflow_version from ads_leads where meta_lead_id in (:a, :b) order by meta_lead_id', { a: RAVI, b: BHARAT }))
    .toEqual([{ status: 'new', assignee_member_id: null, workflow_version: 0 }, { status: 'new', assignee_member_id: null, workflow_version: 0 }]);
});

test('campaign and ad set attribution show their source, or "Unavailable" when not known', async ({ page, signIn, control }) => {
  await signIn(page, PEOPLE.betaOwner);
  await page.goto(`/leads?lead=ad:${BHARAT}`);
  const row = (label: string) => drawer(page).locator('div', { has: page.locator('dt', { hasText: new RegExp(`^${label}$`) }) }).last();
  await expect(row('Meta campaign ID')).toContainText('Unavailable'); // never guessed from the campaign name
  await expect(row('Meta ad set ID')).toContainText('Unavailable');
  await page.context().clearCookies();

  await control.seedUnit9();
  await signIn(page, PEOPLE.alphaOwner);
  await page.goto(`/leads?lead=ad:${ASHA}`);
  await expect(row('Meta campaign ID')).toContainText('930000000000101');
  await expect(row('Meta campaign ID')).toContainText("(from Meta's lead record)");
  await expect(row('Meta ad set ID')).toContainText('930000000000201');
  await page.goto(`/leads?lead=ad:${MEERA}`);
  await expect(row('Meta campaign ID')).toContainText('930000000000101');
  await expect(row('Meta campaign ID')).toContainText('(from the ad this lead came through)');
  await expect(row('Meta ad set ID')).toContainText('Unavailable');
});

test('the dashboard counts the listed lead-form leads of its period, once per person, as the Leads page lists them', async ({ page, signIn, api, control }) => {
  // Unit 11: the live dashboard reads /dashboard/metrics (the legacy sample summary is refused in a live workspace).
  await signIn(page, PEOPLE.alphaOwner);
  await control.seedUnit9();
  await page.goto('/dashboard');
  const alpha = await api(page);
  expect((await alpha.get('/dashboard/summary')).status).toBe(409);
  const metrics = await alpha.get('/dashboard/metrics');
  expect(metrics.status).toBe(200);
  const { dateFrom, dateTo, timezone } = metrics.json.period;
  expect(timezone).toBe('Asia/Kolkata');
  const listed = await alpha.get('/leads/unified?origin=ad_form&pageSize=200');
  expect(listed.json.total).toBe(LEADS.alpha.length + 27);
  const istDay = (iso: string) => new Date(new Date(iso).getTime() + 330 * 60_000).toISOString().slice(0, 10);
  const inPeriod = (listed.json.items as Array<{ createdAt: string }>).filter((i) => istDay(i.createdAt) >= dateFrom && istDay(i.createdAt) <= dateTo);
  expect(metrics.json.leads.adLeadSubmissions.value).toBe(inPeriod.length); // the same set as the Leads page, dated by Meta's created time
  expect(metrics.json.leads.adLeadPeople.value).toBeLessThanOrEqual(inPeriod.length);
  await expect(page.getByTestId('dash-leads-forms')).toContainText(String(metrics.json.leads.adLeadPeople.value));
});

test('ESAF: an unknown education is not shown as "below 12th", and a saved answer stays with the lead', async ({ page, signIn, control }) => {
  await control.seedUnit9();
  await signIn(page, PEOPLE.alphaEditor);
  await page.goto('/leads?origin=ad_form');
  await page.getByRole('searchbox', { name: 'Search leads' }).or(page.getByRole('textbox', { name: 'Search leads' })).fill('Pager Synthetic 0');
  await expect(page.getByText('Showing 1–10 of 10')).toBeVisible(); // the server's search, inside the origin filter
  const rowOf = (name: string) => page.getByRole('row', { name: new RegExp(name) });
  await expect(rowOf('Pager Synthetic 02')).toContainText('No ESAF pitch (below 12th)'); // education_ok = false
  await expect(rowOf('Pager Synthetic 00')).not.toContainText('No ESAF pitch'); // education not known
  await expect(rowOf('Pager Synthetic 01')).not.toContainText('No ESAF pitch'); // 12th or above

  // In the drawer: type a note, answer the ESAF pitch, then save the follow-up. The ESAF save must not make the open
  // follow-up form stale, and the typed note must not be lost.
  await page.goto(`/leads?lead=ad:${RAVI}`);
  const panel = drawer(page).getByRole('region', { name: 'Follow-up' });
  await expect(panel.getByRole('combobox', { name: 'Assigned to' })).toBeEnabled();
  await panel.getByRole('textbox', { name: 'Notes' }).fill('Pitched ESAF on the call');
  await drawer(page).getByRole('group', { name: 'ESAF answer for Ravi Synthetic' }).getByRole('button', { name: 'No' }).click();
  await expect(page.getByText('ESAF answer saved').first()).toBeVisible();
  await expect(panel.getByRole('textbox', { name: 'Notes' })).toHaveValue('Pitched ESAF on the call');
  await panel.getByRole('combobox', { name: 'Status' }).selectOption('contacted');
  await panel.getByRole('button', { name: 'Save follow-up' }).click();
  await expect(page.getByText('Lead follow-up saved').first()).toBeVisible();
  await expect(panel.getByRole('alert')).toHaveCount(0);
  expect(await control.sql('select esaf_response, esaf_response_source, status, notes, workflow_version from ads_leads where meta_lead_id = :id', { id: RAVI }))
    .toEqual([{ esaf_response: 'no', esaf_response_source: 'staff', status: 'contacted', notes: 'Pitched ESAF on the call', workflow_version: 1 }]);
});
