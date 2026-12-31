import type { CSSProperties } from 'react';
import type { Tone } from '@/components/ui/Badge';
import { invalidateQueries, useQuery } from '@/hooks/useQuery';
import { ApiError } from '@/lib/api/client';
import { msg } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { facebookService } from '@/services/facebook';
import type { FacebookPage, FacebookPostStatus, FacebookStatus } from '@/types/facebook';

/** Facebook blue, used as a soft accent (tints and thin lines) on the Facebook screens. */
export const FB_BLUE = '#1877F2';

/** `pct`% Facebook blue mixed into a base colour (the card surface by default), so it follows light and dark themes. */
export const fbMix = (pct: number, base = 'var(--app-surface)') => `color-mix(in srgb, ${FB_BLUE} ${pct}%, ${base})`;

/** Soft blue card background: a faint corner glow, like the KPI cards. */
export const fbCardStyle: CSSProperties = {
  background: `radial-gradient(120% 90% at 100% 0%, ${fbMix(9)} 0%, var(--app-surface) 60%)`,
  borderColor: fbMix(22, 'var(--app-border-strong)'),
};

/** Meta's guide for Facebook Login for Business (what an admin needs to set up). */
export const FACEBOOK_SETUP_GUIDE_URL = 'https://developers.facebook.com/docs/facebook-login/facebook-login-for-business';

/** The Facebook "f" in a soft blue circle (decorative). */
export function FacebookMark({ className, size = 20 }: { className?: string; size?: number }) {
  return (
    <span
      aria-hidden
      className={cn('inline-flex items-center justify-center rounded-full shrink-0', className)}
      style={{ width: size, height: size, background: FB_BLUE }}
    >
      <svg viewBox="0 0 24 24" width={size * 0.62} height={size * 0.62} fill="#fff">
        <path d="M13.5 21v-7.5h2.5l.4-3h-2.9V8.6c0-.9.3-1.5 1.5-1.5h1.5V4.4c-.3 0-1.2-.1-2.2-.1-2.2 0-3.7 1.3-3.7 3.8v2.4H8.1v3h2.5V21h2.9z" />
      </svg>
    </span>
  );
}

/** What the Facebook screens show, from GET /facebook/status. */
export type FacebookUiState = 'not_configured' | 'not_connected' | 'action_required' | 'expired' | 'connected';

/** The Page the screens work with: the first connected one, otherwise the first that needs attention. */
export function pickPage(status: FacebookStatus): FacebookPage | undefined {
  const live = status.pages.filter((p) => p.status !== 'disconnected');
  return live.find((p) => p.status === 'connected') ?? live[0];
}

export function facebookUiState(status: FacebookStatus): FacebookUiState {
  if (!status.configured) return 'not_configured';
  const p = pickPage(status);
  if (!p) return 'not_connected';
  if (p.status === 'connected') return 'connected';
  return p.status === 'expired' ? 'expired' : 'action_required';
}

/** English source labels (msg); render with t(). */
export const pageStateMeta: Record<FacebookUiState, { label: string; tone: Tone; icon: string }> = {
  not_configured: {
    label: msg('Not set up'),
    tone: 'neutral',
    icon: 'settings',
  },
  not_connected: {
    label: msg('Not connected'),
    tone: 'neutral',
    icon: 'link_off',
  },
  action_required: {
    label: msg('Waiting for Meta permission'),
    tone: 'amber',
    icon: 'hourglass_top',
  },
  expired: { label: msg('Login expired'), tone: 'error', icon: 'key' },
  connected: { label: msg('Connected'), tone: 'active', icon: 'check_circle' },
};

export const postStatusMeta: Record<FacebookPostStatus, { label: string; tone: Tone; icon: string }> = {
  published: { label: msg('Published'), tone: 'active', icon: 'check_circle' },
  scheduled: { label: msg('Scheduled'), tone: 'scheduled', icon: 'schedule' },
  deleted: { label: msg('Deleted'), tone: 'neutral', icon: 'delete' },
};

/** Messages for the redirect back from Facebook (`/accounts?facebook=error&reason=…`). Unknown codes use the generic one. */
export const facebookCallbackReasons: Record<string, { title: string; detail: string }> = {
  access_denied: {
    title: msg('Facebook connection cancelled'),
    detail: msg('The request was declined. Nothing was connected.'),
  },
  authorization_failed: {
    title: msg('Facebook returned an error'),
    detail: msg('The connection could not be completed. Try again in a moment.'),
  },
  invalid_state: {
    title: msg('Connection link not recognised'),
    detail: msg('Please start again from this page.'),
  },
  state_expired: {
    title: msg('Connection attempt expired'),
    detail: msg('It took longer than 10 minutes. Please start again.'),
  },
  forbidden: {
    title: msg('Permission required'),
    detail: msg('Only workspace owners and admins can connect a Facebook Page.'),
  },
  state_used: { title: msg('Already processed'), detail: msg('Refresh the page to see the Facebook Page.') },
  grant_revocation_unresolved: { title: msg('Removal unconfirmed. Reconnect blocked.'), detail: msg('Check the original login') },
  grant_revoked: { title: msg('Check the original login'), detail: msg('Connect again and allow every Page permission NADIA asks for.') },
  superseded: { title: msg('A newer connection was kept'), detail: msg('Another sign-in finished after this one started. Refresh the page to see the current connection.') },
  connection_busy: { title: msg('An ads sync was running'), detail: msg('Nothing was changed. Connect Facebook again in a minute.') },
  session_mismatch: { title: msg('Different session'), detail: msg('Finish the login in the same browser where you started it.') },
  invalid_callback: { title: msg('Incomplete response'), detail: msg('Facebook did not return an authorization code. Try again.') },
  exchange_failed: { title: msg('Could not complete sign-in'), detail: msg('Facebook did not finish the login. Try again.') },
  permission_missing: { title: msg('Page permissions not granted'), detail: msg('Connect again and allow every Page permission NADIA asks for.') },
  rate_limited: { title: msg('Facebook rate limit reached'), detail: msg('Wait a few minutes and try again.') },
  provider_unavailable: { title: msg('Facebook is unavailable'), detail: msg('Facebook did not respond in time. Try again shortly.') },
  integration_disabled: { title: msg('Facebook is not set up'), detail: msg('The server has no Facebook app settings yet.') },
  no_pages: {
    title: msg('No Facebook Page selected'),
    detail: msg('Connect again and choose the Eko Page when Facebook asks.'),
  },
  not_configured: {
    title: msg('Facebook is not set up'),
    detail: msg('The server has no Facebook app settings yet.'),
  },
};

/**
 * A 409 `facebook_token_expired` / `facebook_permission_missing` / `facebook_page_not_connected` means the server just
 * changed the Page's status: refetch it so the screens switch to the right state.
 */
export function refreshOnPageStateError(e: unknown) {
  const code = e instanceof ApiError ? e.code : undefined;
  if (code === 'facebook_token_expired' || code === 'facebook_permission_missing' || code === 'facebook_page_not_connected') invalidateQueries('facebook:status');
}

/** One shared status query for every Facebook screen. */
export function useFacebookPage() {
  const status = useQuery('facebook:status', facebookService.status, {
    isEmpty: () => false,
  });
  const page = status.data ? pickPage(status.data) : undefined;
  const state = status.data ? facebookUiState(status.data) : undefined;
  return { status, page, state };
}

/** "Oct 11, 2026, 14:05" in the viewer's locale; '—' for null. */
export function formatFbDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}
