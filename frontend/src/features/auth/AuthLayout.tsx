import type { ReactNode } from 'react';
import { Icon } from '@/components/ui/Icon';
import { LanguageMenu } from '@/components/layout/LanguageMenu';
import { msg, useT } from '@/i18n/I18nContext';
import { asset } from '@/lib/asset';

const HIGHLIGHTS = [
  { icon: 'hub', title: msg('Facebook and Instagram together'), text: msg('Campaigns, ads, posts and comments in one place.') },
  { icon: 'verified', title: msg('Leads that qualify themselves'), text: msg('SBI and ESAF checks on every lead, the moment it arrives.') },
  { icon: 'auto_awesome', title: msg('AI that explains the numbers'), text: msg('What worked, what did not, and what to try next.') },
] as const;

/**
 * Sign-in / sign-up / invitation / password screens: a brand panel on the left (hidden on small screens, where a
 * compact brand header shows instead) and the form in a raised card on the right. The panel is always dark so the
 * white-and-gold Eko wordmark reads on it in both themes.
 */
export function AuthLayout({ title, subtitle, children, footer }: { title: string; subtitle?: ReactNode; children: ReactNode; footer?: ReactNode }) {
  const t = useT();
  return (
    <div className="min-h-screen bg-surface-canvas lg:grid lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      {/* Brand panel */}
      <aside
        className="relative hidden lg:flex flex-col justify-between overflow-hidden p-10 xl:p-14 text-white"
        style={{ background: 'linear-gradient(150deg, #071a2b 0%, #0b2e44 45%, #123d52 70%, #2a1f4a 100%)' }}
      >
        <div aria-hidden className="pointer-events-none absolute inset-0">
          <div className="absolute -top-24 -left-24 h-80 w-80 rounded-[9999px] bg-[#fbb11b] opacity-[0.18] blur-3xl" />
          <div className="absolute bottom-10 right-0 h-72 w-72 rounded-[9999px] bg-[#1877F2] opacity-[0.18] blur-3xl" />
          <div className="absolute top-1/2 left-1/3 h-64 w-64 rounded-[9999px] bg-[#dd2a7b] opacity-[0.12] blur-3xl" />
          <div
            className="absolute inset-0 opacity-[0.08]"
            style={{ backgroundImage: 'radial-gradient(rgba(255,255,255,0.9) 1px, transparent 1px)', backgroundSize: '22px 22px' }}
          />
        </div>

        <div className="relative flex items-center gap-3">
          <img src={asset('eko-wordmark.svg')} alt="Eko" className="h-10 w-auto" />
          <span className="h-6 w-px bg-white/25" />
          <span className="leading-tight">
            <span className="block font-heading text-xl font-bold tracking-[0.08em]">NADIA</span>
            <span className="block text-[0.6875rem] text-white/65">Network Analytics, Digital Intelligence &amp; Advertising</span>
          </span>
        </div>

        <div className="relative max-w-lg">
          <h2 className="font-heading text-[2.6rem] leading-[1.1] font-extrabold tracking-tight">
            {t('Grow Eko on Facebook and Instagram.')}{' '}
            <span className="bg-gradient-to-r from-[#fbb11b] via-[#ff8a65] to-[#f472b6] bg-clip-text text-transparent">{t('All in one board.')}</span>
          </h2>
          <ul className="mt-8 space-y-4">
            {HIGHLIGHTS.map((h) => (
              <li key={h.icon} className="flex gap-3.5 rounded-2xl bg-white/[0.06] border border-white/10 backdrop-blur-sm p-4">
                <span className="w-10 h-10 shrink-0 rounded-xl flex items-center justify-center bg-gradient-to-br from-[#fbb11b] to-[#f59e0b] text-[#071a2b] shadow-[0_6px_18px_rgba(251,177,27,0.35)]">
                  <Icon name={h.icon} className="text-[1.25rem]" />
                </span>
                <span>
                  <span className="block font-semibold">{t(h.title)}</span>
                  <span className="block text-body-sm text-white/70">{t(h.text)}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>

        <p className="relative text-[0.75rem] text-white/55">{t('Built by Eko India Financial Services for the SBI and ESAF agent network.')}</p>
      </aside>

      {/* Form side */}
      <main className="relative flex flex-col min-h-screen">
        <div className="absolute top-4 right-4 z-10">
          <LanguageMenu />
        </div>

        {/* Compact brand header on small screens */}
        <div className="lg:hidden flex items-center gap-3 px-6 py-5 text-white" style={{ background: 'linear-gradient(120deg, #071a2b, #123d52)' }}>
          <img src={asset('eko-wordmark.svg')} alt="Eko" className="h-8 w-auto" />
          <span className="font-heading text-lg font-bold tracking-tight">NADIA</span>
        </div>

        <div className="flex-1 flex items-center justify-center px-4 sm:px-8 py-10">
          <div className="w-full max-w-[26rem]">
            <div className="relative rounded-3xl bg-surface-card border border-border-strong p-7 sm:p-8 shadow-card">
              {/* Thin brand line on top of the card */}
              <span aria-hidden className="absolute inset-x-8 -top-px h-[3px] rounded-b-full bg-gradient-to-r from-[#fbb11b] via-[#dd2a7b] to-[#1877F2]" />
              <h1 className="font-heading text-[1.75rem] leading-tight font-extrabold tracking-tight text-text-primary">{title}</h1>
              {subtitle && <p className="text-body-md text-text-secondary mt-1.5">{subtitle}</p>}
              <div className="mt-6">{children}</div>
            </div>
            {footer && <div className="mt-5 text-center text-body-md text-text-secondary">{footer}</div>}
            <p className="mt-6 flex items-center justify-center gap-1.5 text-[0.75rem] text-text-tertiary">
              <Icon name="lock" className="text-[0.875rem]" /> {t('Secure sign-in. We never ask for your Instagram password.')}
            </p>
          </div>
        </div>
      </main>
    </div>
  );
}

/** Only allow redirects back into the app (prevents open redirects via ?next=). */
export function safeNext(raw: string | null): string {
  // Only same-app paths: reject absolute/protocol-relative URLs, backslashes (browsers treat "/\x" as "//x") and control characters.
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || /[\\\x00-\x1f]/.test(raw)) return '/dashboard';
  if (['/login', '/accept-invite', '/forgot-password', '/reset-password'].some((p) => raw.startsWith(p))) return '/dashboard';
  return raw;
}
