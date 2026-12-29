/** P1-1 messaging inbox and P1-23 webhook operations — the shapes of `/messaging/*` and `/webhooks/{events,status}`. */

export type MessagingPlatform = 'facebook' | 'instagram';

export interface MessagingStatus {
  enabled: boolean;
  readOnly: boolean;
  demoWorkspace: boolean;
  humanAgentApproved: boolean;
  aiDraftsAvailable: boolean;
  aiDraftsReason: string | null;
  canReply: boolean;
}

/** `/messaging/import`: the latest import of old conversations (Meta's Conversations API), `run` null before the first. */
export type ImportRunStatus = 'queued' | 'running' | 'succeeded' | 'failed';

export interface ImportAccountResult {
  platform: MessagingPlatform;
  accountRef: string;
  status: string;
  conversations: number;
  messagesSaved: number;
}

export interface ImportRun {
  id: string;
  status: ImportRunStatus;
  queuedAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  counts: {
    accounts: ImportAccountResult[];
    conversations: number;
    messagesSaved: number;
    duplicates: number;
    skipped: number;
    capped: boolean;
  };
  errorCode: string | null;
  errorMessage: string | null;
}

export interface ImportStatus {
  run: ImportRun | null;
  deduplicated: boolean;
}

export interface ReplyWindow {
  open: boolean;
  tag: string | null;
  endsAt: string | null;
  reason: 'no_customer_message' | 'outside_window' | string | null;
}

export interface Conversation {
  id: string;
  platform: MessagingPlatform;
  accountRef: string;
  participantName: string | null;
  lastMessageAt: string | null;
  lastInboundAt: string | null;
  unreadCount: number;
  window: ReplyWindow;
}

export interface ConversationPage {
  items: Conversation[];
  total: number;
  unreadTotal: number;
  page: number;
  pageSize: number;
}

export type MessageStatus = 'received' | 'sending' | 'sent' | 'failed' | 'unknown';

export interface InboxMessage {
  id: string;
  direction: 'inbound' | 'outbound';
  origin: 'customer' | 'staff' | 'ai_draft' | 'page_echo';
  text: string | null;
  status: MessageStatus;
  sentAt: string;
  messageTag: string | null;
  failureCode: string | null;
  failureMessage: string | null;
  hasAttachments: boolean;
  attachmentTypes: string[];
}

export interface ConversationDetail {
  conversation: Conversation;
  messages: InboxMessage[];
}

export interface SendResult {
  message: InboxMessage;
  conversation: Conversation;
}

export interface ReplyDraft {
  text: string;
  uncertainty: string;
  injectionSuspected: boolean;
  requiresHumanSend: true;
}

export type WebhookEventStatus = 'queued' | 'processing' | 'retrying' | 'processed' | 'ignored' | 'failed';

export interface WebhookEvent {
  id: string;
  source: MessagingPlatform;
  object: string;
  field: string;
  status: WebhookEventStatus;
  attempts: number;
  resultCode: string | null;
  errorMessage: string | null;
  receivedAt: string;
  processedAt: string | null;
  nextAttemptAt: string | null;
}

export interface WebhookEventPage {
  items: WebhookEvent[];
  total: number;
  page: number;
  pageSize: number;
  counts: Record<string, number>;
  retentionDays: number;
}

export interface WebhookSubscription {
  source: MessagingPlatform;
  endpointConfigured: boolean;
  account: string | null;
  accountLabel: string | null;
  subscribedFields: string[];
  messagingFieldSubscribed: boolean;
  canSubscribe: boolean;
  refusal: string | null;
  refusalMessage: string | null;
}

export interface WebhookStatus {
  subscriptions: WebhookSubscription[];
  messagingEnabled: boolean;
}

export interface OpsStatus {
  generatedAt: string;
  background: { configured: boolean; workerLastSeen: string | null; schedulerLastSeen: string | null; appRateLimitPausedUntil: string | null };
}
