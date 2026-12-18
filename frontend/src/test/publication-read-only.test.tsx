import { render, screen } from '@testing-library/react';
import { PublicationList } from '@/features/instagram/PublicationList';
import { clearQueryCache } from '@/hooks/useQuery';
import { instagramPublishingService } from '@/services/instagramPublishing';
import type { Publication } from '@/types/instagramPublishing';

/** Wave 0 B5: a post stopped by read-only mode reads as a safety restriction, keeps its content, and is not an error. */
const base: Publication = {
  id: 'igp_1', accountId: 'igc_1', accountUsername: 'synthetic_account', kind: 'image', caption: 'Synthetic caption',
  items: [{ type: 'image', url: 'https://cdn.example.com/1.jpg' } as Publication['items'][number]], shareToFeed: null, altText: null,
  coverUrl: null, status: 'failed', scheduledAt: '2026-12-20T10:00:00Z', publishedAt: null, igMediaId: null, permalink: null,
  errorCode: 'integration_read_only', errorMessage: 'NADIA is in read-only integration mode.', createdAt: '2026-12-17T10:00:00Z',
  createdByName: 'Synthetic Person', canCancel: false,
};

describe('Publication list in read-only mode', () => {
  beforeEach(() => clearQueryCache());
  afterEach(() => vi.restoreAllMocks());

  it('shows a post blocked by read-only mode as blocked, with its content and schedule kept, and no retry', async () => {
    vi.spyOn(instagramPublishingService, 'publications').mockResolvedValue([
      base,
      { ...base, id: 'igp_2', errorCode: 'container_error', errorMessage: 'Instagram rejected the picture.', caption: 'Other post' },
    ]);
    render(<PublicationList usernames={{}} />);
    expect(await screen.findByText('Blocked — Read-only mode')).toBeInTheDocument();
    expect(screen.getByTestId('publication-read-only')).toHaveTextContent('It will not be published automatically');
    expect(screen.getByText('Synthetic caption')).toBeInTheDocument();
    expect(screen.getAllByText(/Scheduled for/).length).toBe(2);
    // An ordinary failure still reads as a failure, with its own reason.
    expect(screen.getByText('Failed')).toBeInTheDocument();
    expect(screen.getByText('Instagram rejected the picture.')).toBeInTheDocument();
    expect(screen.queryByText('NADIA is in read-only integration mode.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument();
  });

  it('shows a post deferred by the publishing quota with its reason, not as a failure (P1-22)', async () => {
    vi.spyOn(instagramPublishingService, 'publications').mockResolvedValue([
      { ...base, status: 'scheduled', errorCode: 'publishing_quota', errorMessage: 'quota', canCancel: true },
    ]);
    render(<PublicationList usernames={{}} />);
    expect(await screen.findByTestId('publication-deferred')).toHaveTextContent('daily publishing limit');
    expect(screen.getByText(/Scheduled for/)).toBeInTheDocument();
    expect(screen.queryByText('Failed')).not.toBeInTheDocument();
  });
});
