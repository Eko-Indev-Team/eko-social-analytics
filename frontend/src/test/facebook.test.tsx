/**
 * Facebook Page screens in demo mode (sample data): the service's in-memory store, the dashboard card, the
 * posts composer validation, and the Comments page's Facebook tab (reply, hide, delete with optimistic UI).
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { DEMO_FACEBOOK_PAGE_ID, demoFacebookPage } from '@/data/facebook';
import { FacebookPageCard } from '@/features/facebook/FacebookPageCard';
import { clearQueryCache } from '@/hooks/useQuery';
import CommentsPage from '@/pages/CommentsPage';
import FacebookPage from '@/pages/facebook/FacebookPage';
import FacebookPostsPage from '@/pages/facebook/FacebookPostsPage';
import { facebookService } from '@/services/facebook';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path: path.split('?')[0], element }]), { initialEntries: [path] });
  return { router, ...render(<RouterProvider router={router} />) };
}

const pad = (n: number) => String(n).padStart(2, '0');
const localInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

beforeEach(() => clearQueryCache());

describe('facebookService (demo mode)', () => {
  it('returns the clearly-labelled sample Page with 30 days of modest numbers', async () => {
    const status = await facebookService.status();
    expect(status.configured).toBe(true);
    expect(status.pages).toHaveLength(1);
    expect(status.pages[0].name).toMatch(/sample/i);
    const s = await facebookService.summary(DEMO_FACEBOOK_PAGE_ID, 30);
    expect(s.daily).toHaveLength(30);
    expect(s.followers).toBe(demoFacebookPage.followersCount);
    expect(s.followersDelta).toBeGreaterThan(0);
    expect(s.followers!).toBeLessThan(100_000); // thousands, not millions
    // M-2/M-3: daily unique reach is never added up, so there is no summed reach and no period rate.
    expect(s.reach).toBeNull();
    expect(s.engagementRate).toBeNull();
    expect(s.metrics.reach).toMatchObject({ value: null, status: 'unavailable', reason: 'not_additive' });
    expect(s.metrics.engagementRate).toMatchObject({ value: null, status: 'unavailable', reason: 'not_additive' });
    expect(s.metrics.engagements.value).toBe(s.daily.reduce((a, d) => a + (d.engagements ?? 0), 0));
    expect(s.metrics.followers.value).toBe(s.followers);
    expect(s.period.days).toBe(30);
    expect(s.period.dateTo).toBe(s.daily[s.daily.length - 1].date);
  });

  it('lists, creates and deletes posts and filters them by status', async () => {
    const all = await facebookService.posts(DEMO_FACEBOOK_PAGE_ID);
    expect(all.items.length).toBeGreaterThanOrEqual(8);
    const scheduled = await facebookService.posts(DEMO_FACEBOOK_PAGE_ID, 'scheduled');
    expect(scheduled.items.every((p) => p.status === 'scheduled')).toBe(true);
    const before = scheduled.total;
    const created = await facebookService.createPost(DEMO_FACEBOOK_PAGE_ID, {
      message: 'Service test post',
      scheduledAt: new Date(Date.now() + 3 * 86_400_000).toISOString(),
    });
    expect(created.status).toBe('scheduled');
    expect((await facebookService.posts(DEMO_FACEBOOK_PAGE_ID, 'scheduled')).total).toBe(before + 1);
    await facebookService.deletePost(created.id);
    expect((await facebookService.posts(DEMO_FACEBOOK_PAGE_ID, 'scheduled')).total).toBe(before);
    await expect(facebookService.summary('fbp_unknown')).rejects.toThrow(/not found/);
  });

  it('replies, hides and deletes comments; "unreplied" only lists comments without a Page reply', async () => {
    const unreplied = await facebookService.comments(DEMO_FACEBOOK_PAGE_ID, 'unreplied');
    expect(unreplied.items.length).toBeGreaterThan(0);
    expect(unreplied.items.every((c) => !c.repliedByPage)).toBe(true);
    const all = await facebookService.comments(DEMO_FACEBOOK_PAGE_ID, 'all');
    expect(all.total).toBeGreaterThan(unreplied.total);

    const target = unreplied.items[unreplied.items.length - 1];
    const replied = await facebookService.reply(target.id, 'Thank you!');
    expect(replied.repliedByPage).toBe(true);
    expect(replied.ourReply).toBe('Thank you!');
    expect((await facebookService.comments(DEMO_FACEBOOK_PAGE_ID, 'unreplied')).total).toBe(unreplied.total - 1);

    expect((await facebookService.hide(target.id, true)).isHidden).toBe(true);
    expect((await facebookService.hide(target.id, false)).isHidden).toBe(false);
    await facebookService.deleteComment(target.id);
    expect((await facebookService.comments(DEMO_FACEBOOK_PAGE_ID, 'all')).total).toBe(all.total - 1);
  });

  it('refuses the real connect flow in sample mode', async () => {
    await expect(facebookService.connectUrl()).rejects.toThrow(/API mode/);
  });
});

describe('Facebook screens (demo mode)', () => {
  it('dashboard card shows followers, 30-day engagements and media views (no summed reach, no rate) with an Open link', async () => {
    renderAt('/dashboard', <FacebookPageCard />);
    expect(await screen.findByText('Engagements, 30 days')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: demoFacebookPage.name })).toBeInTheDocument();
    expect(screen.getByText('Media views, 30 days')).toBeInTheDocument();
    expect(screen.queryByText('Reach, 30 days')).not.toBeInTheDocument();
    expect(screen.queryByText('Engagement rate')).not.toBeInTheDocument();
    expect(screen.queryByText(/\d\.\d\d%/)).not.toBeInTheDocument();
    expect(screen.getByText('Sample data')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open/ })).toHaveAttribute('href', '/facebook');
  });

  it('Facebook Page shows the header, the period, the status-aware KPIs, the growth chart and top posts', async () => {
    renderAt('/facebook', <FacebookPage />);
    expect(await screen.findByRole('heading', { name: 'Growth, day by day' })).toBeInTheDocument();
    for (const id of ['followers', 'net-followers', 'reach', 'views', 'engagements', 'page-views'])
      expect(screen.getByTestId(`fb-kpi-${id}`)).toBeInTheDocument();
    // Reach is unavailable with its reason, never a sum of daily uniques; there is no period engagement rate.
    expect(within(screen.getByTestId('fb-kpi-reach')).queryByText(/^\d/)).not.toBeInTheDocument();
    expect(screen.queryByText('Engagement rate')).not.toBeInTheDocument();
    expect(screen.getByText('Media views')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: demoFacebookPage.name })).toBeInTheDocument();
    expect(screen.getByText('Connected')).toBeInTheDocument();
    expect(await screen.findByText('Top posts')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /All posts/ })).toHaveAttribute('href', '/facebook/posts');
  });

  it('posts composer validates text, link, link + picture and the schedule window before saving', async () => {
    renderAt('/facebook/posts', <FacebookPostsPage />);
    const publish = await screen.findByRole('button', { name: 'Publish' });
    fireEvent.click(publish);
    expect(await screen.findByText('Write some text, or add a link or a picture.')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Text'), {
      target: { value: 'CSP recruitment in Gaya. Apply today!' },
    });
    fireEvent.change(screen.getByLabelText('Link (optional)'), {
      target: { value: 'not a link' },
    });
    fireEvent.click(publish);
    expect(await screen.findByText('The link must be a full web address starting with https://')).toBeInTheDocument();

    // Link + picture together is refused (Facebook shows only one).
    fireEvent.change(screen.getByLabelText('Link (optional)'), {
      target: { value: 'https://eko.in/csp' },
    });
    const file = new File([new Uint8Array([0xff, 0xd8, 0xff])], 'p.jpg', {
      type: 'image/jpeg',
    });
    fireEvent.change(screen.getByLabelText('Choose a picture'), {
      target: { files: [file] },
    });
    expect(await screen.findByText('Picture added')).toBeInTheDocument();
    fireEvent.click(publish);
    expect(await screen.findByText('Add a link or a picture, not both. Facebook shows only one of them.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove picture' }));

    // A PNG, or a JPEG over 8 MB, is refused before upload.
    fireEvent.change(screen.getByLabelText('Choose a picture'), {
      target: { files: [new File([new Uint8Array(4)], 'p.png', { type: 'image/png' })] },
    });
    expect(await screen.findByText('Upload a JPEG picture.')).toBeInTheDocument();
    const big = new File([new Uint8Array(10)], 'big.jpg', {
      type: 'image/jpeg',
    });
    Object.defineProperty(big, 'size', { value: 9 * 1024 * 1024 });
    fireEvent.change(screen.getByLabelText('Choose a picture'), {
      target: { files: [big] },
    });
    expect(await screen.findByText('The picture is too large (max 8 MB).')).toBeInTheDocument();

    // Schedule: too soon, then valid.
    fireEvent.click(screen.getByLabelText('Schedule'));
    fireEvent.change(screen.getByLabelText('Date and time'), {
      target: { value: localInput(new Date(Date.now() + 2 * 60_000)) },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Schedule post' }));
    expect(await screen.findByText('Choose a time at least 10 minutes from now.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Date and time'), {
      target: { value: localInput(new Date(Date.now() + 40 * 86_400_000)) },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Schedule post' }));
    expect(await screen.findByText('Posts can be scheduled at most 30 days ahead.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Date and time'), {
      target: { value: localInput(new Date(Date.now() + 2 * 86_400_000)) },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Schedule post' }));
    expect(await screen.findByText('Post scheduled')).toBeInTheDocument();
    expect(await screen.findByText('CSP recruitment in Gaya. Apply today!')).toBeInTheDocument();
  });

  it('publishing now asks for confirmation, and delete asks before removing a post', async () => {
    renderAt('/facebook/posts', <FacebookPostsPage />);
    fireEvent.change(await screen.findByLabelText('Text'), {
      target: { value: 'Published from the test' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }));
    const dialog = await screen.findByRole('dialog', {
      name: 'Publish this post now?',
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, publish' }));
    expect(await screen.findByText('Post published on Facebook')).toBeInTheDocument();
    const row = (await screen.findByText('Published from the test')).closest('tr')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Delete post' }));
    const confirm = await screen.findByRole('dialog', {
      name: 'Delete this post?',
    });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Yes, delete' }));
    expect(await screen.findByText('Post deleted')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Published from the test')).not.toBeInTheDocument());
  });
});

describe('Comments page tabs (demo mode)', () => {
  it('keeps the Instagram tab as the default', async () => {
    renderAt('/comments', <CommentsPage />);
    expect(screen.getByRole('tab', { name: /Instagram/ })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('link', { name: /View leads/ })).toBeInTheDocument();
  });

  it('Facebook tab: reply, hide/unhide and delete update the list at once with toasts', async () => {
    const { router } = renderAt('/comments?platform=facebook', <CommentsPage />);
    expect(screen.getByRole('tab', { name: /Facebook/ })).toHaveAttribute('aria-selected', 'true');
    // "Needs a reply" is the default filter.
    const kavita = await screen.findByRole('listitem', {
      name: 'Comment by Kavita Devi',
    });
    expect(screen.queryByRole('listitem', { name: 'Comment by Suresh Patel' })).not.toBeInTheDocument();

    // Reply: an empty reply is refused, then the reply is shown at once and the comment leaves the "needs a reply" list.
    fireEvent.click(within(kavita).getByRole('button', { name: 'Reply' }));
    fireEvent.click(within(kavita).getByRole('button', { name: 'Send reply' }));
    expect(await within(kavita).findByText('Write a reply first.')).toBeInTheDocument();
    fireEvent.change(within(kavita).getByLabelText('Reply to Kavita Devi'), {
      target: { value: 'हाँ कविता जी, आप आवेदन कर सकती हैं।' },
    });
    fireEvent.click(within(kavita).getByRole('button', { name: 'Send reply' }));
    expect(await screen.findByText('Reply sent')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('listitem', { name: 'Comment by Kavita Devi' })).not.toBeInTheDocument());

    // Hide / unhide.
    const neha = screen.getByRole('listitem', {
      name: 'Comment by Neha Verma',
    });
    fireEvent.click(within(neha).getByRole('button', { name: 'Hide' }));
    expect(await within(neha).findByText('Hidden')).toBeInTheDocument();
    expect(await screen.findByText('Comment hidden')).toBeInTheDocument();
    fireEvent.click(await within(screen.getByRole('listitem', { name: 'Comment by Neha Verma' })).findByRole('button', { name: 'Unhide' }));
    expect(await screen.findByText('Comment visible again')).toBeInTheDocument();

    // Delete asks first.
    const pooja = screen.getByRole('listitem', {
      name: 'Comment by Pooja Singh',
    });
    fireEvent.click(within(pooja).getByRole('button', { name: 'Delete' }));
    const dialog = await screen.findByRole('dialog', {
      name: 'Delete this comment?',
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, delete' }));
    await waitFor(() => expect(screen.queryByRole('listitem', { name: 'Comment by Pooja Singh' })).not.toBeInTheDocument());
    expect(await screen.findByText('Comment deleted')).toBeInTheDocument();

    // "All" includes replied comments.
    fireEvent.click(screen.getByRole('tab', { name: 'All' }));
    expect(await screen.findByRole('listitem', { name: 'Comment by Suresh Patel' })).toBeInTheDocument();
    expect(screen.getByRole('listitem', { name: 'Comment by Kavita Devi' })).toBeInTheDocument();

    // Switching back to Instagram drops the query parameter.
    fireEvent.click(screen.getByRole('tab', { name: /Instagram/ }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });
});
