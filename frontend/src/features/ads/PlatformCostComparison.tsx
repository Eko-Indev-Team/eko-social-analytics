import type { CSSProperties } from 'react';
import { Card, CardHeader } from '@/components/ui/Card';
import { FACEBOOK_BLUE, FacebookIcon, InstagramIcon } from '@/components/ui/Platform';
import { useT } from '@/i18n/I18nContext';
import { cn, formatNumber } from '@/lib/format';
import type { LeadPlatform, PlatformCostSplit } from '@/types/platform';

const inr = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: v < 1000 ? 2 : 0 }).format(v)}`);

/** Inner tile look per platform: a very light Facebook-blue tint, or a light Instagram-gradient tint. */
const TILE_STYLE: Record<LeadPlatform, CSSProperties> = {
  facebook: {
    '--kpi-tone': FACEBOOK_BLUE,
    background: `radial-gradient(120% 100% at 100% 0%, color-mix(in srgb, ${FACEBOOK_BLUE} 12%, var(--app-surface)) 0%, color-mix(in srgb, ${FACEBOOK_BLUE} 4%, var(--app-surface)) 100%)`,
    borderColor: `color-mix(in srgb, ${FACEBOOK_BLUE} 28%, var(--app-border-strong))`,
  } as CSSProperties,
  instagram: {
    '--kpi-tone': '#d62976',
    background:
      'radial-gradient(90% 90% at 100% 0%, color-mix(in srgb, #962fbf 11%, var(--app-surface)) 0%, transparent 70%), radial-gradient(90% 90% at 0% 100%, color-mix(in srgb, #fa7e1e 9%, var(--app-surface)) 0%, transparent 70%), color-mix(in srgb, #d62976 5%, var(--app-surface))',
    borderColor: 'color-mix(in srgb, #d62976 26%, var(--app-border-strong))',
  } as CSSProperties,
};

/** Combined Facebook + Instagram spend (null when neither is known). */
export function totalSpent(facebook: number | null | undefined, instagram: number | null | undefined): number | null {
  if ((facebook ?? null) === null && (instagram ?? null) === null) return null;
  return (facebook ?? 0) + (instagram ?? 0);
}

/**
 * The small line under "Total spent": "Facebook ₹X · Instagram ₹Y", or, when one platform is selected,
 * that platform's share of the combined total ("Instagram ₹Y of ₹Total").
 */
export function SpentSplitLine({ facebook, instagram, highlight }: { facebook: number | null | undefined; instagram: number | null | undefined; highlight?: LeadPlatform | null }) {
  const t = useT();
  const total = totalSpent(facebook, instagram);
  if (highlight) {
    const own = highlight === 'facebook' ? facebook : instagram;
    const text =
      highlight === 'facebook'
        ? t('Facebook {amount} of {total}', {
            amount: inr(own),
            total: inr(total),
          })
        : t('Instagram {amount} of {total}', {
            amount: inr(own),
            total: inr(total),
          });
    return (
      <span className="inline-flex items-center gap-1 font-semibold text-text-secondary" data-testid="spent-split">
        {highlight === 'facebook' ? <FacebookIcon className="h-3.5 w-3.5" /> : <InstagramIcon className="h-3.5 w-3.5" />}
        {text}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 flex-wrap" data-testid="spent-split">
      {t('Facebook {fb} · Instagram {ig}', {
        fb: inr(facebook),
        ig: inr(instagram),
      })}
    </span>
  );
}

/**
 * Facebook vs Instagram ad cost side by side: spend (with its share of the total), ad leads and cost per lead.
 * The cheaper cost per lead is marked. Unknown values show "—", never 0.
 */
export function PlatformCostComparison({ split, title, subtitle, className }: { split: PlatformCostSplit; title?: string; subtitle?: string; className?: string }) {
  const t = useT();
  const totalSpend = (split.facebook.spend ?? 0) + (split.instagram.spend ?? 0);
  const fb = split.facebook.cpl;
  const ig = split.instagram.cpl;
  // Only mark a winner when the gap is real (over 2%); rounding-level differences would just mislead.
  const cheaper: LeadPlatform | null =
    fb !== null && ig !== null && Math.abs(fb - ig) / Math.max(fb, ig) > 0.02 ? (fb < ig ? 'facebook' : 'instagram') : null;

  const column = (p: LeadPlatform) => {
    const c = split[p];
    const share = totalSpend > 0 && c.spend !== null ? Math.round((c.spend / totalSpend) * 100) : null;
    return (
      <div
        key={p}
        // Raised like a KPI tile: card shadow, a soft platform tint, and KpiCard's hover lift + glow (kpi-card / --kpi-tone).
        className="kpi-card relative overflow-hidden rounded-xl border p-4 space-y-3 min-w-0 shadow-card transition-all duration-200 hover:-translate-y-1"
        style={TILE_STYLE[p]}
        data-testid={`cost-${p}`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-2 text-label-md font-semibold text-text-primary">
            {p === 'facebook' ? <FacebookIcon className="h-5 w-5" /> : <InstagramIcon className="h-5 w-5" />}
            {p === 'facebook' ? t('Facebook') : t('Instagram')}
          </span>
          {cheaper === p && <span className="text-[0.6875rem] font-semibold rounded-full px-2 py-0.5 bg-status-active-subtle text-status-active">{t('Cheaper per lead')}</span>}
        </div>
        <dl className="grid grid-cols-3 gap-2">
          <div>
            <dt className="text-[0.6875rem] text-text-tertiary">{t('Spend')}</dt>
            <dd className="font-heading text-[1.125rem] font-bold tnum text-text-primary">{inr(c.spend)}</dd>
          </div>
          <div>
            <dt className="text-[0.6875rem] text-text-tertiary">{p === 'facebook' ? t('Facebook leads') : t('Instagram leads')}</dt>
            <dd className="font-heading text-[1.125rem] font-bold tnum text-text-primary">{c.leads === null ? '—' : formatNumber(c.leads)}</dd>
          </div>
          <div>
            <dt className="text-[0.6875rem] text-text-tertiary" title={t('Only ad leads count, because that is where the money is spent.')}>
              {t('Cost per ad lead')}
            </dt>
            <dd className={cn('font-heading text-[1.125rem] font-bold tnum', cheaper === p ? 'text-status-active' : 'text-text-primary')}>{inr(c.cpl)}</dd>
          </div>
        </dl>
        <div className="space-y-1">
          <div className="h-1.5 rounded-full bg-surface-card-subtle overflow-hidden">
            <div
              className={cn('h-full rounded-full', p === 'instagram' && 'ig-gradient')}
              style={{
                width: `${share ?? 0}%`,
                background: p === 'facebook' ? FACEBOOK_BLUE : undefined,
              }}
            />
          </div>
          <p className="text-[0.6875rem] text-text-tertiary">{share === null ? t('Share of spend not known') : t('{pct}% of the total spent', { pct: share })}</p>
        </div>
      </div>
    );
  };

  return (
    <Card className={cn('p-5 space-y-4', className)}>
      <CardHeader
        title={title ?? t('Facebook vs Instagram cost')}
        subtitle={subtitle ?? t('Meta reports spend per placement; leads count where the form was filled.')}
        actions={
          <span className="text-right">
            <span className="block text-[0.6875rem] text-text-tertiary">{t('Total spent')}</span>
            <span className="block font-heading text-[1.125rem] font-bold tnum text-text-primary">{inr(totalSpent(split.facebook.spend, split.instagram.spend))}</span>
          </span>
        }
      />
      <div className="grid gap-3 md:grid-cols-2">{(['facebook', 'instagram'] as const).map(column)}</div>
    </Card>
  );
}
