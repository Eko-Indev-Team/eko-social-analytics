import { useId } from 'react';

/**
 * Small gold line with a soft fill, for a gradient card. Only pass a real daily series; with fewer than two points
 * nothing is drawn (never a made-up trend). Decorative: the card's number and change carry the meaning.
 */
export function Sparkline({ values, width = 112, height = 40, color = '#f6a81a', className }: { values: number[]; width?: number; height?: number; color?: string; className?: string }) {
  const id = `spark${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  if (values.length < 2) return null;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * width, height - 3 - ((v - min) / span) * (height - 6)] as const);
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden className={className} style={{ flexShrink: 0, overflow: 'visible', maxWidth: '45%' }} preserveAspectRatio="none">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.45" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${line} L${width},${height} L0,${height} Z`} fill={`url(#${id})`} />
      <path d={line} fill="none" stroke={color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** Percent change of the current period against the previous one (sum, or mean for a rate); null without a base. */
export function seriesChange(points: Array<{ current: number; previous: number }>, rate = false): number | null {
  if (!points.length) return null;
  const cur = points.reduce((a, p) => a + p.current, 0);
  const prev = points.reduce((a, p) => a + p.previous, 0);
  if (!prev) return null;
  return rate ? ((cur / points.length - prev / points.length) / (prev / points.length)) * 100 : ((cur - prev) / prev) * 100;
}

/** The current period's total of a series (sum, or mean for a rate). */
export function seriesTotal(points: Array<{ current: number }>, rate = false): number {
  const sum = points.reduce((a, p) => a + p.current, 0);
  return rate ? sum / (points.length || 1) : sum;
}
