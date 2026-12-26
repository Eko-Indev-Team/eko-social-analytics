import { defaultNotificationPreferences, notifications } from '@/data/notifications';
import { fromSource, mutateSource } from '@/lib/api/source';
import type { MemberNotificationPreferences, NotificationItem, NotificationPreferences } from '@/types/notifications';

export const NOTIFICATIONS_PAGE_SIZE = 50;

/**
 * Query keys used with this service must start with "notifications" so that
 * invalidateQueries('notifications') refreshes the header bell badge (`notifications:unread`) too.
 * Demo mode keeps preferences in memory. In api mode the server stores them; e-mail is sent only when the server
 * reports it available (NOTIFICATIONS_EMAIL_ENABLED + SMTP) and the member switched it on.
 */
const store: NotificationItem[] = structuredClone(notifications);
let preferences: NotificationPreferences = structuredClone(defaultNotificationPreferences);
let myPreferences: MemberNotificationPreferences = {
  categories: { campaigns: true, leads: true, content: true, account: true, ai: true, reports: true, security: true, system: true },
  mandatory: ['security'],
  workspaceOff: [],
  email: { enabled: false, available: false, unavailableReason: 'disabled' },
};

export const notificationService = {
  /** One page, newest first: the member's own notifications plus the workspace's shared ones. */
  list: (page = 1) =>
    fromSource(
      () => store.slice((page - 1) * NOTIFICATIONS_PAGE_SIZE, page * NOTIFICATIONS_PAGE_SIZE),
      page === 1 ? '/notifications' : `/notifications?page=${page}&pageSize=${NOTIFICATIONS_PAGE_SIZE}`,
    ),

  unreadCount: () => fromSource(() => store.filter((n) => !n.read).length, '/notifications/unread-count'),

  setRead: (id: string, read: boolean) =>
    mutateSource(
      () => {
        const found = store.find((n) => n.id === id);
        if (found) found.read = read;
        return found;
      },
      { method: 'patch', path: `/notifications/${id}`, body: { read } },
    ),

  markAllRead: () =>
    mutateSource(
      () => {
        store.forEach((n) => (n.read = true));
        return store.length;
      },
      { method: 'post', path: '/notifications/mark-all-read' },
    ),

  /** Removes a notification from the in-memory inbox. */
  dismiss: (id: string) =>
    mutateSource(
      () => {
        const idx = store.findIndex((n) => n.id === id);
        if (idx >= 0) store.splice(idx, 1);
        return { id };
      },
      { method: 'delete', path: `/notifications/${id}` },
    ),

  getPreferences: () => fromSource(() => preferences, '/notifications/preferences'),

  getMyPreferences: () => fromSource(() => myPreferences, '/notifications/preferences/me'),

  saveMyPreferences: (next: { categories: Partial<MemberNotificationPreferences['categories']>; emailEnabled: boolean }) =>
    mutateSource(
      () => {
        myPreferences = { ...myPreferences, categories: { ...myPreferences.categories, ...next.categories }, email: { ...myPreferences.email, enabled: next.emailEnabled } };
        return myPreferences;
      },
      { method: 'put', path: '/notifications/preferences/me', body: next },
    ),

  savePreferences: (next: NotificationPreferences) =>
    mutateSource(
      () => {
        preferences = structuredClone(next);
        return preferences;
      },
      { method: 'put', path: '/notifications/preferences', body: next },
    ),
};
