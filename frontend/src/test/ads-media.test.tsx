/**
 * Ad Studio media: the format picker (single image / single video / carousel), the carousel editor (2–10 cards,
 * reorder, remove, Meta's 5-card rule), NADIA's phone mock-ups, and the wizard's media rules.
 */
import { fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { CarouselEditor, MAX_CARDS, blankCard, move, newCardKey, type EditorCard } from '@/features/ad-studio/media/CarouselEditor';
import { FormatPicker } from '@/features/ad-studio/media/FormatPicker';
import { MockupGallery } from '@/features/ad-studio/media/PhoneMockup';
import { emptyWizardMedia, wizardMediaInvalid, wizardMediaProblems } from '@/features/campaigns/new/MediaStep';
import type { AdFormat } from '@/types/adStudio';

const limits = { imageTypes: ['image/jpeg', 'image/png', 'image/webp'], maxImageBytes: 8 * 1048576, videoTypes: ['video/mp4', 'video/quicktime'], maxVideoBytes: 100 * 1048576 };
const card = (headline: string): EditorCard => ({ ...blankCard(), headline });

describe('FormatPicker', () => {
  it('shows three formats as a radio group and reports the choice', () => {
    const onChange = vi.fn();
    render(<FormatPicker value="image" onChange={onChange} />);
    const radios = screen.getAllByRole('radio');
    expect(radios.map((r) => r.textContent)).toEqual([expect.stringContaining('Single image'), expect.stringContaining('Single video'), expect.stringContaining('Carousel')]);
    expect(radios[0]).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(screen.getByRole('radio', { name: /Carousel/ }));
    expect(onChange).toHaveBeenCalledWith('carousel');
  });

  it('moves with the arrow keys, wrapping around', () => {
    function Harness() {
      const [v, setV] = useState<AdFormat>('image');
      return <FormatPicker value={v} onChange={setV} />;
    }
    render(<Harness />);
    fireEvent.keyDown(screen.getByRole('radio', { name: /Single image/ }), { key: 'ArrowRight' });
    expect(screen.getByRole('radio', { name: /Single video/ })).toHaveAttribute('aria-checked', 'true');
    fireEvent.keyDown(screen.getByRole('radio', { name: /Single video/ }), { key: 'ArrowLeft' });
    fireEvent.keyDown(screen.getByRole('radio', { name: /Single image/ }), { key: 'ArrowLeft' });
    expect(screen.getByRole('radio', { name: /Carousel/ })).toHaveAttribute('aria-checked', 'true');
  });

  it('cannot be changed while disabled', () => {
    const onChange = vi.fn();
    render(<FormatPicker value="video" onChange={onChange} disabled />);
    fireEvent.click(screen.getByRole('radio', { name: /Carousel/ }));
    expect(onChange).not.toHaveBeenCalled();
  });
});

function Editor({ initial, optimized = true, onCardImage = vi.fn() }: { initial: EditorCard[]; optimized?: boolean; onCardImage?: (k: string, f: File) => void }) {
  const [cards, setCards] = useState(initial);
  const [opts, setOpts] = useState({ multiShareOptimized: optimized, endCard: true });
  return (
    <CarouselEditor
      cards={cards}
      onChange={setCards}
      onCardImage={onCardImage}
      allowVideo={false}
      multiShareOptimized={opts.multiShareOptimized}
      endCard={opts.endCard}
      onOptions={setOpts}
      limits={limits}
    />
  );
}

const headlines = () => screen.getAllByLabelText(/Card \d+ headline/).map((el) => (el as HTMLInputElement).value);

describe('CarouselEditor', () => {
  it('adds cards up to 10 and never removes below 2', () => {
    render(<Editor initial={[card('A'), card('B')]} />);
    expect(screen.getByRole('button', { name: 'Remove card 1' })).toBeDisabled();
    const add = screen.getByRole('button', { name: /Add card/ });
    for (let i = 0; i < 12; i += 1) fireEvent.click(add);
    expect(screen.getAllByTestId('carousel-card')).toHaveLength(MAX_CARDS);
    expect(add).toBeDisabled();
    expect(screen.getByText(/10 of 10 cards/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove card 3' }));
    expect(screen.getAllByTestId('carousel-card')).toHaveLength(9);
  });

  it('reorders with the arrow buttons and keeps each card’s text', () => {
    render(<Editor initial={[card('A'), card('B'), card('C')]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Move card 1 right' }));
    expect(headlines()).toEqual(['B', 'A', 'C']);
    fireEvent.click(screen.getByRole('button', { name: 'Move card 3 left' }));
    expect(headlines()).toEqual(['B', 'C', 'A']);
    expect(screen.getByRole('button', { name: 'Move card 1 left' })).toBeDisabled();
  });

  it('edits a card headline and flags an empty one', () => {
    render(<Editor initial={[card('A'), card('')]} />);
    const second = screen.getByLabelText('Card 2 headline');
    expect(second).toHaveAttribute('aria-invalid', 'true');
    fireEvent.change(second, { target: { value: 'Open a kiosk' } });
    expect(headlines()).toEqual(['A', 'Open a kiosk']);
    expect(second).not.toHaveAttribute('aria-invalid');
  });

  it('warns that more than 5 cards needs Meta to order them', () => {
    render(<Editor initial={[1, 2, 3, 4, 5, 6].map((n) => card(`C${n}`))} optimized={false} />);
    expect(screen.getByRole('alert')).toHaveTextContent('More than 5 cards');
    fireEvent.click(screen.getByRole('switch', { name: /Let Meta order the cards/ }));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('passes a dropped picture to its card and refuses other file types', () => {
    const onCardImage = vi.fn();
    const first = card('A');
    render(<Editor initial={[first, card('B')]} onCardImage={onCardImage} />);
    const inputs = within(screen.getAllByTestId('carousel-card')[0]).getByLabelText('Card picture');
    fireEvent.change(inputs, { target: { files: [new File(['x'], 'a.gif', { type: 'image/gif' })] } });
    expect(onCardImage).not.toHaveBeenCalled();
    expect(screen.getByText('Use a JPEG, PNG or WebP picture.')).toBeInTheDocument();
    const jpg = new File(['x'], 'a.jpg', { type: 'image/jpeg' });
    fireEvent.change(inputs, { target: { files: [jpg] } });
    expect(onCardImage).toHaveBeenCalledWith(first.key, jpg);
  });

  it('makes card keys the server accepts, and move() is a pure reorder', () => {
    for (let i = 0; i < 50; i += 1) expect(newCardKey()).toMatch(/^[a-z0-9]{4,12}$/);
    expect(move([1, 2, 3], 0, 2)).toEqual([2, 3, 1]);
    expect(move([1, 2, 3], 0, 5)).toEqual([1, 2, 3]);
  });
});

describe('Phone mock-ups', () => {
  it('draws every placement of the chosen platforms, labelled as not Meta’s', () => {
    const ad = { format: 'carousel' as const, pageName: 'Eko', primaryText: 'Start a kiosk', headline: 'Kiosk', cta: 'Learn more', cards: [{ key: 'aaaa', src: null, headline: 'One' }, { key: 'bbbb', src: null, headline: 'Two' }] };
    render(<MockupGallery ad={ad} platforms={['facebook', 'instagram']} />);
    const gallery = screen.getByTestId('placement-gallery');
    expect(gallery).toHaveTextContent('Not a Meta preview');
    for (const label of ['Facebook Feed', 'Facebook Stories', 'Facebook Reels', 'Instagram Feed', 'Instagram Stories', 'Instagram Reels']) expect(within(gallery).getByText(label)).toBeInTheDocument();
    expect(within(gallery).getAllByTestId('mockup-carousel').length).toBe(6);
  });

  it('shows only Facebook placements for a Facebook ad', () => {
    render(<MockupGallery ad={{ format: 'video', pageName: 'Eko', primaryText: 'x', headline: 'y', cta: 'Learn more' }} platforms={['facebook']} />);
    expect(screen.queryByText('Instagram Feed')).toBeNull();
    expect(screen.getByText('Facebook Reels')).toBeInTheDocument();
  });
});

describe('Wizard media rules', () => {
  it('needs the right files before publishing, per format', () => {
    const m = emptyWizardMedia();
    expect(wizardMediaProblems(m)).toEqual(['Add a picture first.']);
    expect(wizardMediaProblems({ ...m, format: 'video' })).toEqual(['Add a video first.', 'Choose a thumbnail for the video.']);
    const video = new File(['v'], 'v.mp4', { type: 'video/mp4' });
    expect(wizardMediaProblems({ ...m, format: 'video', video, thumbnail: { blob: new Blob(['j']), type: 'image/jpeg' } })).toEqual([]);
    const cards = [{ ...card('A'), file: new File(['x'], 'a.jpg', { type: 'image/jpeg' }) }, { ...card('B'), file: null }];
    expect(wizardMediaProblems({ ...m, format: 'carousel', cards })).toEqual(['Every card needs a picture.']);
  });

  it('refuses to save a carousel the server would reject', () => {
    const m = { ...emptyWizardMedia(), format: 'carousel' as const };
    expect(wizardMediaInvalid({ ...m, cards: [{ ...card('A'), file: null }] })).toBe('A carousel needs 2 to 10 cards.');
    expect(wizardMediaInvalid({ ...m, cards: [{ ...card('A'), file: null }, { ...card(' '), file: null }] })).toBe('Every card needs a headline.');
    const six = [1, 2, 3, 4, 5, 6].map((n) => ({ ...card(`C${n}`), file: null }));
    expect(wizardMediaInvalid({ ...m, cards: six, multiShareOptimized: false })).toMatch(/More than 5 cards/);
    expect(wizardMediaInvalid({ ...m, cards: six })).toBeNull();
    expect(wizardMediaInvalid(emptyWizardMedia())).toBeNull();
  });
});
