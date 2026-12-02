import { apiClient } from '@/lib/api/client';
import { config } from '@/lib/config';
import type { AuthMe, AuthSessionInfo, InvitationPreview, WorkspaceMemberLoginActivity } from '@/types/auth';

/** Sign-in methods offered by the server (GET /auth/providers, public). */
export interface AuthProviders {
  password: boolean;
  google: boolean;
  passwordReset: boolean;
  signup: boolean;
}

/**
 * Authentication calls (api mode only — demo mode has no accounts). The session is an HttpOnly cookie
 * set by the server; nothing here stores credentials in the browser.
 */
export const authService = {
  me: () => apiClient.get<AuthMe>('/auth/me'),
  login: (email: string, password: string) => apiClient.post<AuthMe>('/auth/login', { email, password }),
  signup: (name: string, email: string, password: string) =>
    apiClient.post<{ status: 'pending'; message: string }>('/auth/signup', {
      name,
      email,
      password,
    }),
  logout: () => apiClient.post<void>('/auth/logout'),
  changePassword: (currentPassword: string, newPassword: string) =>
    apiClient.post<{ revokedSessions: number }>('/auth/password', {
      currentPassword,
      newPassword,
    }),
  sessions: () => apiClient.get<AuthSessionInfo[]>('/auth/sessions'),
  workspaceMemberLoginActivity: () => apiClient.get<WorkspaceMemberLoginActivity[]>('/auth/workspace/member-login-activity'),
  revokeSession: (id: string) => apiClient.delete<void>(`/auth/sessions/${encodeURIComponent(id)}`),
  revokeOtherSessions: () => apiClient.post<{ revoked: number }>('/auth/sessions/revoke-others'),
  previewInvitation: (token: string) => apiClient.post<InvitationPreview>('/auth/invitations/preview', { token }),
  acceptInvitation: (token: string, password: string, name?: string) =>
    apiClient.post<AuthMe>('/auth/invitations/accept', {
      token,
      password,
      ...(name ? { name } : {}),
    }),
  providers: () => apiClient.get<AuthProviders>('/auth/providers'),
  /** Full-page navigation target that starts Google sign-in (the server redirects to Google). */
  googleStartUrl: (mode: 'login' | 'signup', next?: string) =>
    `${config.apiBaseUrl}/auth/google/start?${new URLSearchParams({ mode, ...(next ? { next } : {}) }).toString()}`,
  forgotPassword: (email: string) => apiClient.post<{ status: string; message: string }>('/auth/password/forgot', { email }),
  checkResetToken: (token: string) => apiClient.post<{ valid: boolean }>('/auth/password/reset/check', { token }),
  resetPassword: (token: string, newPassword: string) =>
    apiClient.post<{ status: string; message: string }>('/auth/password/reset', { token, newPassword }),
};
