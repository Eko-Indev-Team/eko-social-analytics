import { useEffect, useMemo } from 'react';
import { CarouselEditor, MAX_CARDS_UNOPTIMIZED, blankCard, type EditorCard } from '@/features/ad-studio/media/CarouselEditor';
import { limitsOf } from '@/features/ad-studio/media/draftMedia';
import { FormatPicker } from '@/features/ad-studio/media/FormatPicker';
import { AdMockup, PhoneFrame, type MockPlatform } from '@/features/ad-studio/media/PhoneMockup';
import { VideoEditor } from '@/features/ad-studio/media/VideoEditor';
import { Notice } from '@/components/ui/Misc';
import { msg, useT } from '@/i18n/I18nContext';
import type { AdFormat, StudioOptions } from '@/types/adStudio';
import { PictureStep } from './PictureStep';

/** What the wizard holds until the draft is saved; the files are uploaded to the draft right after it is created. */
export interface WizardMedia {
  format: AdFormat;
  picture: File | null;
  video: File | null;
  thumbnail: { blob: Blob; type: string } | null;
  cards: (EditorCard & { file: File | null })[];
  multiShareOptimized: boolean;
  endCard: boolean;
}

export function emptyWizardMedia(): WizardMedia {
  return { format: 'image', picture: null, video: null, thumbnail: null, cards: [], multiShareOptimized: true, endCard: true };
}

/** What is still missing before the ad can be published (empty = ready). Saving a draft works without media. */
export function wizardMediaProblems(m: WizardMedia): string[] {
  if (m.format === 'image') return m.picture ? [] : [msg('Add a picture first.')];
  if (m.format === 'video') return [!m.video && msg('Add a video first.'), !m.thumbnail && msg('Choose a thumbnail for the video.')].filter(Boolean) as string[];
  const out: string[] = [];
  if (m.cards.length < 2) out.push(msg('A carousel needs 2 to 10 cards.'));
  if (m.cards.some((c) => !c.file)) out.push(msg('Every card needs a picture.'));
  return out;
}

/** Problems that block even saving the draft (a carousel card without a headline cannot be stored). */
export function wizardMediaInvalid(m: WizardMedia): string | null {
  if (m.format !== 'carousel') return null;
  if (m.cards.length < 2) return msg('A carousel needs 2 to 10 cards.');
  if (m.cards.some((c) => !c.headline.trim())) return msg('Every card needs a headline.');
  if (m.cards.length > MAX_CARDS_UNOPTIMIZED && !m.multiShareOptimized) return msg('More than 5 cards needs “Let Meta order the cards”.');
  return null;
}

function useObjectUrl(blob: Blob | null): string | null {
  const url = useMemo(() => (blob && typeof URL.createObjectURL === 'function' ? URL.createObjectURL(blob) : null), [blob]);
  useEffect(() => () => void (url && URL.revokeObjectURL?.(url)), [url]);
  return url;
}

/** Step "Media": the format, then the picture, the video and its thumbnail, or the carousel cards, with a live phone preview. */
export function MediaStep({
  options,
  value,
  onChange,
  platform,
  preview,
}: {
  options: StudioOptions;
  value: WizardMedia;
  onChange: (m: WizardMedia) => void;
  platform: 'facebook' | 'instagram' | 'both';
  preview: { pageName: string; primaryText: string; headline: string; cta: string };
}) {
  const t = useT();
  const limits = limitsOf(options);
  const pictureUrl = useObjectUrl(value.picture);
  const videoUrl = useObjectUrl(value.video);
  const thumbUrl = useObjectUrl(value.thumbnail?.blob ?? null);
  const cardUrls = useMemo(() => new Map(value.cards.map((c) => [c.key, c.imageSrc])), [value.cards]);
  const set = (patch: Partial<WizardMedia>) => onChange({ ...value, ...patch });
  const pickFormat = (f: AdFormat) => set({ format: f, cards: f === 'carousel' && value.cards.length < 2 ? [...value.cards, ...[blankCard(), blankCard()].slice(value.cards.length)].map((c) => ({ ...c, file: null })) : value.cards });
  const mockPlatform: MockPlatform = platform === 'instagram' ? 'instagram' : 'facebook';
  const invalid = wizardMediaInvalid(value);

  return (
    <div className="space-y-5">
      <FormatPicker value={value.format} onChange={pickFormat} />
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_auto]">
        <div key={value.format} className="nadia-rise min-w-0">
          {value.format === 'image' && <PictureStep options={options} file={value.picture} onChange={(f) => set({ picture: f })} />}
          {value.format === 'video' && (
            <VideoEditor
              videoSrc={videoUrl}
              thumbnailSrc={thumbUrl}
              limits={limits}
              onVideo={(f) => set({ video: f })}
              onRemoveVideo={value.video ? () => set({ video: null }) : undefined}
              onThumbnail={(blob, type) => set({ thumbnail: { blob, type } })}
              onRemoveThumbnail={value.thumbnail ? () => set({ thumbnail: null }) : undefined}
            />
          )}
          {value.format === 'carousel' && (
            <CarouselEditor
              cards={value.cards}
              onChange={(cards) => set({ cards: cards.map((c) => ({ file: null, ...c })) as WizardMedia['cards'] })}
              onCardImage={(key, file) => {
                const src = typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null;
                set({ cards: value.cards.map((c) => (c.key === key ? { ...c, file, imageSrc: src } : c)) });
              }}
              allowVideo={false}
              multiShareOptimized={value.multiShareOptimized}
              endCard={value.endCard}
              onOptions={(o) => set(o)}
              limits={limits}
            />
          )}
          {invalid && value.format === 'carousel' && <p className="mt-2 text-[0.75rem] text-text-tertiary">{t(invalid)}</p>}
          {value.format !== 'image' && (
            <Notice tone="info" className="mt-4">
              {t('The files are uploaded to the draft right after it is saved. You can also change them on the draft later.')}
            </Notice>
          )}
        </div>
        <div className="hidden xl:block">
          <PhoneFrame label={t('Live preview (not a Meta preview)')}>
            <AdMockup
              platform={mockPlatform}
              placement="feed"
              ad={{
                format: value.format,
                pageName: preview.pageName,
                primaryText: preview.primaryText,
                headline: preview.headline,
                cta: preview.cta,
                imageSrc: pictureUrl,
                videoSrc: videoUrl,
                posterSrc: thumbUrl,
                cards: value.cards.map((c) => ({ key: c.key, headline: c.headline, description: c.description, src: cardUrls.get(c.key) ?? null })),
              }}
            />
          </PhoneFrame>
        </div>
      </div>
    </div>
  );
}
