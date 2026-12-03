import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Icon } from '@/components/ui/Icon';
import { LanguageMenu } from '@/components/layout/LanguageMenu';
import { msg, useT } from '@/i18n/I18nContext';
import { asset } from '@/lib/asset';
import { cn } from '@/lib/format';

// NADIA's work in four steps, for the brand panel.
const JOURNEY = [
  { icon: 'edit_calendar', name: msg('Plan'), note: msg('One campaign for Facebook, Instagram or both') },
  { icon: 'campaign', name: msg('Advertise'), note: msg('Ads and posts that reach the right people') },
  { icon: 'person_add', name: msg('Capture'), note: msg('Leads from ads, forms and comments') },
  { icon: 'verified', name: msg('Qualify'), note: msg('SBI and ESAF checks, then a follow-up') },
] as const;

const BRAND_BG = 'linear-gradient(150deg, #071a2b 0%, #0b2e44 45%, #123d52 70%, #2a1f4a 100%)';

/** Facebook and Instagram sending leads into one board: what NADIA does, drawn. Decorative only. */
function Illustration() {
  const bars = [46, 70, 58, 92, 80, 112];
  return (
    <svg viewBox="0 0 420 220" className="w-full max-w-[460px] h-auto" aria-hidden="true">
      <defs>
        <linearGradient id="nadia-ig" x1="0" y1="1" x2="1" y2="0">
          <stop offset="0" stopColor="#feda75" />
          <stop offset="0.45" stopColor="#d62976" />
          <stop offset="1" stopColor="#4f5bd5" />
        </linearGradient>
        <linearGradient id="nadia-route" x1="0" x2="1">
          <stop offset="0" stopColor="#60a5fa" />
          <stop offset="1" stopColor="#fbb11b" />
        </linearGradient>
        <linearGradient id="nadia-bar-fill" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopColor="#f472b6" />
          <stop offset="1" stopColor="#fbb11b" />
        </linearGradient>
      </defs>

      {/* Facebook */}
      <circle cx="48" cy="62" r="30" fill="#1877F2" opacity="0.35" className="nadia-ring" />
      <rect x="20" y="34" width="56" height="56" rx="16" fill="#1877F2" />
      <path d="M52 52h5v-8h-6c-6 0-9 4-9 9v4h-5v8h5v17h8V65h6l1-8h-7v-3c0-1.5.8-2 2-2z" fill="#fff" />

      {/* Instagram */}
      <circle cx="48" cy="158" r="30" fill="#d62976" opacity="0.35" className="nadia-ring" style={{ animationDelay: '1.2s' }} />
      <rect x="20" y="130" width="56" height="56" rx="16" fill="url(#nadia-ig)" />
      <rect x="33" y="143" width="30" height="30" rx="9" fill="none" stroke="#fff" strokeWidth="3" />
      <circle cx="48" cy="158" r="7" fill="none" stroke="#fff" strokeWidth="3" />
      <circle cx="56.5" cy="149.5" r="2" fill="#fff" />

      {/* Leads travelling to the board */}
      {[
        'M76 62 C 130 62, 150 90, 204 96',
        'M76 158 C 130 158, 150 128, 204 122',
        'M76 70 C 140 90, 150 110, 204 110',
      ].map((d, i) => (
        <path
          key={d}
          d={d}
          stroke="url(#nadia-route)"
          strokeWidth="2"
          fill="none"
          strokeDasharray="6 8"
          strokeLinecap="round"
          className="nadia-flow"
          style={{ animationDelay: `${i * 0.35}s` }}
        />
      ))}

      {/* The board */}
      <rect x="204" y="16" width="204" height="188" rx="18" fill="rgba(255,255,255,0.06)" stroke="rgba(255,255,255,0.16)" />
      <rect x="220" y="32" width="56" height="8" rx="4" fill="rgba(255,255,255,0.35)" />
      <rect x="220" y="46" width="34" height="6" rx="3" fill="rgba(255,255,255,0.15)" />
      <line x1="220" y1="182" x2="312" y2="182" stroke="rgba(255,255,255,0.15)" />
      {bars.map((h, i) => (
        <rect
          key={i}
          x={222 + i * 15}
          y={180 - h}
          width="10"
          height={h}
          rx="3"
          fill="url(#nadia-bar-fill)"
          className="nadia-bar"
          style={{ animationDelay: `${i * 0.18}s` }}
        />
      ))}
      <path d="M222 128 L237 112 L252 118 L267 92 L282 98 L307 70" fill="none" stroke="#fde68a" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" className="nadia-line" />

      {/* New leads arriving, each one checked */}
      {[62, 100, 138].map((y, i) => (
        <g key={y} className="nadia-pop" style={{ animationDelay: `${i * 0.8}s` }}>
          <rect x="322" y={y} width="74" height="28" rx="9" fill="rgba(255,255,255,0.1)" stroke="rgba(255,255,255,0.18)" />
          <circle cx="336" cy={y + 14} r="7" fill={i === 1 ? '#1877F2' : '#d62976'} />
          <rect x="348" y={y + 9} width="26" height="5" rx="2.5" fill="rgba(255,255,255,0.45)" />
          <rect x="348" y={y + 17} width="18" height="4" rx="2" fill="rgba(255,255,255,0.2)" />
          <circle cx="384" cy={y + 14} r="6" fill="#22c55e" />
          <path d={`M381 ${y + 14} l2 2 l4 -4.5`} stroke="#fff" strokeWidth="1.8" fill="none" strokeLinecap="round" strokeLinejoin="round" />
        </g>
      ))}
    </svg>
  );
}

function Blobs() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0">
      <div className="nadia-blob-a absolute -top-24 -left-24 h-80 w-80 rounded-[9999px] bg-[#fbb11b] opacity-[0.2] blur-3xl" />
      <div className="nadia-blob-b absolute -bottom-24 -right-16 h-96 w-96 rounded-[9999px] bg-[#1877F2] opacity-[0.2] blur-3xl" />
      <div className="nadia-blob-c absolute top-1/3 left-1/3 h-64 w-64 rounded-[9999px] bg-[#dd2a7b] opacity-[0.14] blur-3xl" />
      <div
        className="absolute inset-0 opacity-[0.08]"
        style={{ backgroundImage: 'radial-gradient(rgba(255,255,255,0.9) 1px, transparent 1px)', backgroundSize: '22px 22px' }}
      />
    </div>
  );
}

function Wordmark({ compact }: { compact?: boolean }) {
  return (
    <div className="relative flex items-center gap-3">
      <img src={asset('eko-wordmark.svg')} alt="Eko" className={compact ? 'h-8 w-auto' : 'h-10 w-auto'} />
      <span className="h-6 w-px bg-white/25" />
      <span className="text-[0.6875rem] uppercase tracking-[0.22em] font-semibold text-white/70">Social &amp; Ads</span>
    </div>
  );
}

/** Sign in | Sign up, with a pill that slides between them. Links, so each page keeps its own URL. */
function AuthTabs({ tab }: { tab: 'login' | 'signup' }) {
  const t = useT();
  const items = [
    { key: 'login', to: '/login', icon: 'login', label: t('Sign in') },
    { key: 'signup', to: '/signup', icon: 'person_add', label: t('Sign up') },
  ] as const;
  return (
    <nav aria-label={t('Account')} className="relative grid grid-cols-2 p-1 mb-6 rounded-2xl bg-surface-canvas border border-border-subtle">
      <span
        aria-hidden
        className={cn(
          'absolute top-1 bottom-1 left-1 w-[calc(50%-4px)] rounded-xl bg-gradient-to-r from-[#1877F2] via-[#a855f7] to-[#dd2a7b] shadow-md transition-transform duration-300',
          tab === 'signup' ? 'translate-x-full' : 'translate-x-0',
        )}
      />
      {items.map((it) => {
        const on = it.key === tab;
        return (
          <Link
            key={it.key}
            to={it.to}
            aria-current={on ? 'page' : undefined}
            className={cn(
              'relative z-10 h-9 rounded-xl inline-flex items-center justify-center gap-1.5 text-[0.8125rem] font-semibold transition-colors',
              on ? 'text-white' : 'text-text-secondary hover:text-text-primary',
            )}
          >
            <Icon name={it.icon} className="text-[1.05rem]" />
            {it.label}
          </Link>
        );
      })}
    </nav>
  );
}

/**
 * Sign-in / sign-up / invitation / password screens. A living brand panel (floating light, Facebook and Instagram
 * feeding leads into one board, NADIA's four steps) sits beside the form; on phones it shrinks to a rounded header.
 * The panel is always dark so the white-and-gold Eko wordmark reads on it in both themes; the form side follows the
 * theme. Motion stops for people who ask for reduced motion.
 */
export function AuthLayout({
  title,
  subtitle,
  children,
  footer,
  tab,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  /** Shows the Sign in | Sign up switch on top of the card. */
  tab?: 'login' | 'signup';
}) {
  const t = useT();
  return (
    <div className="min-h-screen bg-surface-canvas lg:grid lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      {/* Brand panel (large screens) */}
      <aside className="relative hidden lg:flex flex-col overflow-hidden p-10 xl:p-14 text-white" style={{ background: BRAND_BG }}>
        <Blobs />
        <Wordmark />

        <div className="relative mt-auto nadia-rise">
          <h2 className="font-heading text-6xl xl:text-7xl font-extrabold tracking-[0.04em] leading-none">
            <span className="nadia-sheen bg-gradient-to-r from-white via-[#fde68a] to-white bg-clip-text text-transparent">NADIA</span>
          </h2>
          <p className="mt-3 text-[0.9375rem] font-semibold tracking-wide text-[#fcd34d]">Network Analytics, Digital Intelligence &amp; Advertising</p>
          <p className="mt-4 max-w-md text-[0.9375rem] leading-relaxed text-white/75">
            {t('From a post to a qualified lead: plan, advertise and follow up on Facebook and Instagram, all in one board.')}
          </p>
        </div>

        <div className="relative mt-8 nadia-rise" style={{ animationDelay: '0.15s' }}>
          <Illustration />
        </div>

        <ol className="relative mt-8 mb-auto grid grid-cols-4 gap-3 nadia-rise" style={{ animationDelay: '0.3s' }}>
          {JOURNEY.map((s, i) => (
            <li key={s.icon} className="rounded-2xl bg-white/[0.07] border border-white/10 backdrop-blur-sm p-3 transition-transform hover:-translate-y-0.5">
              <div className="flex items-center gap-2">
                <span className="w-8 h-8 rounded-lg flex items-center justify-center bg-gradient-to-br from-[#fbb11b] to-[#f59e0b] text-[#071a2b] shadow-[0_8px_20px_-6px_rgba(245,158,11,0.45)]">
                  <Icon name={s.icon} className="text-[1.1rem]" />
                </span>
                <span className="text-[0.625rem] font-bold text-white/40">0{i + 1}</span>
              </div>
              <div className="mt-2 text-sm font-semibold">{t(s.name)}</div>
              <div className="mt-0.5 text-[0.71875rem] leading-snug text-white/60">{t(s.note)}</div>
            </li>
          ))}
        </ol>

        <p className="relative mt-6 text-[0.75rem] text-white/55">{t('Built by Eko India Financial Services for the SBI and ESAF agent network.')}</p>
      </aside>

      {/* Form side */}
      <main className="relative flex flex-col min-h-screen overflow-hidden">
        <div className="absolute top-4 right-4 z-20 rounded-xl bg-surface-card shadow-card lg:bg-transparent lg:shadow-none">
          <LanguageMenu />
        </div>

        {/* Compact brand panel on small screens */}
        <div className="lg:hidden relative overflow-hidden rounded-b-[2rem] px-6 pt-6 pb-7 text-white" style={{ background: BRAND_BG }}>
          <Blobs />
          <Wordmark compact />
          <div className="relative mt-5 nadia-rise">
            <p className="font-heading text-4xl font-extrabold tracking-[0.04em] leading-none">
              <span className="nadia-sheen bg-gradient-to-r from-white via-[#fde68a] to-white bg-clip-text text-transparent">NADIA</span>
            </p>
            <p className="mt-2 text-[0.8125rem] font-semibold text-[#fcd34d]">Network Analytics, Digital Intelligence &amp; Advertising</p>
          </div>
        </div>

        {/* Soft colour behind the card */}
        <div aria-hidden className="pointer-events-none absolute inset-0">
          <div className="nadia-blob-b absolute -top-40 -right-32 h-[28rem] w-[28rem] rounded-[9999px] bg-[#1877F2] opacity-[0.08] blur-3xl" />
          <div className="nadia-blob-a absolute -bottom-40 -left-24 h-[26rem] w-[26rem] rounded-[9999px] bg-[#fbb11b] opacity-[0.1] blur-3xl" />
        </div>

        <div className="relative flex-1 flex items-start lg:items-center justify-center px-4 sm:px-8 pt-8 pb-10 lg:py-10">
          <div className="w-full max-w-[27rem] nadia-rise">
            <div
              className="rounded-3xl p-px shadow-card"
              style={{ background: 'linear-gradient(140deg, rgba(24,119,242,0.55), rgba(168,85,247,0.25) 40%, rgba(251,177,27,0.55))' }}
            >
              <div className="rounded-[calc(1.5rem-1px)] bg-surface-card p-6 sm:p-8">
                {tab && <AuthTabs tab={tab} />}
                <h1 className="font-heading text-[1.75rem] leading-tight font-extrabold tracking-tight text-text-primary">{title}</h1>
                {subtitle && <p className="text-body-md text-text-secondary mt-1.5">{subtitle}</p>}
                <div className="mt-6">{children}</div>
              </div>
            </div>
            {footer && <div className="mt-5 text-center text-body-md text-text-secondary">{footer}</div>}
            <div className="mt-6 flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-[0.75rem] text-text-tertiary">
              <span className="inline-flex items-center gap-1.5">
                <Icon name="lock" className="text-[0.875rem]" /> {t('Secure sign-in. We never ask for your Instagram password.')}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Icon name="shield_person" className="text-[0.875rem]" /> {t('An admin approves every new account.')}
              </span>
            </div>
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
