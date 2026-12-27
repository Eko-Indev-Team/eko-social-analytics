import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { LinkButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { ImageWithFallback } from '@/components/ui/Misc';
import { useQuery } from '@/hooks/useQuery';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn, formatCompact } from '@/lib/format';
import { instagramService } from '@/services/instagram';
import type { InstagramConnection, InstagramMedia } from '@/types/instagram';

/**
 * Shared pieces for the live (api) build: every page here reads only what NADIA synced from Instagram.
 * Nothing in this module ever falls back to sample data.
 */

/** The workspace's live Instagram connections (disconnected ones left out). The demo build has no server: it asks nothing. */
export function useLiveConnections() {
  const status = useQuery('instagram:status', instagramService.status, { enabled: !isDemoMode, isEmpty: () => false });
  const enabled = status.data?.enabled === true;
  const accounts = useQuery('instagram:accounts', instagramService.accounts, { enabled, isEmpty: () => false });
  const live = (accounts.data ?? []).filter((c) => c.status !== 'disconnected');
  const loading = !isDemoMode && (status.status === 'loading' || (enabled && accounts.status === 'loading'));
  return {
    loading,
    /** The server has Instagram app credentials (the integration can be used at all). */
    enabled,
    error: status.error ?? accounts.error,
    connections: live,
    primary: live[0] as InstagramConnection | undefined,
    refetch: () => {
      status.refetch();
      accounts.refetch();
    },
  };
}

/** Latest value of one media insight (null = Instagram did not return it). */
export function mediaMetric(media: InstagramMedia, metric: string): number | null {
  const found = media.insights.find((m) => m.metric === metric);
  if (found && found.value !== null) return found.value;
  if (metric === 'likes') return media.likeCount;
  if (metric === 'comments') return media.commentsCount;
  return null;
}

export function isReel(media: InstagramMedia) {
  return media.mediaProductType === 'REELS' || media.mediaType === 'VIDEO';
}

export function mediaKindLabel(media: InstagramMedia): string {
  if (media.mediaProductType === 'REELS') return 'Reel';
  if (media.mediaType === 'CAROUSEL_ALBUM') return 'Carousel';
  if (media.mediaType === 'VIDEO') return 'Video';
  return 'Photo';
}

/** Colourful page banner in Instagram's colours (white text on a dark wash, so it reads the same in light and dark). */
export function LiveHero({ icon, eyebrow, title, description, actions, children }: {
  icon: string;
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <section
      className="relative overflow-hidden rounded-2xl text-white shadow-card"
      style={{
        background:
          'linear-gradient(rgba(14,17,34,0.6), rgba(14,17,34,0.6)), linear-gradient(115deg, #f58529 0%, #dd2a7b 38%, #8134af 72%, #515bd4 100%)',
      }}
    >
      <div aria-hidden className="pointer-events-none absolute inset-0">
        <div className="absolute -top-24 -left-10 h-60 w-60 rounded-[9999px] bg-[#feda75] opacity-[0.12] blur-3xl" />
        <div className="absolute -bottom-32 left-1/3 h-64 w-80 rounded-[9999px] bg-[#ff6fa8] opacity-[0.10] blur-3xl" />
        <div
          className="absolute inset-0 opacity-[0.12]"
          style={{ backgroundImage: 'radial-gradient(rgba(255,255,255,0.9) 1px, transparent 1px)', backgroundSize: '18px 18px', maskImage: 'linear-gradient(90deg, transparent 40%, #000 100%)' }}
        />
        <Icon name={icon} className="absolute -right-4 -bottom-8 text-[10rem] opacity-[0.10]" />
      </div>
      <div className="relative p-5 md:p-7 flex flex-col md:flex-row md:items-center gap-4">
        <span className="self-start w-12 h-12 rounded-2xl bg-white/15 border border-white/25 flex items-center justify-center shrink-0 backdrop-blur-sm">
          <Icon name={icon} className="text-[1.6rem]" />
        </span>
        <div className="min-w-0 flex-1">
          {eyebrow && <p className="text-[0.75rem] font-semibold uppercase tracking-wider text-white/75 flex items-center gap-1.5">{eyebrow}</p>}
          <h1 className="font-heading text-[1.6rem] leading-tight font-extrabold tracking-tight drop-shadow-sm">{title}</h1>
          {description && <p className="mt-1 text-body-sm text-white/85 max-w-2xl">{description}</p>}
          {children}
        </div>
        {actions && <div className="flex flex-wrap gap-2 shrink-0">{actions}</div>}
      </div>
    </section>
  );
}

/** "Live from Instagram" pill used inside LiveHero. */
export function LivePill() {
  const t = useT();
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 border border-white/25 px-2 py-0.5 normal-case tracking-normal">
      <span className="w-1.5 h-1.5 rounded-full bg-[#4ade80] animate-pulse" />
      {t('Live from Instagram')}
    </span>
  );
}

/** Polished empty state used when a page has nothing live to show yet. */
export function LiveEmpty({ icon = 'cloud_off', title, description, action, className }: {
  icon?: string;
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('relative overflow-hidden flex flex-col items-center justify-center text-center py-12 px-6 bg-surface-card border border-border-strong rounded-xl shadow-card', className)}>
      <div aria-hidden className="pointer-events-none absolute -top-16 left-1/2 -translate-x-1/2 h-40 w-72 rounded-[9999px] ig-gradient opacity-[0.12] blur-3xl" />
      <span className="relative ig-gradient rounded-2xl p-[2px] mb-4">
        <span className="w-14 h-14 rounded-[14px] bg-surface-card flex items-center justify-center">
          <Icon name={icon} className="text-[1.75rem] text-text-primary" />
        </span>
      </span>
      <h3 className="relative font-heading text-[1.0625rem] font-semibold text-text-primary">{title}</h3>
      {description && <p className="relative text-body-sm text-text-secondary mt-1 max-w-md">{description}</p>}
      {action && <div className="relative mt-5">{action}</div>}
    </div>
  );
}

/** Shown when no Instagram account is connected (or the integration is not set up on the server). */
export function LiveConnectEmpty({ enabled, what }: { enabled: boolean; what: string }) {
  const t = useT();
  return (
    <LiveEmpty
      icon="link"
      title={enabled ? t('Connect Instagram to see {what}', { what }) : t('Instagram is not set up on this server')}
      description={
        enabled
          ? t('NADIA shows only real data. Connect your Instagram Business account in Accounts and run a sync.')
          : t('An admin needs to add the Instagram app settings on the server before accounts can be connected.')
      }
      action={
        enabled ? (
          <LinkButton to="/accounts" variant="primary" size="md" icon="add_link">
            {t('Go to Accounts')}
          </LinkButton>
        ) : undefined
      }
    />
  );
}

/** One post or Reel as a card: thumbnail, kind, caption and its latest numbers. */
export function LiveMediaCard({ media, connectionId, rank }: { media: InstagramMedia; connectionId: string; rank?: number }) {
  const t = useT();
  const views = mediaMetric(media, 'views');
  const reach = mediaMetric(media, 'reach');
  const likes = mediaMetric(media, 'likes');
  const comments = mediaMetric(media, 'comments');
  const stat = (icon: string, value: number | null, label: string) => (
    <span className="inline-flex items-center gap-1" title={label}>
      <Icon name={icon} className="text-[0.9rem] text-text-tertiary" />
      <span className="tnum font-semibold text-text-primary">{value === null ? '–' : formatCompact(value)}</span>
    </span>
  );
  return (
    <article className="group bg-surface-card border border-border-strong rounded-xl shadow-card overflow-hidden flex flex-col">
      <Link to={`/content/${encodeURIComponent(media.id)}?account=${encodeURIComponent(connectionId)}`} className="relative block aspect-square bg-surface-canvas overflow-hidden">
        <ImageWithFallback
          src={media.thumbnailUrl ?? media.mediaUrl ?? undefined}
          alt={media.caption ?? t('Instagram post')}
          className="w-full h-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
          fallbackIcon={isReel(media) ? 'movie' : 'image'}
        />
        <span className="absolute top-2 left-2 inline-flex items-center gap-1 rounded-full bg-black/60 text-white text-[0.6875rem] font-semibold px-2 py-0.5">
          <Icon name={isReel(media) ? 'movie' : 'photo'} className="text-[0.8rem]" />
          {t(mediaKindLabel(media))}
        </span>
        {rank !== undefined && (
          <span className="absolute top-2 right-2 ig-gradient text-white text-[0.75rem] font-bold rounded-full w-7 h-7 flex items-center justify-center shadow">
            {rank}
          </span>
        )}
      </Link>
      <div className="p-3 flex flex-col gap-2 flex-1">
        <p className="text-body-sm text-text-primary line-clamp-2 min-h-[2.5rem]">{media.caption || t('No caption')}</p>
        <div className="mt-auto flex flex-wrap gap-x-3 gap-y-1 text-[0.75rem]">
          {stat('visibility', views, t('Views'))}
          {stat('group', reach, t('People reached'))}
          {stat('favorite', likes, t('Likes'))}
          {stat('chat_bubble', comments, t('Comments'))}
        </div>
        <div className="flex items-center justify-between text-[0.6875rem] text-text-tertiary">
          <span>{media.postedAt ? new Date(media.postedAt).toLocaleDateString(undefined, { day: '2-digit', month: 'short', year: 'numeric' }) : ''}</span>
          {media.permalink && (
            <a href={media.permalink} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 text-primary font-semibold hover:underline">
              {t('Open on Instagram')}
              <Icon name="open_in_new" className="text-[0.8rem]" />
            </a>
          )}
        </div>
      </div>
    </article>
  );
}
