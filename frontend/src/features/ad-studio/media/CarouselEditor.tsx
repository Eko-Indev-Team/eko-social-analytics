import { useState } from 'react';
import { Button } from '@/components/ui/Button';
import { TextInput, Toggle } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { cn } from '@/lib/format';
import { useT } from '@/i18n/I18nContext';
import { MediaDrop } from './MediaDrop';

export const MIN_CARDS = 2;
export const MAX_CARDS = 10;
/** Meta: more than 5 cards needs "Let Meta order the cards" (multi_share_optimized). */
export const MAX_CARDS_UNOPTIMIZED = 5;
export const CARD_HEADLINE_MAX = 120;
export const CARD_DESCRIPTION_MAX = 200;

export interface EditorCard {
  key: string;
  headline: string;
  description: string;
  link: string;
  imageSrc: string | null;
  videoSrc?: string | null;
}

/** A new card id (4–12 lowercase letters / digits, what the server accepts). */
export function newCardKey(): string {
  return Math.random().toString(36).slice(2, 10).padEnd(6, '0');
}

export function blankCard(): EditorCard {
  return { key: newCardKey(), headline: '', description: '', link: '', imageSrc: null, videoSrc: null };
}

export function move<T>(list: T[], from: number, to: number): T[] {
  if (to < 0 || to >= list.length || from === to) return list;
  const next = [...list];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

/**
 * Carousel: 2–10 cards, each with a picture (and, on Facebook-only ads, an optional video), a headline, a description and
 * an optional link (empty = the ad's link). Cards can be reordered by dragging or with the arrow buttons.
 */
export function CarouselEditor({
  cards,
  onChange,
  onCardImage,
  onCardVideo,
  onRemoveCardVideo,
  allowVideo,
  multiShareOptimized,
  endCard,
  onOptions,
  limits,
  busyKey,
  disabled,
}: {
  cards: EditorCard[];
  onChange: (cards: EditorCard[]) => void;
  onCardImage: (key: string, file: File) => void;
  onCardVideo?: (key: string, file: File) => void;
  onRemoveCardVideo?: (key: string) => void;
  allowVideo: boolean;
  multiShareOptimized: boolean;
  endCard: boolean;
  onOptions: (o: { multiShareOptimized: boolean; endCard: boolean }) => void;
  limits: { imageTypes: string[]; maxImageBytes: number; videoTypes: string[]; maxVideoBytes: number };
  busyKey?: string | null;
  disabled?: boolean;
}) {
  const t = useT();
  const [dragging, setDragging] = useState<number | null>(null);
  const [overIndex, setOverIndex] = useState<number | null>(null);
  const edit = (i: number, patch: Partial<EditorCard>) => onChange(cards.map((c, j) => (j === i ? { ...c, ...patch } : c)));
  const tooManyUnordered = cards.length > MAX_CARDS_UNOPTIMIZED && !multiShareOptimized;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-body-sm text-text-secondary">
          {t('{n} of {max} cards', { n: cards.length, max: MAX_CARDS })}
          <span className="ml-2 inline-flex gap-0.5 align-middle" aria-hidden>
            {Array.from({ length: MAX_CARDS }, (_, i) => (
              <span key={i} className={cn('h-1.5 w-3 rounded-full transition-colors', i < cards.length ? 'bg-gradient-to-r from-amber-300 to-rose-500' : 'bg-border-strong')} />
            ))}
          </span>
        </p>
        <Button size="xs" icon="add" disabled={disabled || cards.length >= MAX_CARDS} onClick={() => onChange([...cards, blankCard()])}>
          {t('Add card')}
        </Button>
      </div>

      <ol className="flex gap-3 overflow-x-auto pb-2 snap-x snap-mandatory" aria-label={t('Carousel cards')}>
        {cards.map((card, i) => (
          <li
            key={card.key}
            draggable={!disabled}
            onDragStart={() => setDragging(i)}
            onDragOver={(e) => {
              e.preventDefault();
              setOverIndex(i);
            }}
            onDragEnd={() => {
              setDragging(null);
              setOverIndex(null);
            }}
            onDrop={(e) => {
              e.preventDefault();
              if (dragging !== null && e.dataTransfer.files.length === 0) onChange(move(cards, dragging, i));
              setDragging(null);
              setOverIndex(null);
            }}
            className={cn(
              'snap-start shrink-0 w-60 rounded-2xl border bg-surface-card p-3 space-y-2.5 transition-all duration-300',
              'shadow-[0_14px_30px_-20px_rgba(15,23,42,0.55)] hover:-translate-y-0.5',
              dragging === i ? 'opacity-50 scale-95' : '',
              overIndex === i && dragging !== null && dragging !== i ? 'border-amber-400 ring-2 ring-amber-400/40' : 'border-border-strong',
            )}
            data-testid="carousel-card"
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[0.75rem] font-semibold text-text-secondary">
                <Icon name="drag_indicator" className="text-text-tertiary cursor-grab" />
                <span className="h-5 min-w-5 px-1 rounded-full bg-gradient-to-br from-amber-300 to-rose-500 text-white text-[0.6875rem] grid place-items-center">{i + 1}</span>
                {t('Card {n}', { n: i + 1 })}
              </span>
              <span className="flex">
                <button type="button" className="h-7 w-7 grid place-items-center rounded-full hover:bg-slate-800 text-text-tertiary disabled:opacity-30" disabled={disabled || i === 0}
                  onClick={() => onChange(move(cards, i, i - 1))} aria-label={t('Move card {n} left', { n: i + 1 })}>
                  <Icon name="chevron_left" />
                </button>
                <button type="button" className="h-7 w-7 grid place-items-center rounded-full hover:bg-slate-800 text-text-tertiary disabled:opacity-30" disabled={disabled || i === cards.length - 1}
                  onClick={() => onChange(move(cards, i, i + 1))} aria-label={t('Move card {n} right', { n: i + 1 })}>
                  <Icon name="chevron_right" />
                </button>
                <button type="button" className="h-7 w-7 grid place-items-center rounded-full hover:bg-rose-900/40 text-text-tertiary hover:text-rose-300 disabled:opacity-30"
                  disabled={disabled || cards.length <= MIN_CARDS} onClick={() => onChange(cards.filter((_, j) => j !== i))} aria-label={t('Remove card {n}', { n: i + 1 })}>
                  <Icon name="close" />
                </button>
              </span>
            </div>
            <MediaDrop
              kind="image"
              compact
              label={t('Card picture')}
              accept={limits.imageTypes}
              maxBytes={limits.maxImageBytes}
              src={card.imageSrc}
              progress={busyKey === card.key ? 0.5 : null}
              disabled={disabled}
              onFile={(f) => onCardImage(card.key, f)}
            />
            <TextInput
              value={card.headline}
              maxLength={CARD_HEADLINE_MAX}
              placeholder={t('Headline')}
              aria-label={t('Card {n} headline', { n: i + 1 })}
              invalid={!card.headline.trim()}
              disabled={disabled}
              onChange={(e) => edit(i, { headline: e.target.value })}
            />
            <TextInput
              value={card.description}
              maxLength={CARD_DESCRIPTION_MAX}
              placeholder={t('Description (optional)')}
              aria-label={t('Card {n} description', { n: i + 1 })}
              disabled={disabled}
              onChange={(e) => edit(i, { description: e.target.value })}
            />
            <TextInput
              value={card.link}
              placeholder={t('Link (optional: the ad link)')}
              aria-label={t('Card {n} link', { n: i + 1 })}
              disabled={disabled}
              onChange={(e) => edit(i, { link: e.target.value })}
            />
            {allowVideo && onCardVideo && (
              card.videoSrc ? (
                <div className="flex items-center justify-between rounded-lg bg-fuchsia-500/10 px-2 py-1 text-[0.75rem] text-fuchsia-300">
                  <span className="inline-flex items-center gap-1"><Icon name="movie" /> {t('Card video added')}</span>
                  {onRemoveCardVideo && (
                    <button type="button" className="underline" onClick={() => onRemoveCardVideo(card.key)} disabled={disabled}>{t('Remove')}</button>
                  )}
                </div>
              ) : (
                <label className="block text-[0.75rem] text-text-tertiary cursor-pointer hover:text-text-primary">
                  <Icon name="movie" className="align-middle" /> {t('Add a video (Facebook only)')}
                  <input type="file" className="sr-only" accept={limits.videoTypes.join(',')} disabled={disabled}
                    onChange={(e) => e.target.files?.[0] && e.target.files[0].size <= limits.maxVideoBytes && onCardVideo(card.key, e.target.files[0])} />
                </label>
              )
            )}
          </li>
        ))}
      </ol>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-xl border border-border-strong bg-surface-card-subtle p-3">
          <Toggle
            checked={multiShareOptimized}
            disabled={disabled}
            onChange={(v) => onOptions({ multiShareOptimized: v, endCard })}
            label={t('Let Meta order the cards')}
            description={t('Meta shows the best-performing cards first. Needed for more than 5 cards.')}
          />
        </div>
        <div className="rounded-xl border border-border-strong bg-surface-card-subtle p-3">
          <Toggle
            checked={endCard}
            disabled={disabled}
            onChange={(v) => onOptions({ multiShareOptimized, endCard: v })}
            label={t('End card with your Page')}
            description={t('A last card with your Page picture and link.')}
          />
        </div>
      </div>
      {tooManyUnordered && (
        <p className="text-[0.75rem] text-error" role="alert">
          {t('More than 5 cards needs “Let Meta order the cards”.')}
        </p>
      )}
      <p className="text-[0.6875rem] text-text-tertiary">{t('Instagram shows only the first 5 cards.')}</p>
    </div>
  );
}
