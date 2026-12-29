import type { InstagramWebhookChange } from '@/types/instagram';
import { ApiError, apiClient } from '@/lib/api/client';
import { fromSource, mutateSource, NotFoundError } from '@/lib/api/source';
import { msg } from '@/i18n/I18nContext';
import type {
  ConversationDetail,
  ConversationPage,
  ImportStatus,
  MessagingPlatform,
  MessagingStatus,
  OpsStatus,
  ReplyDraft,
  SendResult,
  WebhookEventPage,
  WebhookEventStatus,
  WebhookStatus,
} from '@/types/messaging';

/**
 * Messenger + Instagram Direct inbox (P1-1) and webhook operations (P1-23).
 *
 * Demo mode shows two clearly synthetic conversations and never sends anything: the demonstration workspace refuses
 * every reply, exactly as the server does (`demo_workspace`). Api mode shows only what the server stored for this
 * workspace. Replies are always typed or confirmed by a person; an AI draft only fills the composer.
 */

const hoursAgo = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();

const demoConversations = (): ConversationDetail[] => [
  {
    conversation: {
      id: 'mcv_demo0001', platform: 'instagram', accountRef: 'igc_demo', participantName: 'Sample customer A', lastMessageAt: hoursAgo(1),
      lastInboundAt: hoursAgo(1), unreadCount: 1, window: { open: true, tag: null, endsAt: hoursAgo(-23), reason: null },
    },
    messages: [
      { id: 'msg_demo01', direction: 'inbound', origin: 'customer', text: 'Sample message: how do I become a Bank Sakhi?', status: 'received',
        sentAt: hoursAgo(1), messageTag: null, failureCode: null, failureMessage: null, hasAttachments: false, attachmentTypes: [] },
    ],
  },
  {
    conversation: {
      id: 'mcv_demo0002', platform: 'facebook', accountRef: 'fbpg_demo', participantName: 'Sample customer B', lastMessageAt: hoursAgo(30),
      lastInboundAt: hoursAgo(30), unreadCount: 0, window: { open: false, tag: null, endsAt: hoursAgo(6), reason: 'outside_window' },
    },
    messages: [
      { id: 'msg_demo02', direction: 'inbound', origin: 'customer', text: 'Sample message: is there a centre near me?', status: 'received',
        sentAt: hoursAgo(30), messageTag: null, failureCode: null, failureMessage: null, hasAttachments: false, attachmentTypes: [] },
    ],
  },
];

const demoStatus: MessagingStatus = {
  enabled: false, readOnly: false, demoWorkspace: true, humanAgentApproved: false, aiDraftsAvailable: false, aiDraftsReason: 'demo',
  canReply: false,
};

function demoRefusal(): never {
  throw new ApiError(msg('The demonstration workspace never sends messages.'), 409, 'demo_workspace');
}

/** A fresh idempotency key per typed reply: the same key is re-sent on a retry, so a double click never sends twice. */
export function newIdempotencyKey(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return `ui-${Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')}`;
}

/** The server's refusal reason (`error.details.reason`), when the error is one. */
export function refusalReason(err: unknown): string | undefined {
  if (!(err instanceof ApiError)) return undefined;
  const details = (err.body as { error?: { details?: { reason?: string } } } | undefined)?.error?.details;
  return details?.reason ?? err.code;
}

export interface ConversationFilters {
  platform?: MessagingPlatform | '';
  unread?: boolean;
  page?: number;
}

export interface WebhookEventFilters {
  source?: MessagingPlatform | '';
  field?: string;
  status?: WebhookEventStatus | '';
  page?: number;
}

function query(params: Record<string, string | number | boolean | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '' && v !== false) q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : '';
}

export const messagingService = {
  status: () => fromSource<MessagingStatus>(() => demoStatus, '/messaging/status'),

  conversations: (f: ConversationFilters = {}) =>
    fromSource<ConversationPage>(() => {
      const items = demoConversations()
        .map((d) => d.conversation)
        .filter((c) => (!f.platform || c.platform === f.platform) && (!f.unread || c.unreadCount > 0));
      return { items, total: items.length, unreadTotal: items.reduce((n, c) => n + c.unreadCount, 0), page: 1, pageSize: 50 };
    }, `/messaging/conversations${query({ platform: f.platform, unread: f.unread, page: f.page })}`),

  unreadTotal: async () => (await messagingService.conversations({ unread: true })).unreadTotal,

  conversation: (id: string) =>
    fromSource<ConversationDetail>(() => {
      const found = demoConversations().find((d) => d.conversation.id === id);
      if (!found) throw new NotFoundError('Conversation', id);
      return found;
    }, `/messaging/conversations/${encodeURIComponent(id)}`),

  markRead: (id: string) =>
    mutateSource(() => demoConversations().find((d) => d.conversation.id === id)?.conversation ?? demoRefusal(), {
      method: 'post', path: `/messaging/conversations/${encodeURIComponent(id)}/read`,
    }),

  send: (id: string, text: string, idempotencyKey: string, origin: 'staff' | 'ai_draft') =>
    mutateSource<SendResult>(demoRefusal, {
      method: 'post', path: `/messaging/conversations/${encodeURIComponent(id)}/messages`, body: { text, idempotencyKey, origin },
    }),

  draft: (id: string) =>
    mutateSource<ReplyDraft>(demoRefusal, { method: 'post', path: `/messaging/conversations/${encodeURIComponent(id)}/draft` }),

  /** The latest import of old conversations (demo: none, and starting one is refused like every demo write). */
  importStatus: () => fromSource<ImportStatus>(() => ({ run: null, deduplicated: false }), '/messaging/import'),

  startImport: () =>
    mutateSource<ImportStatus>(() => {
      throw new ApiError(msg('The demonstration workspace never reads conversations from Meta.'), 409, 'demo_workspace');
    }, { method: 'post', path: '/messaging/import' }),

  // ------------------------------------------------------------------ P1-23 (Owner / Admin)
  webhookEvents: (f: WebhookEventFilters = {}) =>
    fromSource<WebhookEventPage>(
      () => ({ items: [], total: 0, page: 1, pageSize: 50, counts: {}, retentionDays: 30 }),
      `/webhooks/events${query({ source: f.source, field: f.field, status: f.status, page: f.page })}`,
    ),

  /** Unified-login Instagram accounts only (the server refuses the others, and a shared account on unsubscribe). */
  subscribeInstagram: (connectionId: string) =>
    apiClient.post<InstagramWebhookChange>(`/integrations/instagram/accounts/${encodeURIComponent(connectionId)}/webhooks/subscribe`),
  unsubscribeInstagram: (connectionId: string) =>
    apiClient.post<InstagramWebhookChange>(`/integrations/instagram/accounts/${encodeURIComponent(connectionId)}/webhooks/unsubscribe`),

  webhookStatus: () => fromSource<WebhookStatus>(() => ({ subscriptions: [], messagingEnabled: false }), '/webhooks/status'),

  opsStatus: () => fromSource<OpsStatus>(() => ({ generatedAt: new Date().toISOString(), background: { configured: false, workerLastSeen: null, schedulerLastSeen: null, appRateLimitPausedUntil: null } }), '/ops/status'),
};
