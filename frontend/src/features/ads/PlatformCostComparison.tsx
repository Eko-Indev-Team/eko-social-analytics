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

/** Bar colours of the glass tiles in the dashboard look (progress tiles): sky for Facebook, pink for Instagram. */
const TILE_BAR: Record<LeadPlatform, string> = { facebook: '#7dd3fc', instagram: '#f472b6' };

/**
 * Facebook vs Instagram ad cost side by side: spend (with its share of the total), ad leads and cost per lead, and, when the
 * server sends them, Kiosk website sign-ups and cost per sign-up (plus a "not known" note for sign-ups without a platform).
 * The cheaper cost per lead is marked. Unknown values show "—", never 0.
 */
export function PlatformCostComparison({ split, title, subtitle, className, gradient }: {
  split: PlatformCostSplit; title?: string; subtitle?: string; className?: string;
  /** Dashboard look: a deep-teal 3D card with glass tiles (same content). */
  gradient?: boolean;
}) {
  const t = useT();
  const totalSpend = (split.facebook.spend ?? 0) + (split.instagram.spend ?? 0);
  const fb = split.facebook.cpl;
  const ig = split.instagram.cpl;
  // Only mark a winner when the gap is real (over 2%); rounding-level differences would just mislead.
  const cheaper: LeadPlatform | null =
    fb !== null && ig !== null && Math.abs(fb - ig) / Math.max(fb, ig) > 0.02 ? (fb < ig ? 'facebook' : 'instagram') : null;
  // Website sign-ups show only when the server sent them (older servers and callers without them keep the old card).
  const showSignups = split.facebook.websiteSignups !== undefined || split.instagram.websiteSignups !== undefined;
  const unknownSignups = split.signupsPlatformUnknown ?? 0;

  const column = (p: LeadPlatform) => {
    const c = split[p];
    const share = totalSpend > 0 && c.spend !== null ? Math.round((c.spend / totalSpend) * 100) : null;
    return (
      <div
        key={p}
        // Raised like a KPI tile: card shadow, a soft platform tint, and KpiCard's hover lift + glow (kpi-card / --kpi-tone).
        className={
          gradient
            ? 'glass relative overflow-hidden p-4 space-y-3 min-w-0'
            : 'kpi-card relative overflow-hidden rounded-xl border p-4 space-y-3 min-w-0 shadow-card transition-all duration-200 hover:-translate-y-1'
        }
        style={gradient ? undefined : TILE_STYLE[p]}
        data-testid={`cost-${p}`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-2 text-label-md font-semibold text-text-primary">
            {p === 'facebook' ? <FacebookIcon className="h-5 w-5" /> : <InstagramIcon className="h-5 w-5" />}
            {p === 'facebook' ? t('Facebook') : t('Instagram')}
          </span>
          <span className="flex items-center gap-2 shrink-0">
            {cheaper === p && <span className="text-[0.6875rem] font-semibold rounded-full px-2 py-0.5 bg-status-active-subtle text-status-active">{t('Cheaper per lead')}</span>}
            {/* Progress-tile look: the platform's share of spend on the right, matching the bar below. */}
            {gradient && share !== null && (
              <span className="font-bold tnum text-[0.9375rem]" style={{ color: TILE_BAR[p] }} aria-hidden>
                {share}%
              </span>
            )}
          </span>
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
          {showSignups && (
            <>
              <div data-testid={`signups-${p}`}>
                <dt className="text-[0.6875rem] text-text-tertiary">{t('Website signups')}</dt>
                <dd className="font-heading text-[1.125rem] font-bold tnum text-text-primary">{c.websiteSignups == null ? '—' : formatNumber(c.websiteSignups)}</dd>
              </div>
              <div data-testid={`cps-${p}`}>
                <dt className="text-[0.6875rem] text-text-tertiary">{t('Cost per sign-up')}</dt>
                <dd className="font-heading text-[1.125rem] font-bold tnum text-text-primary">{inr(c.costPerSignup)}</dd>
              </div>
            </>
          )}
        </dl>
        <div className="space-y-1">
          <div className={cn('h-1.5 overflow-hidden', gradient ? 'rounded-[9999px]' : 'rounded-full bg-surface-card-subtle')} style={gradient ? { background: 'rgba(255,255,255,0.15)' } : undefined}>
            <div
              className={cn('h-full', gradient ? 'rounded-[9999px]' : 'rounded-full', !gradient && p === 'instagram' && 'ig-gradient')}
              style={{
                width: `${share ?? 0}%`,
                background: gradient ? TILE_BAR[p] : p === 'facebook' ? FACEBOOK_BLUE : undefined,
              }}
            />
          </div>
          <p className="text-[0.6875rem] text-text-tertiary">{share === null ? t('Share of spend not known') : t('{pct}% of the total spent', { pct: share })}</p>
        </div>
      </div>
    );
  };

  const Wrapper = gradient ? 'section' : Card;
  return (
    <Wrapper className={cn(gradient ? 'card3d grad-panel on-grad p-5 sm:p-6 space-y-4 min-w-0' : 'p-5 space-y-4', className)}>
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
      {showSignups && unknownSignups > 0 && (
        <p className="text-[0.75rem] text-text-tertiary" data-testid="signups-unknown" title={t('Sign-ups from Meta ads whose link did not say Facebook or Instagram (older links). They count in no platform.')}>
          {t('Website sign-ups not known: {count}', { count: formatNumber(unknownSignups) })}
        </p>
      )}
    </Wrapper>
  );
}
