import { fireEvent, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { routes } from '@/app/routes';

vi.mock('@/lib/config', async (importOriginal) => {
  const { config } = await importOriginal<typeof import('@/lib/config')>();
  return { config: { ...config, dataSource: 'api' } };
});

const basename = '/eko-social-analytics';

const pages = [
  ['/privacy-policy', 'Privacy Policy'],
  ['/terms-of-service', 'Terms of Service'],
  ['/data-deletion', 'Data Deletion Instructions'],
] as const;

function openPage(path: string) {
  const router = createMemoryRouter(withProviders(routes), {
    basename,
    initialEntries: [basename + path],
  });
  render(<RouterProvider router={router} />);
  return router;
}

describe('public legal pages', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
  });

  afterEach(() => vi.unstubAllGlobals());


  it.each(pages)('loads %s directly at the deployment subpath', async (path, title) => {
    const router = openPage(path);
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(basename + path);
    expect(screen.queryByRole('navigation', { name: 'Main menu' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', basename + '/login');
    expect(screen.getByRole('link', { name: title })).toHaveAttribute('aria-current', 'page');
  });

  it('keeps the subpath when opening deletion instructions from the privacy policy', async () => {
    openPage('/privacy-policy');
    const article = await screen.findByRole('article');
    const link = within(article).getByRole('link', { name: 'Data Deletion Instructions' });
    expect(link).toHaveAttribute('href', basename + '/data-deletion');
    fireEvent.click(link);
    expect(await screen.findByRole('heading', { level: 1, name: 'Data Deletion Instructions' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'grievance@eko.co.in' })).toHaveAttribute(
      'href', 'mailto:grievance@eko.co.in?subject=NADIA%20data%20deletion%20request',
    );
  });
});
