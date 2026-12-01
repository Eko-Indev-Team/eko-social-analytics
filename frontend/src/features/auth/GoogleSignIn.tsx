import { useEffect, useState } from 'react';
import { msg, useT } from '@/i18n/I18nContext';
import { authService } from '@/services/auth';
import { useAuth } from '@/app/AuthContext';

/** True once the server reports that Google sign-in is configured (api mode only; demo mode has no accounts). */
export function useGoogleEnabled(): boolean {
  const { status } = useAuth();
  const [enabled, setEnabled] = useState(false);
  const api = status !== 'demo';
  useEffect(() => {
    if (!api) return;
    let alive = true;
    authService.providers().then(
      (p) => alive && setEnabled(Boolean(p.google)),
      () => alive && setEnabled(false), // unknown = hidden; password sign-in still works
    );
    return () => {
      alive = false;
    };
  }, [api]);
  return api && enabled;
}

/** Google's multi-colour "G" mark. */
export function GoogleMark({ className = 'h-[18px] w-[18px]' }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 48 48" aria-hidden="true" focusable="false">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

/** White "Continue with Google" button: a full-page navigation to the API, which redirects to Google. */
export function GoogleButton({ mode, next, label }: { mode: 'login' | 'signup'; next?: string; label: string }) {
  return (
    <a
      href={authService.googleStartUrl(mode, next)}
      className="flex w-full items-center justify-center gap-3 rounded border border-[#dadce0] bg-white px-4 py-2 text-sm font-medium text-[#1f1f1f] shadow-sm transition-colors hover:bg-[#f8f9fa] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold"
    >
      <GoogleMark />
      <span>{label}</span>
    </a>
  );
}

/** "or" separator between the Google button and the email form. */
export function OrDivider() {
  const t = useT();
  return (
    <div className="my-4 flex items-center gap-3 text-[0.6875rem] uppercase tracking-wide text-text-tertiary" aria-hidden="true">
      <span className="h-px flex-1 bg-border-strong" />
      {t('or')}
      <span className="h-px flex-1 bg-border-strong" />
    </div>
  );
}

/** Friendly text for the ?google=<status> the server redirects back with (English source, translated at render). */
export function googleStatusMessage(status: string | null): { tone: 'info' | 'warning'; title: string; body: string } | null {
  switch (status) {
    case null:
    case '':
      return null;
    case 'pending':
      return {
        tone: 'info',
        title: msg('Request sent'),
        body: msg('Your Google account is waiting for approval. You can sign in once a workspace owner or admin approves it.'),
      };
    case 'not_allowed':
      return {
        tone: 'warning',
        title: msg('Email not allowed'),
        body: msg('This Google account uses an email address that cannot sign in here. Use your work account.'),
      };
    case 'no_access':
      return {
        tone: 'warning',
        title: msg('No access yet'),
        body: msg('This account is not an active member of any workspace. Ask a workspace admin for an invitation.'),
      };
    case 'signup_disabled':
      return {
        tone: 'warning',
        title: msg('Sign-up is closed'),
        body: msg('New accounts need an invitation. Ask a workspace owner or admin.'),
      };
    case 'cancelled':
      return {
        tone: 'warning',
        title: msg('Google sign-in cancelled'),
        body: msg('You can try again, or sign in with your email and password.'),
      };
    default:
      return {
        tone: 'warning',
        title: msg('Google sign-in failed'),
        body: msg('We could not sign you in with Google. Please try again.'),
      };
  }
}
