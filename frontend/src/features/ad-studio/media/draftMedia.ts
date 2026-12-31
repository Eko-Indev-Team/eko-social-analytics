import { apiAssetUrl } from '@/features/ads-reports/reportFormat';
import type { AdFormat, CarouselCard, Draft, StudioMedia, StudioOptions } from '@/types/adStudio';
import type { MockAd } from './PhoneMockup';

/** A browser-usable URL for a stored file (object URLs in sample data, API paths otherwise). */
export function assetSrc(url: string | null | undefined): string | null {
  if (!url) return null;
  return url.startsWith('blob:') ? url : apiAssetUrl(url);
}

export interface AdView {
  position: number;
  format: AdFormat;
  headline: string;
  primaryText: string;
  ctaText: string;
  imageUrl: string | null;
  cards: CarouselCard[];
  multiShareOptimized: boolean;
  endCard: boolean;
}

/** Ad 1 (the draft's own copy) and ads 2–4, as one list. */
export function adViews(draft: Draft): AdView[] {
  const first: AdView = {
    position: 1,
    format: draft.copy.format ?? 'image',
    headline: draft.copy.headlineLine1 || draft.copy.headline,
    primaryText: draft.copy.primaryText,
    ctaText: draft.copy.ctaText,
    imageUrl: draft.hasImage ? draft.imageUrl : null,
    cards: draft.copy.cards ?? [],
    multiShareOptimized: draft.copy.multiShareOptimized ?? true,
    endCard: draft.copy.endCard ?? true,
  };
  const extras = (draft.extraAds ?? []).map<AdView>((a) => ({
    position: a.position,
    format: a.format ?? 'image',
    headline: a.headlineLine1 || a.headline,
    primaryText: a.primaryText,
    ctaText: a.ctaText,
    imageUrl: a.hasImage ? a.imageUrl : null,
    cards: a.cards ?? [],
    multiShareOptimized: a.multiShareOptimized ?? true,
    endCard: a.endCard ?? true,
  }));
  return [first, ...extras];
}

export function mediaAt(draft: Draft, position: number, slot: string): StudioMedia | undefined {
  return (draft.media ?? []).find((m) => m.position === position && m.slot === slot && m.status === 'ready');
}

export function limitsOf(options: StudioOptions) {
  const caps = options.capabilities;
  return {
    imageTypes: caps.acceptedImageTypes,
    maxImageBytes: caps.maxImageBytes,
    videoTypes: caps.acceptedVideoTypes ?? ['video/mp4', 'video/quicktime'],
    maxVideoBytes: caps.maxVideoBytes ?? 100 * 1024 * 1024,
  };
}

/** What NADIA's mock-up draws for one ad of a saved draft. */
export function mockAdFor(draft: Draft, view: AdView, pageName: string): MockAd {
  return {
    format: view.format,
    pageName,
    primaryText: view.primaryText,
    headline: view.headline,
    cta: view.ctaText,
    imageSrc: assetSrc(view.imageUrl),
    videoSrc: assetSrc(mediaAt(draft, view.position, 'video')?.url),
    posterSrc: assetSrc(mediaAt(draft, view.position, 'thumbnail')?.url),
    cards: view.cards.map((c) => ({ key: c.key, headline: c.headline, description: c.description, src: assetSrc(mediaAt(draft, view.position, `card-${c.key}`)?.url) })),
  };
}
