import { useState, type ReactNode } from 'react';
import { Button } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { InfoTip } from '@/components/ui/InfoTip';
import { FACEBOOK_BLUE, FacebookIcon, InstagramIcon, PlatformEdge } from '@/components/ui/Platform';
import { useToast } from '@/components/ui/Toast';
import { useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import type { LeadAttribution, LeadAttributionCounts } from '@/types/unifiedLeads';

/**
 * Facebook vs Instagram attribution on the Leads page (backend services/lead_attribution.py):
 * - `AttributionChip`: per-lead chip ("Meta ad · Instagram", "Meta ad · Facebook or Instagram (not recorded)", "Google Ads" …)
 *   with the evidence as its tooltip;
 * - `AttributionOverview`: three cards whose numbers reconcile with the tabs;
 * - `TagMetaAdsCard`: the URL parameters to paste into Ads Manager so every future lead says its platform.
 */

const CHIP_TONE: Record<LeadAttribution['certainty'], string> = {
  exact: 'border-border-strong bg-surface-card-subtle text-text-primary',
  tagged: 'border-border-strong bg-surface-card-subtle text-text-secondary',
  unrecorded: 'border-dashed border-gold/60 bg-gold/10 text-text-primary',
  organic: 'border-border-strong bg-surface-card-subtle text-text-secondary',
  none: 'border-border-strong text-text-tertiary',
};

/** One lead's source chip. The chip text comes from the server in English; the evidence is the tooltip. */
export function AttributionChip({ attribution, className }: { attribution: LeadAttribution; className?: string }) {
  const tab = attribution.countedUnder;
  const icon =
    attribution.certainty === 'unrecorded' ? (
      <span className="inline-flex -space-x-1">
        <FacebookIcon className="h-3.5 w-3.5" />
        <InstagramIcon className="h-3.5 w-3.5" />
      </span>
    ) : tab === 'facebook' ? (
      <FacebookIcon className="h-3.5 w-3.5" />
    ) : tab === 'instagram' ? (
      <InstagramIcon className="h-3.5 w-3.5" />
    ) : (
      <Icon name={attribution.channel ? 'travel_explore' : 'link_off'} className="text-[0.8125rem]" />
    );
  return (
    <span
      title={attribution.evidence}
      className={cn('inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[0.6875rem] font-semibold whitespace-nowrap', CHIP_TONE[attribution.certainty], className)}
      data-testid="lead-attribution-chip"
      data-certainty={attribution.certainty}
      data-counted-under={attribution.countedUnder ?? 'none'}
    >
      {icon}
      {attribution.chip}
    </span>
  );
}

function Row({ dot, label, value, tip }: { dot: string; label: ReactNode; value: number; tip?: string }) {
  return (
    <li className="flex items-center gap-2 py-1">
      <span className="h-2 w-2 rounded-full shrink-0" style={{ background: dot }} aria-hidden />
      <span className="text-body-sm text-text-secondary flex-1 min-w-0 flex items-center gap-1">
        {label}
        {tip && <InfoTip text={tip} />}
      </span>
      <span className="text-body-sm font-semibold text-text-primary tnum">{value}</span>
    </li>
  );
}

function OverviewCard({
  edge,
  icon,
  title,
  caption,
  total,
  active,
  onClick,
  children,
}: {
  edge: 'facebook' | 'instagram' | 'kiosk';
  icon: ReactNode;
  title: string;
  caption: string;
  total: number;
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  // Only the header is a button: the rows hold InfoTip buttons, and a button cannot sit inside another one.
  const body = (
    <div className={cn('p-5 pt-6 transition-colors hover:bg-surface-card-subtle', active && 'bg-surface-card-subtle')}>
      <button
        type="button"
        onClick={onClick}
        aria-pressed={active}
        className="w-full flex items-center gap-3 text-left rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-container"
      >
        <span className="w-10 h-10 rounded-xl border border-border-strong bg-surface-card flex items-center justify-center shrink-0">{icon}</span>
        <span className="min-w-0">
          <span className="block font-heading text-[1.0625rem] font-semibold text-text-primary leading-tight">{title}</span>
          <span className="block text-[0.75rem] text-text-tertiary">{caption}</span>
        </span>
        <span className="ml-auto font-heading text-[2rem] leading-none font-bold text-text-primary tnum">{total}</span>
      </button>
      <ul className="mt-4 border-t border-border-strong pt-2">{children}</ul>
    </div>
  );
  const shell = 'bg-surface-card border border-border-strong rounded-xl shadow-card overflow-hidden';
  if (edge === 'kiosk')
    return (
      <div className={cn(shell, 'relative')}>
        <span aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[3px] bg-gold" />
        {body}
      </div>
    );
  return (
    <PlatformEdge platform={edge} className={shell}>
      {body}
    </PlatformEdge>
  );
}

/**
 * Facebook / Instagram / Kiosk form cards. Facebook and Instagram = the ad platform that brought the person; Kiosk form =
 * where they applied, so a Kiosk applicant from a Meta ad is in two cards and the cards add up to more than All.
 */
export function AttributionOverview({
  counts,
  breakdown,
  showKiosk,
  active,
  onSelect,
}: {
  counts: { all: number; facebook: number; instagram: number; kiosk?: number };
  breakdown: LeadAttributionCounts;
  showKiosk: boolean;
  active: string;
  onSelect: (tab: 'facebook' | 'instagram' | 'kiosk') => void;
}) {
  const t = useT();
  const IG_PINK = '#d62976';
  const GOLD = 'var(--eko-gold)';
  const GREY = '#94a3b8';
  return (
    <section aria-label={t('Where the leads came from')} className="space-y-3" data-testid="attribution-overview">
      <div className={cn('grid gap-4', showKiosk ? 'md:grid-cols-3' : 'md:grid-cols-2')}>
        <OverviewCard
          edge="facebook"
          icon={<FacebookIcon className="h-5 w-5" />}
          title={t('Facebook')}
          caption={t('Ad platform')}
          total={counts.facebook}
          active={active === 'facebook'}
          onClick={() => onSelect('facebook')}
        >
          <Row dot={FACEBOOK_BLUE} label={t('Meta said Facebook')} value={breakdown.facebookExact} tip={t('Meta filled in the platform itself: utm_source=fb (also Messenger and Audience Network), or the lead form said Facebook.')} />
          <Row dot="#7aa7f7" label={t('Tagged "facebook" in the ad link')} value={breakdown.facebookTagged} tip={t('Someone typed utm_source=facebook into the ad link. Meta does not change a typed tag, so Instagram placements of the same ad are counted here too.')} />
          <Row dot={GOLD} label={t('Meta ad, platform not recorded')} value={breakdown.facebookUnrecorded} tip={t('Bank Sakhi leads and links with only Facebook\'s click id (fbclid). They came from a Meta ad on Facebook or Instagram; the ads run from the Bank Sakhi Facebook Page, so they are counted under Facebook.')} />
          <Row dot="#4f8ef7" label={t('Website link under a post (organic)')} value={breakdown.facebookOrganic ?? 0} tip={t('Kiosk sign-ups from the website link NADIA adds as the first comment of a Facebook post. Not from ads.')} />
        </OverviewCard>
        <OverviewCard
          edge="instagram"
          icon={<InstagramIcon className="h-5 w-5" />}
          title={t('Instagram')}
          caption={t('Ad platform and Instagram account')}
          total={counts.instagram}
          active={active === 'instagram'}
          onClick={() => onSelect('instagram')}
        >
          <Row dot={IG_PINK} label={t('Meta said Instagram')} value={breakdown.instagramExact} tip={t('Meta filled in the platform itself: utm_source=ig (also Threads), or the lead form said Instagram.')} />
          <Row dot="#f0a3c4" label={t('Tagged "instagram" in the ad link')} value={breakdown.instagramTagged} />
          <Row dot="#962fbf" label={t('Comments, DMs and bio link')} value={breakdown.instagramOrganic} />
        </OverviewCard>
        {showKiosk && (
          <OverviewCard
            edge="kiosk"
            icon={<Icon name="storefront" className="text-[1.3rem] text-gold" />}
            title={t('Kiosk form')}
            caption={t('Where they applied')}
            total={counts.kiosk ?? 0}
            active={active === 'kiosk'}
            onClick={() => onSelect('kiosk')}
          >
            <Row dot={GOLD} label={t('From Meta ads (also under Facebook or Instagram)')} value={breakdown.kioskMeta} />
            <Row dot={GREY} label={t('Google, WhatsApp, direct and other sources')} value={breakdown.kioskOther} />
          </OverviewCard>
        )}
      </div>
      <p className="text-body-sm text-text-secondary flex items-start gap-2" data-testid="attribution-reconcile">
        <Icon name="calculate" className="text-[1.05rem] text-gold mt-px" />
        <span>
          {showKiosk
            ? t('All {all} = Facebook {facebook} + Instagram {instagram} + Kiosk form from other sources {other}. A Kiosk applicant from a Meta ad is counted under its ad platform and under Kiosk form.', {
                all: counts.all,
                facebook: counts.facebook,
                instagram: counts.instagram,
                other: breakdown.kioskOther,
              })
            : t('All {all} = Facebook {facebook} + Instagram {instagram}.', { all: counts.all, facebook: counts.facebook, instagram: counts.instagram })}
        </span>
      </p>
    </section>
  );
}

/** Ads Manager → ad → Destination → URL parameters. Meta fills in each {{…}} when someone clicks. */
export const META_URL_PARAMETERS =
  'utm_source={{site_source_name}}&utm_medium=paid_social&utm_campaign={{campaign.name}}&utm_content={{ad.name}}&utm_term={{adset.name}}&utm_id={{campaign.id}}&ad_id={{ad.id}}&placement={{placement}}';

const PARAMS: Array<{ key: string; value: string; kept: boolean }> = [
  { key: 'utm_source', value: '{{site_source_name}}', kept: true },
  { key: 'utm_medium', value: 'paid_social', kept: true },
  { key: 'utm_campaign', value: '{{campaign.name}}', kept: true },
  { key: 'fbclid', value: 'auto', kept: true },
  { key: 'utm_content', value: '{{ad.name}}', kept: false },
  { key: 'utm_term', value: '{{adset.name}}', kept: false },
  { key: 'utm_id', value: '{{campaign.id}}', kept: false },
  { key: 'ad_id', value: '{{ad.id}}', kept: false },
  { key: 'placement', value: '{{placement}}', kept: false },
];

/** Help card: the exact URL parameters that make every future Kiosk form lead say Facebook or Instagram. */
export function TagMetaAdsCard({ defaultOpen = false }: { defaultOpen?: boolean }) {
  const t = useT();
  const toast = useToast();
  const [open, setOpen] = useState(defaultOpen);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(META_URL_PARAMETERS);
      toast({ tone: 'success', title: t('Copied'), description: t('Paste it into Ads Manager → your ad → Destination → URL parameters.') });
    } catch {
      toast({ tone: 'error', title: t('Could not copy'), description: t('Select the text and copy it yourself.') });
    }
  };
  return (
    <section className="relative bg-surface-card border border-border-strong rounded-xl shadow-card overflow-hidden" aria-label={t('Tag your Meta ads')} data-testid="tag-meta-ads">
      <span aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[3px]" style={{ background: `linear-gradient(90deg, ${FACEBOOK_BLUE} 0%, ${FACEBOOK_BLUE} 45%, #d62976 70%, #962fbf 100%)` }} />
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="w-full flex items-center gap-3 p-5 pt-6 text-left hover:bg-surface-card-subtle transition-colors">
        <span className="w-10 h-10 rounded-xl border border-border-strong bg-surface-card flex items-center justify-center shrink-0">
          <Icon name="sell" className="text-[1.3rem] text-gold" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block font-heading text-[1.0625rem] font-semibold text-text-primary">{t('Tag your Meta ads')}</span>
          <span className="block text-body-sm text-text-secondary">{t('So every new lead says Facebook or Instagram instead of "not recorded".')}</span>
        </span>
        <Icon name={open ? 'expand_less' : 'expand_more'} className="text-[1.4rem] text-text-tertiary" />
      </button>
      {open && (
        <div className="px-5 pb-5 space-y-4">
          <ol className="grid gap-3 md:grid-cols-3">
            {[
              t('Open Ads Manager and pick the Bank Sakhi campaign, then each ad in it.'),
              t('Under Destination → URL parameters, paste the text below (no "?" in front).'),
              t('Publish. Meta fills in fb or ig on every click, so new leads land in the right tab.'),
            ].map((step, i) => (
              <li key={i} className="flex gap-2.5 rounded-lg border border-border-strong p-3">
                <span className="w-6 h-6 rounded-full bg-gold/15 text-gold text-[0.75rem] font-bold flex items-center justify-center shrink-0">{i + 1}</span>
                <span className="text-body-sm text-text-secondary">{step}</span>
              </li>
            ))}
          </ol>
          <div className="rounded-lg border border-border-strong bg-surface-canvas p-3 flex flex-col md:flex-row md:items-center gap-3">
            <code className="flex-1 min-w-0 break-all text-[0.8125rem] font-mono-code text-text-primary select-all" data-testid="meta-url-parameters">
              {META_URL_PARAMETERS}
            </code>
            <Button variant="primary" icon="content_copy" onClick={() => void copy()}>
              {t('Copy')}
            </Button>
          </div>
          <div>
            <p className="text-label-md font-semibold text-text-primary mb-2">{t('What the Kiosk Application Form keeps today')}</p>
            <ul className="flex flex-wrap gap-1.5">
              {PARAMS.map((p) => (
                <li
                  key={p.key}
                  className={cn(
                    'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[0.75rem] font-medium',
                    p.kept ? 'border-status-active/40 bg-status-active-subtle text-status-active' : 'border-dashed border-border-strong text-text-tertiary',
                  )}
                  title={p.value}
                >
                  <Icon name={p.kept ? 'check_circle' : 'block'} className="text-[0.875rem]" />
                  {p.key}
                </li>
              ))}
            </ul>
            <p className="text-[0.75rem] text-text-tertiary mt-2">
              {t('The form saves utm_source, utm_medium, utm_campaign and whether there was an fbclid, which is enough for the Facebook / Instagram split. The ad, ad set and placement need the form team to save utm_content, utm_term, utm_id, ad_id and placement too.')}
            </p>
          </div>
        </div>
      )}
    </section>
  );
}
