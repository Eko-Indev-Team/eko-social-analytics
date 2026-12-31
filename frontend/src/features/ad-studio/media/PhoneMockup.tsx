import { useRef, useState, type ReactNode } from 'react';
import { Icon } from '@/components/ui/Icon';
import { cn } from '@/lib/format';
import { useT } from '@/i18n/I18nContext';
import type { AdFormat } from '@/types/adStudio';

export type MockPlatform = 'facebook' | 'instagram';
export type MockPlacement = 'feed' | 'story' | 'reels';

export interface MockCard {
  key: string;
  src: string | null;
  headline: string;
  description?: string;
}

export interface MockAd {
  format: AdFormat;
  pageName: string;
  primaryText: string;
  headline: string;
  cta: string;
  imageSrc?: string | null;
  videoSrc?: string | null;
  posterSrc?: string | null;
  cards?: MockCard[];
}

/** A phone body with a notch; children fill the screen. */
export function PhoneFrame({ children, label, className }: { children: ReactNode; label?: string; className?: string }) {
  return (
    <figure className={cn('flex flex-col items-center gap-2', className)}>
      <div className="relative w-[13.5rem] aspect-[9/19] rounded-[2.1rem] p-[0.45rem] bg-gradient-to-b from-slate-700 via-slate-900 to-slate-800 shadow-[0_30px_60px_-28px_rgba(2,6,23,0.85),inset_0_0_0_1px_rgba(255,255,255,0.08)] transition-transform duration-500 hover:-translate-y-1 hover:rotate-[0.4deg]">
        <div className="relative h-full w-full overflow-hidden rounded-[1.7rem] bg-white text-slate-900">
          <div className="absolute left-1/2 top-1.5 z-20 h-4 w-16 -translate-x-1/2 rounded-full bg-black" aria-hidden />
          {children}
        </div>
      </div>
      {label && <figcaption className="text-[0.75rem] font-semibold text-text-secondary">{label}</figcaption>}
    </figure>
  );
}

function Avatar({ platform }: { platform: MockPlatform }) {
  return (
    <span className={cn('h-7 w-7 shrink-0 rounded-full p-[2px]', platform === 'instagram' ? 'bg-gradient-to-tr from-amber-400 via-rose-500 to-purple-600' : 'bg-[#1877F2]')}>
      <span className="grid h-full w-full place-items-center rounded-full bg-white text-[0.625rem] font-bold text-slate-800">E</span>
    </span>
  );
}

/** The ad's media: picture, video (with its poster, muted, tap to play) or a swipeable carousel. */
function Media({ ad, tall, onCard }: { ad: MockAd; tall?: boolean; onCard?: (i: number) => void }) {
  const t = useT();
  const strip = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState(0);
  if (ad.format === 'carousel') {
    const cards = ad.cards ?? [];
    return (
      <div className="relative">
        <div
          ref={strip}
          className="flex gap-1.5 overflow-x-auto snap-x snap-mandatory px-2 [scrollbar-width:none]"
          onScroll={(e) => {
            const el = e.currentTarget;
            const i = Math.round(el.scrollLeft / Math.max(1, el.clientWidth * 0.78));
            if (i !== at) {
              setAt(i);
              onCard?.(i);
            }
          }}
          data-testid="mockup-carousel"
        >
          {cards.map((c, i) => (
            <div key={c.key} className={cn('snap-start shrink-0 w-[78%] overflow-hidden rounded-lg border border-slate-200 bg-white', tall && 'w-[86%]')}>
              <div className="aspect-square bg-gradient-to-br from-slate-100 to-slate-200">
                {c.src ? <img src={c.src} alt="" className="h-full w-full object-cover" /> : <span className="grid h-full place-items-center text-[0.625rem] text-slate-400">{t('Card {n}', { n: i + 1 })}</span>}
              </div>
              <div className="flex items-center justify-between gap-1 p-1.5">
                <div className="min-w-0">
                  <p className="truncate text-[0.625rem] font-bold">{c.headline || t('Headline')}</p>
                  {c.description && <p className="truncate text-[0.5625rem] text-slate-500">{c.description}</p>}
                </div>
                <span className="shrink-0 rounded bg-slate-200 px-1.5 py-0.5 text-[0.5rem] font-semibold">{ad.cta}</span>
              </div>
            </div>
          ))}
        </div>
        {cards.length > 1 && (
          <div className="mt-1 flex justify-center gap-1" aria-hidden>
            {cards.map((c, i) => (
              <span key={c.key} className={cn('h-1 rounded-full transition-all', i === at ? 'w-3 bg-sky-500' : 'w-1 bg-slate-300')} />
            ))}
          </div>
        )}
      </div>
    );
  }
  const box = cn('relative w-full overflow-hidden bg-slate-900', tall ? 'h-full' : 'aspect-[4/5]');
  if (ad.format === 'video')
    return (
      <div className={box}>
        {ad.videoSrc ? (
          <video src={ad.videoSrc} poster={ad.posterSrc ?? undefined} muted loop playsInline className="h-full w-full object-cover" onClick={(e) => (e.currentTarget.paused ? void e.currentTarget.play().catch(() => undefined) : e.currentTarget.pause())} />
        ) : ad.posterSrc ? (
          <img src={ad.posterSrc} alt="" className="h-full w-full object-cover" />
        ) : (
          <div className="h-full w-full bg-gradient-to-br from-fuchsia-500/60 via-purple-700 to-slate-900" />
        )}
        <span className="pointer-events-none absolute left-1/2 top-1/2 grid h-9 w-9 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full bg-black/45 text-white backdrop-blur">
          <Icon name="play_arrow" />
        </span>
        <span className="pointer-events-none absolute bottom-1.5 right-1.5 rounded bg-black/55 px-1 text-[0.5rem] text-white">
          <Icon name="volume_off" className="text-[0.625rem] align-middle" />
        </span>
      </div>
    );
  return <div className={box}>{ad.imageSrc ? <img src={ad.imageSrc} alt="" className="h-full w-full object-cover" /> : <div className="h-full w-full bg-gradient-to-br from-sky-300 via-indigo-400 to-slate-700" />}</div>;
}

/** NADIA's own drawing of the ad in a Meta placement. Not Meta's rendering; the caller labels it so. */
export function AdMockup({ ad, platform, placement }: { ad: MockAd; platform: MockPlatform; placement: MockPlacement }) {
  const t = useT();
  const fb = platform === 'facebook';
  if (placement !== 'feed') {
    // Stories and Reels: full-screen media, text over it, CTA at the bottom.
    return (
      <div className="absolute inset-0 bg-black text-white">
        <div className="absolute inset-0 flex items-center">{ad.format === 'carousel' ? <div className="w-full"><Media ad={ad} tall /></div> : <Media ad={ad} tall />}</div>
        <div className="absolute inset-x-0 top-0 z-10 bg-gradient-to-b from-black/60 to-transparent px-2.5 pb-4 pt-6">
          {placement === 'story' && <div className="mb-1.5 h-0.5 rounded-full bg-white/30"><div className="h-full w-1/3 rounded-full bg-white" /></div>}
          <div className="flex items-center gap-1.5">
            <Avatar platform={platform} />
            <span className="text-[0.625rem] font-semibold">{ad.pageName}</span>
            <span className="text-[0.5625rem] text-white/70">{t('Sponsored')}</span>
          </div>
        </div>
        {placement === 'reels' && (
          <div className="absolute bottom-16 right-1.5 z-10 flex flex-col items-center gap-2.5 text-white/90" aria-hidden>
            <Icon name="favorite" className="text-[1rem]" />
            <Icon name="chat_bubble" className="text-[1rem]" />
            <Icon name="send" className="text-[1rem]" />
          </div>
        )}
        <div className="absolute inset-x-0 bottom-0 z-10 bg-gradient-to-t from-black/75 to-transparent px-2.5 pb-3 pt-6">
          <p className="line-clamp-2 text-[0.625rem] leading-snug">{ad.primaryText}</p>
          <span className="mt-1.5 flex items-center justify-center gap-1 rounded-full bg-white py-1 text-[0.625rem] font-bold text-slate-900">
            {placement === 'story' && <Icon name="keyboard_arrow_up" className="text-[0.75rem]" />}
            {ad.cta}
          </span>
        </div>
      </div>
    );
  }
  return (
    <div className="absolute inset-0 overflow-y-auto pt-6 [scrollbar-width:none]">
      <div className={cn('flex items-center justify-between px-2.5 py-1 text-[0.75rem] font-bold', fb ? 'text-[#1877F2]' : 'italic')}>
        {fb ? 'facebook' : 'Instagram'}
        <Icon name={fb ? 'search' : 'favorite_border'} className="text-[0.875rem] text-slate-700" />
      </div>
      <div className="flex items-center gap-1.5 px-2.5 py-1.5">
        <Avatar platform={platform} />
        <div className="min-w-0 leading-tight">
          <p className="truncate text-[0.625rem] font-bold">{ad.pageName}</p>
          <p className="text-[0.5rem] text-slate-500">{t('Sponsored')}</p>
        </div>
        <Icon name="more_horiz" className="ml-auto text-[0.875rem] text-slate-500" />
      </div>
      {fb && <p className="line-clamp-3 px-2.5 pb-1.5 text-[0.625rem] leading-snug">{ad.primaryText}</p>}
      <Media ad={ad} />
      {ad.format !== 'carousel' && (
        <div className={cn('flex items-center justify-between gap-2 px-2.5 py-1.5', fb ? 'bg-slate-100' : 'border-b border-slate-100')}>
          <p className="min-w-0 truncate text-[0.625rem] font-bold">{fb ? ad.headline : ad.cta}</p>
          <span className={cn('shrink-0 rounded px-1.5 py-0.5 text-[0.5625rem] font-semibold', fb ? 'bg-slate-300' : 'text-sky-600')}>{fb ? ad.cta : <Icon name="chevron_right" className="text-[0.75rem]" />}</span>
        </div>
      )}
      {!fb && (
        <>
          <div className="flex gap-2.5 px-2.5 py-1.5 text-slate-800" aria-hidden>
            <Icon name="favorite_border" className="text-[0.875rem]" />
            <Icon name="chat_bubble_outline" className="text-[0.875rem]" />
            <Icon name="send" className="text-[0.875rem]" />
          </div>
          <p className="line-clamp-3 px-2.5 text-[0.625rem] leading-snug">
            <b>{ad.pageName}</b> {ad.primaryText}
          </p>
        </>
      )}
      {fb && (
        <div className="flex justify-around border-t border-slate-100 py-1.5 text-[0.5625rem] text-slate-500" aria-hidden>
          <span>👍 {t('Like')}</span>
          <span>💬 {t('Comment')}</span>
          <span>↗ {t('Share')}</span>
        </div>
      )}
    </div>
  );
}

export const MOCK_PLACEMENTS: { platform: MockPlatform; placement: MockPlacement; label: string }[] = [
  { platform: 'facebook', placement: 'feed', label: 'Facebook Feed' },
  { platform: 'facebook', placement: 'story', label: 'Facebook Stories' },
  { platform: 'facebook', placement: 'reels', label: 'Facebook Reels' },
  { platform: 'instagram', placement: 'feed', label: 'Instagram Feed' },
  { platform: 'instagram', placement: 'story', label: 'Instagram Stories' },
  { platform: 'instagram', placement: 'reels', label: 'Instagram Reels' },
];

/** All placements side by side (scrolls sideways on small screens). */
export function MockupGallery({ ad, platforms }: { ad: MockAd; platforms: MockPlatform[] }) {
  const t = useT();
  const shown = MOCK_PLACEMENTS.filter((p) => platforms.includes(p.platform));
  return (
    <div className="space-y-2" data-testid="placement-gallery">
      <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[0.75rem] font-semibold text-amber-300">
        <Icon name="draw" className="text-[0.875rem]" />
        {t('Not a Meta preview')}
      </span>
      <div className="flex gap-4 overflow-x-auto pb-3 snap-x">
        {shown.map((p) => (
          <PhoneFrame key={`${p.platform}-${p.placement}`} label={p.label} className="snap-start shrink-0">
            <AdMockup ad={ad} platform={p.platform} placement={p.placement} />
          </PhoneFrame>
        ))}
      </div>
      <p className="text-[0.6875rem] text-text-tertiary">{t('NADIA’s own drawing. Meta may crop, trim or reorder it. Use “Preview on Meta” to see Meta’s own rendering.')}</p>
    </div>
  );
}
