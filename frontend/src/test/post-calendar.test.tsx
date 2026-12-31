/**
 * Content calendar (demo mode): the repeat rules the composers preview, the calendar maths, the sample service, and
 * the page (banner, month / week / list, platform filter, details modal, cancel series, drag to move, locked posts).
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { byDay, dayKey, moveToDay, shift, stats, visibleRange } from '@/features/calendar/calendarModel';
import { emptyRepeat, expandDates, repeatProblems, toRule, type RepeatDraft } from '@/features/calendar/repeat';
import { clearQueryCache } from '@/hooks/useQuery';
import CalendarPage from '@/pages/publishing/CalendarPage';
import { postCalendarService } from '@/services/postCalendar';
import type { CalendarItem } from '@/types/postCalendar';

configure({ asyncUtilTimeout: 8000 });

// Wednesday 13 January 2027, 08:00 local: every sample item (yesterday … +10 days) falls in January.
const NOW = new Date(2027, 0, 13, 8, 0, 0);

const draft = (over: Partial<RepeatDraft>): RepeatDraft => ({ ...emptyRepeat(), ...over });

describe('repeat rules', () => {
  const first = new Date(2027, 0, 13, 10, 0); // a Wednesday

  it('daily makes N posts a day apart, the first included, at the same time', () => {
    const dates = expandDates(draft({ frequency: 'daily', count: 5 }), first);
    expect(dates.map(dayKey)).toEqual(['2027-01-13', '2027-01-14', '2027-01-15', '2027-01-16', '2027-01-17']);
    expect(dates.every((d) => d.getHours() === 10 && d.getMinutes() === 0)).toBe(true);
  });

  it('weekdays skips Saturday and Sunday; weekly keeps the chosen days (0 = Monday)', () => {
    expect(expandDates(draft({ frequency: 'weekdays', count: 4 }), first).map(dayKey)).toEqual(['2027-01-13', '2027-01-14', '2027-01-15', '2027-01-18']);
    expect(expandDates(draft({ frequency: 'weekly', weekdays: [0, 3], count: 4 }), first).map(dayKey)).toEqual(['2027-01-13', '2027-01-14', '2027-01-18', '2027-01-21']);
  });

  it('ends on a date (inclusive)', () => {
    expect(expandDates(draft({ frequency: 'daily', ends: 'until', until: '2027-01-16' }), first)).toHaveLength(4);
  });

  it('names what is wrong, and builds the server rule', () => {
    expect(repeatProblems(draft({ frequency: 'off' }), first)).toEqual([]);
    expect(repeatProblems(draft({ frequency: 'weekly', weekdays: [] }), first)).toContain('Pick at least one day of the week.');
    expect(repeatProblems(draft({ frequency: 'daily', count: 1 }), first)).toContain('A repeat makes 2 to 90 posts.');
    expect(repeatProblems(draft({ frequency: 'daily', count: 91 }), first)).toContain('A repeat makes 2 to 90 posts.');
    expect(repeatProblems(draft({ frequency: 'daily', ends: 'until', until: '' }), first)).toContain('Choose when the repeat ends.');
    expect(repeatProblems(draft({ frequency: 'daily', ends: 'until', until: '2027-01-01' }), first)).toContain('The end date is before the first post.');
    expect(repeatProblems(draft({ frequency: 'daily', ends: 'until', until: '2027-12-31' }), first)).toContain('That makes more than 90 posts. Choose an earlier end date.');
    expect(toRule(draft({ frequency: 'off' }))).toBeNull();
    expect(toRule(draft({ frequency: 'weekly', weekdays: [4, 1], count: 6 }))).toEqual({ frequency: 'weekly', weekdays: [1, 4], count: 6 });
    expect(toRule(draft({ frequency: 'daily', ends: 'until', until: '2027-02-01' }))).toEqual({ frequency: 'daily', until: '2027-02-01' });
  });
});

describe('calendar maths', () => {
  it('a month grid starts on Monday and covers whole weeks; a week is Monday to Sunday', () => {
    const month = visibleRange('month', new Date(2027, 0, 13));
    expect(month.days[0].getDay()).toBe(1);
    expect(dayKey(month.days[0])).toBe('2026-12-28');
    expect(month.days.length % 7).toBe(0);
    expect(month.days.some((d) => dayKey(d) === '2027-01-31')).toBe(true);
    const week = visibleRange('week', new Date(2027, 0, 17)); // a Sunday
    expect(week.days.map(dayKey)).toEqual(['2027-01-11', '2027-01-12', '2027-01-13', '2027-01-14', '2027-01-15', '2027-01-16', '2027-01-17']);
    expect(dayKey(shift('month', new Date(2027, 0, 31), 1))).toMatch(/^2027-02/);
    expect(dayKey(shift('week', new Date(2027, 0, 13), -1))).toBe('2027-01-06');
  });

  it('moving to another day keeps the time; grouping and stats count the right things', () => {
    const moved = moveToDay(new Date(2027, 0, 13, 18, 45).toISOString(), new Date(2027, 0, 20));
    expect([dayKey(moved), moved.getHours(), moved.getMinutes()]).toEqual(['2027-01-20', 18, 45]);
    const item = (over: Partial<CalendarItem>) => ({ ref: 'x', status: 'scheduled', at: new Date(2027, 0, 13, 9).toISOString(), seriesId: null, organicSignups: null, ...over }) as CalendarItem;
    const items = [item({ ref: 'a' }), item({ ref: 'b', status: 'published', organicSignups: 4 }), item({ ref: 'c', seriesId: 's1' }), item({ ref: 'd', seriesId: 's1' })];
    expect(byDay(items).get('2027-01-13')).toHaveLength(4);
    expect(stats(items)).toMatchObject({ scheduled: 3, published: 1, series: 1, signups: 4 });
  });
});

describe('content calendar page (demo mode)', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW);
    clearQueryCache();
    postCalendarService.resetDemo();
  });
  afterEach(() => vi.useRealTimers());

  function renderPage() {
    const router = createMemoryRouter(withProviders([{ path: '/publishing/calendar', element: <CalendarPage /> }]), { initialEntries: ['/publishing/calendar'] });
    return render(<RouterProvider router={router} />);
  }

  it('shows the banner, Facebook and Instagram posts together, and filters by platform', async () => {
    renderPage();
    expect(await screen.findByTestId('calendar-month', undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByTestId('calendar-period')).toHaveTextContent(/January 2027/);
    expect(within(screen.getByTestId('calendar-banner')).getByText(/posts lined up/)).toBeInTheDocument();
    expect(screen.getByTestId('calendar-item-psi_demo_1')).toBeInTheDocument(); // Instagram series
    expect(screen.getByTestId('calendar-item-fbpo_demo_s1')).toBeInTheDocument(); // Facebook
    expect(screen.getByTestId('calendar-item-fbpo_demo_s2')).toHaveTextContent('Agent');

    fireEvent.click(screen.getByRole('tab', { name: /Facebook/ }));
    await waitFor(() => expect(screen.queryByTestId('calendar-item-psi_demo_1')).toBeNull());
    expect(screen.getByTestId('calendar-item-fbpo_demo_s1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'List' }));
    expect(await screen.findByTestId('calendar-list')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Week' }));
    expect(await screen.findByTestId('calendar-week')).toBeInTheDocument();
  });

  it('opens a repeating post and cancels the rest of the series', async () => {
    renderPage();
    fireEvent.click(await screen.findByTestId('calendar-item-psi_demo_3', undefined, { timeout: 15000 }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Repeat, post 3')).toBeInTheDocument();
    expect(within(dialog).getByText('Waiting for the post to go live')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel series' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, cancel the series' }));
    expect(await screen.findByText('Repeating post cancelled')).toBeInTheDocument();
    expect(screen.getByText('10 posts still to come were removed.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('calendar-item-psi_demo_1')).toBeNull());
  });

  it('a published post shows its numbers, the first comment and organic sign-ups, and stays read-only for time', async () => {
    renderPage();
    const published = (await postCalendarService.calendar(new Date(2000, 0, 1), new Date(2100, 0, 1))).items.find((i) => i.status === 'published' && i.organicSignups);
    expect(published).toBeTruthy();
    // Sample published posts can be from another month: open them from the list of their month.
    const at = new Date(published!.at!);
    const months = (NOW.getFullYear() - at.getFullYear()) * 12 + NOW.getMonth() - at.getMonth();
    await screen.findByTestId('calendar-month', undefined, { timeout: 15000 });
    for (let i = 0; i < months; i++) fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
    fireEvent.click(await screen.findByTestId(`calendar-item-${published!.ref}`));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Website link added as the first comment')).toBeInTheDocument();
    expect(within(dialog).getByTestId('organic-signups')).toHaveTextContent(String(published!.organicSignups));
    expect(within(dialog).queryByLabelText('Date and time')).toBeNull();
    expect(within(dialog).getByText('Published posts can be re-worded, not moved.')).toBeInTheDocument();
  });

  it('drags a movable post to another day (same time) and refuses a locked one with the reason', async () => {
    renderPage();
    const chip = await screen.findByTestId('calendar-item-fbpo_demo_s1', undefined, { timeout: 15000 });
    const before = (await postCalendarService.calendar(new Date(2000, 0, 1), new Date(2100, 0, 1))).items.find((i) => i.ref === 'fbpo_demo_s1')!;
    const store = new Map<string, string>();
    const dataTransfer = { setData: (k: string, v: string) => store.set(k, v), getData: (k: string) => store.get(k) ?? '', effectAllowed: 'move', dropEffect: 'move' };
    fireEvent.dragStart(chip, { dataTransfer });
    const target = screen.getByTestId('calendar-day-2027-01-25');
    fireEvent.dragOver(target, { dataTransfer });
    fireEvent.drop(target, { dataTransfer });
    expect(await screen.findByText('Post moved')).toBeInTheDocument();
    const after = (await postCalendarService.calendar(new Date(2000, 0, 1), new Date(2100, 0, 1))).items.find((i) => i.ref === 'fbpo_demo_s1')!;
    expect(dayKey(new Date(after.at!))).toBe('2027-01-25');
    expect(new Date(after.at!).getHours()).toBe(new Date(before.at!).getHours());

    // The scheduled video cannot be moved (Meta): no drag, and the details say why.
    const video = screen.getByTestId('calendar-item-fbpo_demo_s2');
    expect(video).toHaveAttribute('draggable', 'false');
    fireEvent.click(video);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Meta does not let NADIA move a scheduled video/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Cancel post' })).toBeInTheDocument();
  });

  it('the sample service refuses to move a locked post', async () => {
    await expect(postCalendarService.updateItem('fbpo_demo_s2', { scheduledAt: new Date(2027, 0, 20, 9).toISOString() })).rejects.toThrow(/scheduled video/);
  });
});
