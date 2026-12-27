/** Notifications Inbox entities. (Owned by the Notifications screen.) */
export type NotificationCategory = 'campaigns' | 'leads' | 'content' | 'account' | 'ai' | 'reports' | 'security' | 'system';
export type NotificationPriority = 'urgent' | 'high' | 'standard';
export type NotificationGroup = 'today' | 'earlier' | 'yesterday' | 'week';
export type NotificationTone = 'amber' | 'emerald' | 'ai' | 'sky' | 'slate';

export interface NotificationTag {
  label: string;
  tone?: NotificationTone;
}

export interface NotificationAction {
  label: string;
  /** In-app route; `download-report` builds the report CSV client-side. */
  href?: string;
  kind?: 'link' | 'download-report' | 'dismiss' | 'details';
  icon?: string;
}

export interface NotificationItem {
  id: string;
  category: NotificationCategory;
  priority: NotificationPriority;
  title: string;
  body: string;
  /** Phrases inside `body` rendered in bold. */
  emphasis?: string[];
  /** Quoted comment text inside `body`, rendered italic. */
  quote?: string;
  /** Relative time label as designed, e.g. "14m ago". */
  timeLabel: string;
  /** Full timestamp for the detail modal. */
  timestampLabel: string;
  group: NotificationGroup;
  read: boolean;
  /** In-app route to open when the notification is clicked. */
  href?: string;
  icon: string;
  tone: NotificationTone;
  badge: { label: string; tone: NotificationTone; icon?: string; dot?: boolean };
  tags: NotificationTag[];
  primaryAction: NotificationAction;
  secondaryAction?: NotificationAction;
  /** Rows of the "Inspect Detail" modal metadata box. */
  meta: Array<{ label: string; value: string; tone?: NotificationTone }>;
  /** Related report id for `download-report` actions. */
  reportId?: string;
  /** Real (server-created) notifications only: creation time (IST ISO), whose it is and what produced it. */
  createdAt?: string;
  scope?: 'personal' | 'workspace';
  eventType?: string;
  entityType?: string;
  entityId?: string;
}

/** The signed-in member's own notification choices (GET/PUT /notifications/preferences/me). */
export interface MemberNotificationPreferences {
  categories: Record<NotificationCategory, boolean>;
  /** Categories that cannot be switched off (security). */
  mandatory: NotificationCategory[];
  /** Categories switched off for the whole workspace in Settings. */
  workspaceOff: NotificationCategory[];
  email: { enabled: boolean; available: boolean; unavailableReason?: 'disabled' | 'smtp_not_configured' | null };
}

export interface NotificationPreferences {
  channels: { inApp: boolean; emailDigest: boolean };
  thresholds: { tokenExpiryDays: number; leadScore: 'high' | 'medium' | 'any'; sentimentSpikePct: number };
  /** Workspace switches; `security` / `system` are optional (missing = on; security is always on). */
  categories: Record<Exclude<NotificationCategory, 'security' | 'system'>, boolean> & Partial<Record<'security' | 'system', boolean>>;
}
