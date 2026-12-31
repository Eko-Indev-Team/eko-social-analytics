import type { HTMLAttributes, ReactNode } from 'react';
import { cn } from '@/lib/format';
import { Icon } from './Icon';

export type PanelBrand = 'instagram' | 'facebook' | 'ads';

/** White brand glyph for the icon chip (decorative; the card's text names the platform). */
function BrandGlyph({ brand }: { brand: PanelBrand }) {
  if (brand === 'ads') return <Icon name="payments" className="text-[1.375rem] text-white" />;
  return brand === 'instagram' ? (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#ffffff" strokeWidth="2" aria-hidden>
      <rect x="3" y="3" width="18" height="18" rx="5" />
      <circle cx="12" cy="12" r="4" />
      <circle cx="17.5" cy="6.5" r="1" fill="#ffffff" />
    </svg>
  ) : (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#ffffff" strokeWidth="2" strokeLinecap="round" aria-hidden>
      <path d="M15 3h-2a4 4 0 0 0-4 4v3H6v4h3v7h4v-7h3l1-4h-4V7a1 1 0 0 1 1-1h2z" />
    </svg>
  );
}

const BRAND_CLASS: Record<PanelBrand, string> = { instagram: 'brand-ig', facebook: 'brand-fb', ads: 'brand-ads' };

/**
 * Platform card look (Instagram, Facebook Page, Meta ads): deep-teal 3D card with white text; grids inside use glass
 * tiles (KpiCard variant "glass"). Looks only: the caller passes the same content as before.
 */
export function GradientPanel({ className, children, ...rest }: HTMLAttributes<HTMLElement>) {
  return (
    <section className={cn('card3d grad-panel on-grad p-5 sm:p-6 flex flex-col gap-4 min-w-0', className)} {...rest}>
      {children}
    </section>
  );
}

/** Brand icon chip, small letter-spaced label and the name; `addon` sits at the right (badges, links). */
export function GradientPanelHeader({
  brand,
  eyebrow,
  title,
  titleId,
  subtitle,
  addon,
}: {
  brand: PanelBrand;
  eyebrow?: ReactNode;
  title: ReactNode;
  titleId?: string;
  subtitle?: ReactNode;
  addon?: ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-3 flex-wrap">
      <div className="flex items-center gap-3 min-w-0">
        <span aria-hidden className={cn('grad-icon', BRAND_CLASS[brand])}>
          <BrandGlyph brand={brand} />
        </span>
        <div className="flex flex-col min-w-0">
          {eyebrow && <span className="panel-eyebrow">{eyebrow}</span>}
          <h2 id={titleId} className="font-heading text-[1.375rem] leading-tight font-bold text-white break-words">
            {title}
          </h2>
          {subtitle && <p className="text-[0.8125rem] text-text-secondary">{subtitle}</p>}
        </div>
      </div>
      {addon && <div className="flex items-center gap-2 flex-wrap">{addon}</div>}
    </div>
  );
}
