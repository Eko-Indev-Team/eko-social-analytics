import type { CSSProperties } from 'react';
import { FACEBOOK_BLUE, FacebookIcon, InstagramIcon, PLATFORM_LABEL } from '@/components/ui/Platform';
import { Icon } from '@/components/ui/Icon';
import { msg, useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import type { Platform } from '@/types/platform';

const CARDS: Array<{ value: Platform; title: string; body: string }> = [
  {
    value: 'facebook',
    title: msg('Facebook'),
    body: msg('Ads on Facebook, sent from the Eko Facebook Page. No Instagram account needed.'),
  },
  {
    value: 'instagram',
    title: msg('Instagram'),
    body: msg('Ads and posts on Instagram, with a connected Instagram account.'),
  },
  {
    value: 'both',
    title: msg('Both'),
    body: msg('One campaign on Facebook and Instagram. Meta shows the ad where it works best.'),
  },
];

/** Card background tint per platform; the selected card gets a stronger wash and a brand-coloured ring. */
function cardStyle(p: Platform, active: boolean): CSSProperties {
  const strength = active ? 22 : 8;
  if (p === 'facebook')
    return {
      background: `radial-gradient(120% 90% at 100% 0%, color-mix(in srgb, ${FACEBOOK_BLUE} ${strength}%, var(--app-surface)) 0%, var(--app-surface) 65%)`,
    };
  if (p === 'instagram')
    return {
      background: `radial-gradient(120% 90% at 100% 0%, color-mix(in srgb, #d62976 ${strength}%, var(--app-surface)) 0%, var(--app-surface) 65%)`,
    };
  return {
    background: `radial-gradient(90% 80% at 0% 0%, color-mix(in srgb, ${FACEBOOK_BLUE} ${strength}%, var(--app-surface)) 0%, transparent 60%), radial-gradient(90% 80% at 100% 0%, color-mix(in srgb, #962fbf ${strength}%, var(--app-surface)) 0%, var(--app-surface) 65%)`,
  };
}

function Glyph({ platform, large }: { platform: Platform; large?: boolean }) {
  const size = large ? 'h-10 w-10' : 'h-5 w-5';
  if (platform === 'facebook') return <FacebookIcon className={size} />;
  if (platform === 'instagram') return <InstagramIcon className={size} />;
  return (
    <span className="inline-flex items-center">
      <FacebookIcon className={cn(size, 'ring-2 ring-[var(--app-surface)] rounded-full')} />
      <InstagramIcon className={cn(size, '-ml-2 ring-2 ring-[var(--app-surface)] rounded-[30%]')} />
    </span>
  );
}

/**
 * Facebook / Instagram / Both choice. `variant="cards"` is the big first step of New campaign;
 * `variant="compact"` is a one-line radio group for the Edit campaign form.
 */
export function PlatformPicker({
  value,
  onChange,
  variant = 'cards',
  disabled,
}: {
  value: Platform;
  onChange: (p: Platform) => void;
  variant?: 'cards' | 'compact';
  disabled?: boolean;
}) {
  const t = useT();
  if (variant === 'compact') {
    return (
      <div role="radiogroup" aria-label={t('Platform')} className="flex flex-wrap gap-2">
        {CARDS.map((c) => {
          const active = value === c.value;
          return (
            <button
              key={c.value}
              type="button"
              role="radio"
              aria-checked={active}
              disabled={disabled}
              onClick={() => onChange(c.value)}
              className={cn(
                'inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-label-md transition-colors disabled:opacity-60',
                active ? 'border-primary-container text-text-primary font-semibold bg-surface-card-subtle' : 'border-border-strong text-text-secondary hover:text-text-primary',
              )}
            >
              <Glyph platform={c.value} />
              {t(PLATFORM_LABEL[c.value])}
            </button>
          );
        })}
      </div>
    );
  }
  return (
    <div role="radiogroup" aria-label={t('Where should this campaign run?')} className="grid gap-4 md:grid-cols-3">
      {CARDS.map((c) => {
        const active = value === c.value;
        return (
          <button
            key={c.value}
            type="button"
            role="radio"
            aria-checked={active}
            disabled={disabled}
            onClick={() => onChange(c.value)}
            style={{
              ...cardStyle(c.value, active),
              ...(active && c.value === 'facebook' ? { borderColor: FACEBOOK_BLUE } : {}),
            }}
            className={cn(
              'group relative overflow-hidden text-left rounded-2xl border-2 p-5 min-h-[11rem] flex flex-col gap-3 shadow-card transition-all duration-200 hover:-translate-y-1 disabled:opacity-60',
              active ? (c.value === 'facebook' ? '' : c.value === 'instagram' ? 'border-[#d62976]' : 'border-[#962fbf]') : 'border-border-strong hover:border-slate-500',
            )}
          >
            <span
              aria-hidden
              className={cn('pointer-events-none absolute inset-x-0 top-0 h-1', c.value === 'instagram' && 'ig-gradient')}
              style={
                c.value === 'facebook'
                  ? { background: FACEBOOK_BLUE }
                  : c.value === 'both'
                    ? {
                        background: `linear-gradient(90deg, ${FACEBOOK_BLUE}, #d62976, #962fbf)`,
                      }
                    : undefined
              }
            />
            <span className="flex items-center justify-between">
              <Glyph platform={c.value} large />
              <span
                className={cn(
                  'w-6 h-6 rounded-full border-2 flex items-center justify-center transition-colors',
                  active ? 'bg-primary-container border-primary-container text-on-primary-container' : 'border-border-strong text-transparent',
                )}
              >
                <Icon name="check" className="text-[0.875rem]" />
              </span>
            </span>
            <span className="font-heading text-[1.25rem] font-bold text-text-primary">{t(c.title)}</span>
            <span className="text-body-sm text-text-secondary">{t(c.body)}</span>
          </button>
        );
      })}
    </div>
  );
}
