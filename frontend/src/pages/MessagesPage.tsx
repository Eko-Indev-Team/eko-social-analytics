import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { DemoBadge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Checkbox, SegmentedControl } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { PlatformBadge } from '@/components/ui/Platform';
import { EmptyState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useMutation } from '@/hooks/useMutation';
import { invalidateQueries, useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import { messagingService, newIdempotencyKey, refusalReason } from '@/services/messaging';
import type { Conversation, ImportRun, InboxMessage, MessagingPlatform, MessagingStatus } from '@/types/messaging';

type PlatformFilter = '' | MessagingPlatform;

const MAX_TEXT: Record<MessagingPlatform, number> = { facebook: 2000, instagram: 1000 };

/** Server refusal reasons (`error.details.reason` / `error.code`) → what the person can do about it. */
const REFUSALS: Record<string, string> = {
  messaging_disabled: msg('Messaging is switched off on this server (MESSAGING_ENABLED). Nothing was sent.'),
  demo_workspace: msg('The demonstration workspace never sends messages.'),
  integration_read_only: msg('NADIA is in read-only integration mode, so nothing is sent to Meta.'),
  outside_window: msg("Meta's reply window has closed: the customer has to write again before you can reply."),
  no_customer_message: msg('A business cannot start a conversation: wait for the customer to write first.'),
  credential_unusable: msg('The connected account cannot send messages. Reconnect it with the messaging permission.'),
  integration_not_configured: msg('Meta is not configured on this server.'),
  ai_disabled: msg('AI is switched off on this server.'),
  processing_not_approved: msg('AI drafts are off: customer messages may not be sent to the AI provider until that is approved.'),
  ai_draft_unavailable: msg('The AI draft is not available right now. Write the reply yourself.'),
  messaging_import_unavailable: msg('Background jobs are not running on this server, so the import cannot start.'),
};

/** Why an import of old conversations stopped (`errorCode`) or skipped an account (`counts.accounts[].status`). */
const IMPORT_REASONS: Record<string, string> = {
  messaging_disabled: msg('Messaging is switched off on this server (MESSAGING_ENABLED).'),
  demo_workspace: msg('The demonstration workspace never reads conversations from Meta.'),
  rate_limited: msg("Meta's rate limit was reached. What was read so far is saved; start the import again later."),
  worker_lost: msg('The import stopped unexpectedly. What was read so far is saved; start it again.'),
  internal_error: msg('The import failed unexpectedly. What was read so far is saved; start it again.'),
  scope_missing: msg('Reconnect with the messaging permission.'),
  no_linked_page: msg('No Facebook Page linked to this Instagram account was found. Link the Page to the account in Meta Business Suite, then reconnect.'),
  token_invalid: msg('The connection has expired. Reconnect it.'),
  token_expired: msg('The connection has expired. Reconnect it.'),
  token_unreadable: msg('The connection has expired. Reconnect it.'),
  permission_denied: msg('Meta refused access to these conversations.'),
  provider_unavailable: msg('Meta did not answer. Try again later.'),
  not_configured: msg('Meta is not configured on this server.'),
};

const STATUS_LABEL: Record<InboxMessage['status'], string> = {
  received: msg('Received'),
  sending: msg('Sending'),
  sent: msg('Sent'),
  failed: msg('Not sent'),
  unknown: msg('Delivery unknown'),
};

function time(iso: string | null) {
  return iso ? new Date(iso).toLocaleString() : '—';
}

/** Why replies are unavailable everywhere (flag, read-only, demo, role) — shown above the inbox. */
function ModeNotice({ status, canReplyRole }: { status: MessagingStatus; canReplyRole: boolean }) {
  const t = useT();
  const notes: string[] = [];
  if (status.demoWorkspace) notes.push(t('Sample conversations. The demonstration workspace never sends messages.'));
  if (!status.enabled) notes.push(t('Messaging is switched off on this server: new messages are not fetched and replies are not sent.'));
  if (status.readOnly) notes.push(t('NADIA is in read-only integration mode: you can read conversations, but replies are not sent.'));
  if (!canReplyRole) notes.push(t('Your role can read conversations but not reply.'));
  if (!notes.length) return null;
  // Theme tokens (the warning tone of <Notice>): the old amber-900 text turned pale in the light theme and was unreadable.
  return (
    <div role="status" className="rounded-lg border border-status-paused/30 bg-status-paused-subtle px-4 py-3 text-body-sm text-text-primary space-y-1">
      {notes.map((n) => (
        <p key={n} className="flex items-start gap-2">
          <Icon name="info" className="text-[1rem] mt-0.5 text-status-paused" />
          <span>{n}</span>
        </p>
      ))}
    </div>
  );
}

/** "Import old conversations": reads Meta's history in the background; old chats are never marked unread or answered. */
function ImportPanel({ status }: { status: MessagingStatus }) {
  const t = useT();
  const toast = useToast();
  const query = useQuery('messaging:import', messagingService.importStatus);
  const [error, setError] = useState<string | null>(null);
  const run: ImportRun | null | undefined = query.data?.run;
  const active = run?.status === 'queued' || run?.status === 'running';
  const blockedReason = status.demoWorkspace
    ? t(IMPORT_REASONS.demo_workspace)
    : !status.enabled
      ? t('Messaging is switched off on this server (MESSAGING_ENABLED), so old conversations cannot be imported.')
      : null;

  // Poll while the job runs; when it ends, refresh the conversation list (the imported chats appear there).
  const wasActive = useRef(false);
  useEffect(() => {
    if (!active) {
      if (wasActive.current) invalidateQueries('messaging:list');
      wasActive.current = false;
      return undefined;
    }
    wasActive.current = true;
    const timer = setTimeout(() => query.refetch(), 3000);
    return () => clearTimeout(timer);
  }, [active, run?.id, run?.status, query.data]);

  const start = useMutation(() => messagingService.startImport(), {
    invalidate: ['messaging:import'],
    onSuccess: () => {
      setError(null);
      toast({ tone: 'success', title: t('Import started') });
    },
    onError: (err) => {
      const reason = refusalReason(err);
      setError(reason && (REFUSALS[reason] || IMPORT_REASONS[reason]) ? t(REFUSALS[reason] ?? IMPORT_REASONS[reason]) : err.message);
    },
  });

  const counts = run?.counts;
  return (
    <section aria-label={t('Old conversations')} className="flex flex-wrap items-start gap-3">
      <div className="min-w-0 flex-1 text-body-sm">
        <p className="text-text-secondary">
          {t('Bring in conversations from before NADIA was connected (Meta keeps the 20 newest messages of each). They are not marked unread and no agent answers them.')}
        </p>
        {run && (
          <p role="status" className="mt-1 text-text-primary">
            {active
              ? t('Importing old conversations…')
              : run.status === 'succeeded'
                ? t('Last import: {conversations} conversations, {saved} messages saved, {duplicates} already here.', {
                    conversations: counts?.conversations ?? 0, saved: counts?.messagesSaved ?? 0, duplicates: counts?.duplicates ?? 0,
                  })
                : t('Last import stopped: {reason}', { reason: t(IMPORT_REASONS[run.errorCode ?? ''] ?? IMPORT_REASONS.internal_error) })}
            {!active && counts?.capped && <> {t('More conversations are left at Meta; run it again to continue.')}</>}
          </p>
        )}
        {!active &&
          counts?.accounts
            .filter((a) => a.status !== 'imported' && a.status !== 'capped')
            .map((a) => (
              <p key={`${a.platform}:${a.accountRef}`} className="mt-1 text-label-sm text-text-secondary">
                {t('{platform} account skipped: {reason}', {
                  platform: a.platform === 'facebook' ? t('Facebook') : t('Instagram'),
                  reason: t(IMPORT_REASONS[a.status] ?? IMPORT_REASONS.provider_unavailable),
                })}
              </p>
            ))}
        {blockedReason && <p className="mt-1 text-label-sm text-text-secondary">{blockedReason}</p>}
        {error && (
          <p role="alert" className="mt-1 text-body-sm text-status-error">
            {error}
          </p>
        )}
      </div>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        icon="history"
        disabled={Boolean(blockedReason) || active || start.isPending}
        title={blockedReason ?? undefined}
        onClick={() => start.mutate()}
      >
        {active || start.isPending ? t('Importing…') : t('Import old conversations')}
      </Button>
    </section>
  );
}

function ConversationRow({ c, active, onSelect }: { c: Conversation; active: boolean; onSelect: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={active ? 'true' : undefined}
      className={cn('w-full text-left px-3 py-2.5 rounded-md border flex items-center gap-3', active ? 'border-gold bg-gold/10' : 'border-transparent hover:bg-surface-muted')}
    >
      <PlatformBadge platform={c.platform} iconOnly />
      <span className="min-w-0 flex-1">
        <span className={cn('block truncate text-body-sm', c.unreadCount ? 'font-bold text-text-primary' : 'text-text-secondary')}>
          {c.participantName || t('Unknown customer')}
        </span>
        <span className="block text-label-sm text-text-tertiary">{time(c.lastMessageAt)}</span>
      </span>
      {c.unreadCount > 0 && (
        <span className="font-mono-code text-[0.625rem] font-bold px-2 py-0.5 rounded-full bg-emerald-700 text-white" aria-label={t('{count} unread', { count: c.unreadCount })}>
          {c.unreadCount}
        </span>
      )}
    </button>
  );
}

function Bubble({ m }: { m: InboxMessage }) {
  const t = useT();
  const mine = m.direction === 'outbound';
  return (
    <li className={cn('flex', mine ? 'justify-end' : 'justify-start')}>
      <div className={cn('max-w-[75%] rounded-lg px-3 py-2 text-body-sm', mine ? 'bg-navy text-white' : 'bg-surface-muted text-text-primary')}>
        {m.text && <p className="whitespace-pre-wrap break-words">{m.text}</p>}
        {m.hasAttachments && <p className="italic opacity-80">{t('Attachment: {types}', { types: m.attachmentTypes.join(', ') || '—' })}</p>}
        <p className={cn('mt-1 text-[0.6875rem] flex flex-wrap gap-x-2', mine ? 'text-slate-300' : 'text-text-tertiary')}>
          <span>{time(m.sentAt)}</span>
          {mine && <span>{t(STATUS_LABEL[m.status])}</span>}
          {m.origin === 'ai_draft' && <span>{t('AI draft, sent by a person')}</span>}
          {m.origin === 'page_echo' && <span>{t('Sent outside NADIA')}</span>}
          {m.messageTag === 'HUMAN_AGENT' && <span>{t('Human agent tag')}</span>}
        </p>
        {(m.status === 'failed' || m.status === 'unknown') && (
          <p role="alert" className="mt-1 text-[0.75rem] text-amber-200">
            {m.status === 'unknown'
              ? t('Meta did not confirm this message. It may have been delivered; it is not retried automatically.')
              : m.failureMessage || t('Meta refused this message.')}
          </p>
        )}
      </div>
    </li>
  );
}

function Composer({ conversation, status, canReplyRole }: { conversation: Conversation; status: MessagingStatus; canReplyRole: boolean }) {
  const t = useT();
  const toast = useToast();
  const [text, setText] = useState('');
  const [fromDraft, setFromDraft] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  // One key per composed reply: a retry of the same reply re-uses it, so the server never sends it twice.
  const key = useRef(newIdempotencyKey());
  const max = MAX_TEXT[conversation.platform];
  const replyWindow = conversation.window;
  const blocked = !status.canReply || !canReplyRole || !replyWindow.open;

  const reset = () => {
    setText('');
    setFromDraft(false);
    key.current = newIdempotencyKey();
  };

  const send = useMutation((body: string) => messagingService.send(conversation.id, body, key.current, fromDraft ? 'ai_draft' : 'staff'), {
    invalidate: ['messaging:'],
    onSuccess: (result) => {
      reset();
      if (result.message.status === 'sent') {
        setNotice(null);
        toast({ tone: 'success', title: t('Reply sent') });
      } else setNotice(t('The reply was not sent. See the message for the reason.'));
    },
    onError: (err) => {
      const reason = refusalReason(err);
      setNotice(reason && REFUSALS[reason] ? t(REFUSALS[reason]) : err.message);
    },
  });
  const draft = useMutation(() => messagingService.draft(conversation.id), {
    onSuccess: (d) => {
      setText(d.text);
      setFromDraft(true);
      key.current = newIdempotencyKey();
      setNotice(d.injectionSuspected ? t('The conversation contains instructions aimed at the AI. Check this draft carefully.') : null);
    },
    onError: (err) => {
      const reason = refusalReason(err);
      setNotice(reason && REFUSALS[reason] ? t(REFUSALS[reason]) : err.message);
    },
  });

  return (
    <form
      className="border-t border-border-subtle pt-3 space-y-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim() && !blocked) send.mutate(text.trim());
      }}
    >
      {!replyWindow.open && (
        <p role="status" className="text-body-sm text-amber-800">
          {t(REFUSALS[replyWindow.reason ?? 'outside_window'] ?? REFUSALS.outside_window)}
        </p>
      )}
      {replyWindow.open && replyWindow.tag === 'HUMAN_AGENT' && (
        <p className="text-label-sm text-text-secondary">{t('Outside 24 hours: this reply is sent with the human agent tag (a person replying).')}</p>
      )}
      <label className="block">
        <span className="sr-only">{t('Reply')}</span>
        <textarea
          value={text}
          maxLength={max}
          rows={3}
          disabled={blocked || send.isPending}
          onChange={(e) => {
            setText(e.target.value);
            key.current = newIdempotencyKey();
          }}
          placeholder={blocked ? t('Replies are not available for this conversation.') : t('Write a reply…')}
          className="w-full rounded-md border border-border-strong bg-surface-card px-3 py-2 text-body-sm disabled:opacity-60"
        />
      </label>
      {fromDraft && <p className="text-label-sm text-ai-accent">{t('AI draft: read and edit it. Nothing is sent until you press Send.')}</p>}
      {notice && (
        <p role="alert" className="text-body-sm text-status-error">
          {notice}
        </p>
      )}
      <div className="flex items-center gap-2">
        <span className="text-label-sm text-text-tertiary tnum">
          {text.length}/{max}
        </span>
        <Button
          type="button"
          variant="ai"
          size="sm"
          icon="auto_awesome"
          className="ml-auto"
          disabled={blocked || !status.aiDraftsAvailable || draft.isPending}
          title={!status.aiDraftsAvailable && status.aiDraftsReason ? t(REFUSALS[status.aiDraftsReason] ?? REFUSALS.ai_draft_unavailable) : undefined}
          onClick={() => draft.mutate()}
        >
          {draft.isPending ? t('Drafting…') : t('Suggest a reply')}
        </Button>
        <Button type="submit" variant="primary" size="sm" icon="send" disabled={blocked || !text.trim() || send.isPending}>
          {send.isPending ? t('Sending…') : t('Send')}
        </Button>
      </div>
    </form>
  );
}

function Thread({ id, status, canReplyRole }: { id: string; status: MessagingStatus; canReplyRole: boolean }) {
  const t = useT();
  const detail = useQuery(`messaging:conversation:${id}`, () => messagingService.conversation(id));
  const unread = detail.data?.conversation.unreadCount ?? 0;
  const markRead = useMutation(() => messagingService.markRead(id), { onSuccess: () => invalidateQueries('messaging:list'), onError: () => undefined });
  useEffect(() => {
    if (unread > 0 && !isDemoMode) markRead.mutate();
  }, [id, unread]);

  return (
    <QueryState query={detail} loading={<Skeleton className="h-96" />}>
      {({ conversation, messages }) => (
        <div className="flex flex-col h-full gap-3">
          <div className="flex items-center gap-2">
            <PlatformBadge platform={conversation.platform} />
            <h2 className="font-heading text-headline-sm text-text-primary truncate">{conversation.participantName || t('Unknown customer')}</h2>
            <span className="ml-auto text-label-sm text-text-tertiary">
              {conversation.window.open && conversation.window.endsAt
                ? t('Reply window open until {time}', { time: time(conversation.window.endsAt) })
                : t('Reply window closed')}
            </span>
          </div>
          <ul className="flex-1 space-y-2 overflow-y-auto custom-scrollbar min-h-[16rem] max-h-[28rem] pr-1" aria-label={t('Messages')}>
            {messages.map((m) => (
              <Bubble key={m.id} m={m} />
            ))}
          </ul>
          <Composer key={conversation.id} conversation={conversation} status={status} canReplyRole={canReplyRole} />
        </div>
      )}
    </QueryState>
  );
}

/** P1-1 unified inbox: Messenger and Instagram Direct conversations of this workspace, replies sent only by a person. */
export default function MessagesPage() {
  const t = useT();
  useDocumentTitle(t('Messages'));
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [platform, setPlatform] = useState<PlatformFilter>('');
  const [unreadOnly, setUnreadOnly] = useState(false);
  const selected = params.get('conversation');
  const allowed = can('messages:read');
  const status = useQuery('messaging:status', messagingService.status, { enabled: allowed });
  const list = useQuery(`messaging:list:${platform}:${unreadOnly}`, () => messagingService.conversations({ platform, unread: unreadOnly }), {
    enabled: allowed,
    isEmpty: (p) => p.items.length === 0,
  });
  const platformOptions = useMemo(
    () => [
      { value: '' as PlatformFilter, label: t('All') },
      { value: 'facebook' as PlatformFilter, label: t('Facebook') },
      { value: 'instagram' as PlatformFilter, label: t('Instagram') },
    ],
    [t],
  );
  const select = (id: string) => {
    const p = new URLSearchParams(params);
    p.set('conversation', id);
    setParams(p, { replace: true });
  };

  if (!allowed) {
    return <EmptyState icon="lock" title={t('Messages are not available for your role')} description={t('Ask an Owner or Admin for access.')} />;
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Messages')}
        titleAddon={isDemoMode ? <DemoBadge /> : undefined}
        description={t('Messenger and Instagram Direct conversations of this workspace. Every reply is written or approved and sent by a person.')}
      />
      {status.data && <ModeNotice status={status.data} canReplyRole={can('messages:reply')} />}
      {status.data && can('messages:reply') && (
        <Card className="p-4">
          <ImportPanel status={status.data} />
        </Card>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <SegmentedControl ariaLabel={t('Platform')} options={platformOptions} value={platform} onChange={setPlatform} />
        <Checkbox checked={unreadOnly} onChange={setUnreadOnly} label={t('Unread only')} />
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="p-3 lg:col-span-1">
          <QueryState
            query={list}
            loading={<Skeleton className="h-64" />}
            empty={<EmptyState icon="forum" title={t('No conversations yet')} description={t('When a customer writes to a connected Page or Instagram account, the conversation appears here.')} />}
          >
            {(page) => (
              <nav aria-label={t('Conversations')} className="space-y-1">
                {page.items.map((c) => (
                  <ConversationRow key={c.id} c={c} active={c.id === selected} onSelect={() => select(c.id)} />
                ))}
              </nav>
            )}
          </QueryState>
        </Card>
        <Card className="p-4 lg:col-span-2">
          {selected && status.data ? (
            <Thread id={selected} status={status.data} canReplyRole={can('messages:reply')} />
          ) : (
            <EmptyState icon="chat" title={t('Choose a conversation')} className="border-0" />
          )}
        </Card>
      </div>
    </div>
  );
}
