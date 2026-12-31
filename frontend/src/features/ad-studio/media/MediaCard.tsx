import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Icon } from '@/components/ui/Icon';
import { useToast } from '@/components/ui/Toast';
import { invalidateQueries } from '@/hooks/useQuery';
import { useMutation } from '@/hooks/useMutation';
import { cn } from '@/lib/format';
import { useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { AdFormat, Draft, StudioOptions } from '@/types/adStudio';
import { CarouselEditor, MAX_CARDS_UNOPTIMIZED, MIN_CARDS, blankCard, type EditorCard } from './CarouselEditor';
import { adViews, assetSrc, limitsOf, mediaAt } from './draftMedia';
import { FormatPicker } from './FormatPicker';
import { VideoEditor } from './VideoEditor';

/** Ad N picker (only when the draft has several ads). */
export function AdTabs({ count, value, onChange, formats }: { count: number; value: number; onChange: (p: number) => void; formats: AdFormat[] }) {
  const t = useT();
  if (count < 2) return null;
  const icon: Record<AdFormat, string> = { image: 'image', video: 'movie', carousel: 'view_carousel' };
  return (
    <div role="tablist" aria-label={t('Ads')} className="inline-flex rounded-full bg-surface-card-subtle p-1 gap-1">
      {Array.from({ length: count }, (_, i) => i + 1).map((p) => (
        <button
          key={p}
          type="button"
          role="tab"
          aria-selected={value === p}
          onClick={() => onChange(p)}
          className={cn(
            'inline-flex items-center gap-1 rounded-full px-3 py-1 text-[0.75rem] font-semibold transition-all',
            value === p ? 'bg-gradient-to-r from-sky-500 to-fuchsia-500 text-white shadow' : 'text-text-secondary hover:text-text-primary',
          )}
        >
          <Icon name={icon[formats[p - 1] ?? 'image']} className="text-[0.875rem]" />
          {t('Ad {n}', { n: p })}
        </button>
      ))}
    </div>
  );
}

/**
 * The draft's media: format per ad (single image / single video / carousel), the video with its thumbnail, or the
 * carousel cards. Ad 1's single picture is the `picture` card passed in; ads 2–4 keep theirs in "Ads in this ad set".
 */
export function MediaCard({ draft, options, picture }: { draft: Draft; options: StudioOptions; picture: ReactNode }) {
  const t = useT();
  const toast = useToast();
  const { can } = useAuth();
  const views = adViews(draft);
  const [position, setPosition] = useState(1);
  const view = views.find((v) => v.position === position) ?? views[0];
  const canEdit = can('write') && draft.mode === 'dry_run' && !draft.workspaceDemo;
  const limits = limitsOf(options);
  const [format, setFormatLocal] = useState<AdFormat>(view.format);
  const serverCards = useMemo(
    () => view.cards.map<EditorCard>((c) => ({ key: c.key, headline: c.headline, description: c.description, link: c.link ?? '', imageSrc: assetSrc(mediaAt(draft, view.position, `card-${c.key}`)?.url), videoSrc: assetSrc(mediaAt(draft, view.position, `card-${c.key}-video`)?.url) })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [JSON.stringify([view.position, view.cards, draft.media])],
  );
  const [cards, setCards] = useState<EditorCard[]>(serverCards);
  const [flags, setFlags] = useState({ multiShareOptimized: view.multiShareOptimized, endCard: view.endCard });
  const [progress, setProgress] = useState<number | null>(null);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  useEffect(() => {
    setFormatLocal(view.format);
    setCards(serverCards.length ? serverCards : [blankCard(), blankCard()]);
    setFlags({ multiShareOptimized: view.multiShareOptimized, endCard: view.endCard });
  }, [view.position, view.format, view.multiShareOptimized, view.endCard, serverCards]);

  const fail = (title: string) => (e: Error) => toast({ tone: 'error', title, description: e.message });
  const saveFormat = useMutation(adStudioService.setFormat, { invalidate: ['ads:studio:'], onError: fail(t('Could not change the format')) });
  const putImage = useMutation(adStudioService.uploadMediaImage, { invalidate: ['ads:studio:'], onError: fail(t('The picture was not uploaded')) });
  const del = useMutation(adStudioService.deleteMedia, { invalidate: ['ads:studio:'], onError: fail(t('Could not remove it')) });

  const cardInput = (list: EditorCard[]) => list.map((c) => ({ key: c.key, headline: c.headline.trim(), description: c.description.trim(), link: c.link.trim() || null }));
  const cardsDirty = JSON.stringify(cardInput(cards)) !== JSON.stringify(cardInput(serverCards)) || flags.multiShareOptimized !== view.multiShareOptimized || flags.endCard !== view.endCard || view.format !== 'carousel';
  const cardsInvalid = cards.length < MIN_CARDS || cards.some((c) => !c.headline.trim()) || (cards.length > MAX_CARDS_UNOPTIMIZED && !flags.multiShareOptimized);

  const saveCards = async () => {
    if (cardsInvalid) {
      toast({ tone: 'error', title: t('Every card needs a headline.') });
      return undefined;
    }
    return saveFormat.mutate(draft.id, { position, format: 'carousel', cards: cardInput(cards), ...flags });
  };

  const pick = (f: AdFormat) => {
    setFormatLocal(f);
    if (f !== 'carousel' && f !== view.format) void saveFormat.mutate(draft.id, { position, format: f });
  };

  const uploadVideo = async (slot: string, file: File) => {
    setVideoError(null);
    setProgress(0);
    try {
      await adStudioService.uploadVideo(draft.id, position, slot, file, setProgress);
      invalidateQueries('ads:studio:');
    } catch (e) {
      setVideoError((e as Error).message);
    } finally {
      setProgress(null);
    }
  };

  const cardImage = async (key: string, file: File) => {
    if (cardsDirty && !(await saveCards())) return;
    setBusyKey(key);
    await putImage.mutate(draft.id, position, `card-${key}`, file, file.type);
    setBusyKey(null);
  };

  const missing = (draft.mediaMissing ?? []).filter((m) => views.length < 2 || m.startsWith(`Ad ${position}`));
  const video = mediaAt(draft, position, 'video');
  const thumb = mediaAt(draft, position, 'thumbnail');
  return (
    <Card className="p-5 space-y-4 overflow-hidden relative" data-testid="media-card">
      <div className="pointer-events-none absolute -right-16 -top-16 h-40 w-40 rounded-full bg-gradient-to-br from-fuchsia-500/20 via-sky-500/10 to-transparent blur-2xl" aria-hidden />
      <CardHeader
        title={t('Media')}
        subtitle={t('Single image, single video or a carousel of 2 to 10 cards, for each ad.')}
        titleAddon={missing.length === 0 ? <Badge tone="active" icon="check_circle">{t('Ready')}</Badge> : <Badge tone="amber" icon="pending">{t('{n} to do', { n: missing.length })}</Badge>}
      />
      <AdTabs count={views.length} value={position} onChange={setPosition} formats={views.map((v) => v.format)} />
      <FormatPicker value={format} onChange={pick} disabled={!canEdit || saveFormat.isPending} />

      <div key={`${position}-${format}`} className="nadia-rise">
        {format === 'image' &&
          (position === 1 ? picture : <p className="text-body-sm text-text-secondary">{t('This ad’s picture is set in “Ads in this ad set”.')}</p>)}
        {format === 'video' && (
          <VideoEditor
            videoSrc={assetSrc(video?.url)}
            thumbnailSrc={assetSrc(thumb?.url)}
            progress={progress}
            error={videoError}
            limits={limits}
            disabled={!canEdit || view.format !== 'video'}
            onVideo={(f) => void uploadVideo('video', f)}
            onRemoveVideo={video && canEdit ? () => void del.mutate(draft.id, video.id) : undefined}
            onThumbnail={(blob, type) => void putImage.mutate(draft.id, position, 'thumbnail', blob, type)}
            onRemoveThumbnail={thumb && canEdit ? () => void del.mutate(draft.id, thumb.id) : undefined}
          />
        )}
        {format === 'carousel' && (
          <div className="space-y-3">
            <CarouselEditor
              cards={cards}
              onChange={setCards}
              onCardImage={(k, f) => void cardImage(k, f)}
              onCardVideo={(k, f) => void (async () => {
                if (cardsDirty && !(await saveCards())) return;
                await uploadVideo(`card-${k}-video`, f);
              })()}
              onRemoveCardVideo={(k) => {
                const m = mediaAt(draft, position, `card-${k}-video`);
                if (m) void del.mutate(draft.id, m.id);
              }}
              allowVideo={draft.platform === 'facebook'}
              multiShareOptimized={flags.multiShareOptimized}
              endCard={flags.endCard}
              onOptions={setFlags}
              limits={limits}
              busyKey={busyKey}
              disabled={!canEdit}
            />
            {canEdit && (
              <div className="flex justify-end">
                <Button variant="primary" size="sm" icon="save" loading={saveFormat.isPending} disabled={!cardsDirty || cardsInvalid} onClick={() => void saveCards()}>
                  {t('Save cards')}
                </Button>
              </div>
            )}
          </div>
        )}
      </div>

      {format !== 'image' && missing.length > 0 && (
        <ul className="space-y-1 rounded-xl bg-amber-500/10 p-3">
          {missing.map((m) => (
            <li key={m} className="flex gap-2 text-[0.75rem] text-amber-200">
              <Icon name="radio_button_unchecked" className="text-[0.875rem] mt-0.5" />
              {m}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
