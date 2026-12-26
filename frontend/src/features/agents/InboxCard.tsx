import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { useToast } from '@/components/ui/Toast';
import { useT } from '@/i18n/I18nContext';
import { agentsService } from '@/services/agents';
import { cn } from '@/lib/format';
import type { AgentAction } from '@/types/agents';
import { ACTION_STATUS, formatDateTime, relativeTime, RISK, StatusBadge } from './agentMeta';
import { ACTION_FIELD_LABELS, ACTION_SUMMARIES } from './inbox';
import { kindInfo, lookOf } from './inbox/look';

const FIELD_LABEL: Record<string, string> = { title: 'Title', body: 'Message', ...ACTION_FIELD_LABELS };
const LONG_FIELDS = new Set(['body', 'caption', 'message', 'summary', 'note']);
const MESSAGE_KINDS = new Set(['reply_instagram_comment', 'reply_facebook_comment', 'send_private_reply', 'send_instagram_dm']);
const POST_KINDS = new Set(['schedule_instagram_post', 'schedule_facebook_post']);

/** A keyboard command sent from the inbox page to the focused card (the nonce makes a repeated key fire again). */
export type CardCommand = { type: 'approve' | 'edit' | 'reject' | 'cancel'; nonce: number };

function text(value: unknown): string {
  return value === null || value === undefined ? '' : String(value);
}

function hoursUntil(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ms = new Date(iso).getTime() - Date.now();
  return Number.isNaN(ms) ? null : Math.round(ms / 3600_000);
}

/** Live preview of a reply or message as the person will see it (follows your edits). */
function MessagePreview({ action, message }: { action: AgentAction; message: string }) {
  const t = useT();
  const original = (action.finalPayload ?? action.payload).originalComment as Record<string, unknown> | undefined;
  const isPrivate = action.kind === 'send_private_reply' || action.kind === 'send_instagram_dm';
  const account = text(original?.account) || (action.kind.includes('facebook') ? t('Your Page') : '@ekoindia');
  return (
    <div className="rounded-xl border border-border-strong bg-slate-950/50 p-3 space-y-2" data-testid="message-preview">
      <p className="flex items-center gap-1.5 text-[0.6875rem] uppercase tracking-wide font-semibold text-text-tertiary">
        <Icon name="visibility" className="text-[0.95rem]" />
        {isPrivate ? t('Preview: private message') : t('Preview: public reply under the comment')}
      </p>
      <div className={cn('flex', isPrivate ? 'justify-end' : 'justify-start')}>
        <div
          className={cn(
            'max-w-[92%] rounded-2xl px-3.5 py-2.5 text-body-sm whitespace-pre-line shadow-sm',
            isPrivate ? 'rounded-br-md bg-sky-600 text-white' : 'rounded-tl-md bg-slate-800 text-text-primary',
          )}
        >
          {!isPrivate && <span className="block text-[0.6875rem] font-semibold opacity-80 mb-0.5">{account}</span>}
          {message || <span className="opacity-60">{t('(empty)')}</span>}
        </div>
      </div>
      <p className="text-[0.6875rem] text-text-tertiary text-right tnum">{t('{count} characters', { count: message.length })}</p>
    </div>
  );
}

/** Live preview of a post: account row, picture (when there is one) and the caption as it will appear. */
function PostPreview({ action, caption }: { action: AgentAction; caption: string }) {
  const t = useT();
  const p = action.finalPayload ?? action.payload;
  const ig = action.kind === 'schedule_instagram_post';
  const media = typeof p.mediaUrl === 'string' && /^https:\/\//.test(p.mediaUrl) && p.mediaType !== 'video' ? p.mediaUrl : null;
  const who = ig ? text(p.account) || '@ekoindia' : text(p.pageName) || t('Your Page');
  return (
    <div className="rounded-xl border border-border-strong bg-slate-950/50 overflow-hidden max-w-md" data-testid="post-preview">
      <div className="flex items-center gap-2 px-3 py-2">
        <span className={cn('h-7 w-7 rounded-full grid place-items-center text-white', ig ? 'bg-gradient-to-br from-amber-400 via-rose-500 to-purple-500' : 'bg-sky-600')}>
          <Icon name={ig ? 'photo_camera' : 'thumb_up'} className="text-[0.9rem]" />
        </span>
        <span className="text-label-md font-semibold text-text-primary">{who}</span>
        <span className="ml-auto text-[0.6875rem] uppercase tracking-wide text-text-tertiary">{t('Preview')}</span>
      </div>
      {media ? (
        <img src={media} alt={t('Post picture')} className="w-full max-h-64 object-cover bg-slate-800" loading="lazy" />
      ) : (
        <div className="h-24 grid place-items-center bg-slate-800 text-text-tertiary text-[0.75rem]">
          <span className="flex items-center gap-1.5">
            <Icon name={p.mediaType === 'video' ? 'movie' : 'image'} className="text-[1.1rem]" />
            {p.mediaType === 'video' ? t('Video') : p.imageAssetId ? t('Picture from NADIA uploads') : t('Text post')}
          </span>
        </div>
      )}
      <p className="px-3 py-2.5 text-body-sm text-text-primary whitespace-pre-line line-clamp-6">
        <span className="font-semibold mr-1">{who}</span>
        {caption}
      </p>
    </div>
  );
}

function ConfidenceMeter({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  const tone = pct >= 80 ? 'bg-emerald-400' : pct >= 60 ? 'bg-gold' : 'bg-rose-400';
  return (
    <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden" aria-hidden="true">
      <div className={cn('h-full rounded-full transition-all', tone)} style={{ width: `${pct}%` }} />
    </div>
  );
}

/**
 * One proposed (or decided) action as a calm card with a thin coloured top edge: what will happen (kind summary,
 * editable fields and a live preview of the message or post) next to why (rationale, confidence meter, evidence and
 * its sources). Approve / Edit & approve / Reject with a reason while it waits; history and Undo once decided.
 * The inbox page sends keyboard commands (A, E, R, Esc) to the focused card.
 */
export function InboxCard({
  action,
  canDecide,
  busy,
  onApprove,
  onModify,
  onReject,
  onUndo,
  selected,
  onToggleSelect,
  focused,
  onFocus,
  command,
}: {
  action: AgentAction;
  canDecide: boolean;
  busy?: boolean;
  onApprove: () => void;
  onModify: (payload: Record<string, string>) => void;
  onReject: (reason: string) => void;
  onUndo: () => void;
  selected?: boolean;
  onToggleSelect?: () => void;
  focused?: boolean;
  onFocus?: () => void;
  command?: CardCommand | null;
}) {
  const t = useT();
  const shown = action.finalPayload ?? action.payload;
  const initial = useMemo(() => Object.fromEntries(action.editableFields.map((f) => [f, text(shown[f])])), [action.editableFields, shown]);
  const [draft, setDraft] = useState<Record<string, string>>(initial);
  const [whyOpen, setWhyOpen] = useState(true);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');
  const root = useRef<HTMLElement>(null);
  const reasonRef = useRef<HTMLInputElement>(null);
  const open = action.status === 'proposed';
  const editable = open && canDecide && !action.suggestionOnly;
  const edited = action.editableFields.some((f) => draft[f] !== initial[f]);
  const toast = useToast();
  // X-6: "Copy text" copies the proposed text and tells the server (POST /agents/actions/{id}/copy), an implicit signal
  // that a person used the suggestion. The signal is best-effort: a failure never blocks the copy.
  const copyText = action.editableFields.map((f) => (editable ? draft[f] : text(shown[f]))).filter(Boolean).join('\n\n');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(copyText);
    } catch {
      toast({ tone: 'error', title: t('Copy failed'), description: t('Select the text and copy it yourself.') });
      return;
    }
    toast({ title: t('Copied') });
    void agentsService.copySignal(action.id).catch(() => undefined);
  };
  const changed = Object.fromEntries(action.editableFields.filter((f) => draft[f] !== initial[f]).map((f) => [f, draft[f]]));
  const href = typeof shown.href === 'string' ? shown.href : null;
  const fixLabel = typeof shown.fixLabel === 'string' ? shown.fixLabel : null;
  // Lead actions (lead_followup): link to the lead, show the channel and the hand-over caller.
  const leadKey = typeof shown.leadKey === 'string' ? shown.leadKey : null;
  const info = kindInfo(action.kind);
  const channelLabel = shown.channel === 'instagram_dm' ? 'Instagram DM' : shown.channel === 'call_task' ? 'Call task' : null;
  // The channel badge only when the kind name above does not already say it.
  const channel = channelLabel && channelLabel !== info.label ? channelLabel : null;
  const assignee = typeof shown.assigneeName === 'string' ? shown.assigneeName : null;
  const severity = typeof shown.severity === 'string' ? shown.severity : null;
  const risk = RISK[action.risk];
  const Summary = ACTION_SUMMARIES[action.kind];
  const look = lookOf(action.agentKey);
  const expiresIn = open ? hoursUntil(action.expiresAt) : null;
  const messageField = MESSAGE_KINDS.has(action.kind) ? (['message', 'body'].find((f) => action.editableFields.includes(f)) ?? null) : null;
  const previewMessage = messageField ? (editable ? draft[messageField] : text(shown[messageField])) : null;
  const previewCaption = POST_KINDS.has(action.kind) ? (editable && 'caption' in draft ? draft.caption : text(shown.caption)) : null;
  const sources = [...new Set(action.evidence.map((e) => e.source).filter((s): s is string => !!s))];

  // Keyboard commands from the page; only a new command (nonce) acts, on the focused card.
  useEffect(() => {
    if (!command || !focused || !open || !canDecide) return;
    if (command.type === 'approve' && !action.suggestionOnly && !busy) {
      if (edited) onModify(changed);
      else onApprove();
    } else if (command.type === 'edit' && editable) {
      root.current?.querySelector<HTMLElement>('textarea, input[data-field]')?.focus();
    } else if (command.type === 'reject') {
      setRejecting(true);
      setTimeout(() => reasonRef.current?.focus(), 0);
    } else if (command.type === 'cancel') {
      setRejecting(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [command?.nonce]);

  useEffect(() => {
    if (focused) root.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  }, [focused]);

  return (
    <article
      ref={root}
      data-testid={`inbox-card-${action.id}`}
      aria-label={`${t(info.label)} · ${t(action.agentTitle)}`}
      onMouseDown={onFocus}
      className={cn(
        'group relative overflow-hidden rounded-2xl border bg-slate-900 shadow-card transition-all duration-200',
        'hover:-translate-y-px hover:shadow-lg hover:border-slate-700',
        focused ? 'border-gold ring-2 ring-gold/30' : selected ? 'border-sky-500/70' : 'border-slate-800',
      )}
    >
      <span className={cn('absolute inset-x-0 top-0 h-1', look.edge)} aria-hidden="true" />
      <div className="p-5 sm:p-6 space-y-5">
        <header className="flex items-start gap-3">
          {onToggleSelect && open && canDecide && (
            <input
              type="checkbox"
              checked={!!selected}
              onChange={onToggleSelect}
              aria-label={t('Select this item')}
              className="mt-3.5 h-4 w-4 cursor-pointer accent-amber-500"
            />
          )}
          <span className={cn('h-11 w-11 shrink-0 rounded-xl grid place-items-center', look.tile)}>
            <Icon name={look.icon} className="text-[1.35rem]" />
          </span>
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="font-heading text-[1.125rem] leading-6 font-bold text-text-primary">{t(info.label)}</span>
              <span className="text-[0.8125rem] text-text-tertiary">
                {t('from')} <span className="font-semibold text-text-secondary">{t(action.agentTitle)}</span>
              </span>
              <span className="ml-auto text-[0.75rem] text-text-tertiary whitespace-nowrap" title={formatDateTime(action.createdAt)}>
                {relativeTime(t, action.createdAt)}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <StatusBadge map={ACTION_STATUS} value={action.status} />
              <Badge tone={risk.tone}>{t(risk.label)}</Badge>
              {action.confidence !== null && (
                <Badge tone="ai" icon="insights">
                  {t('Confidence {value}%', { value: Math.round(action.confidence * 100) })}
                </Badge>
              )}
              {severity && severity !== 'standard' && (
                <Badge tone={severity === 'urgent' ? 'error' : 'amber'}>{severity === 'urgent' ? t('Urgent') : t('High priority')}</Badge>
              )}
              {channel && <Badge tone="neutral" icon={channel === 'Call task' ? 'call' : 'chat'}>{t(channel)}</Badge>}
              {assignee && <Badge tone="neutral" icon="person">{t('Caller: {name}', { name: assignee })}</Badge>}
              {action.suggestionOnly && <Badge tone="neutral">{t('Suggestion only (L0)')}</Badge>}
              {expiresIn !== null && expiresIn <= 24 && (
                <Badge tone={expiresIn <= 6 ? 'error' : 'amber'} icon="hourglass_bottom">
                  {expiresIn <= 0 ? t('Expires within the hour') : t('Expires in {hours} h', { hours: expiresIn })}
                </Badge>
              )}
              <span className="font-mono-code text-[0.6875rem] text-text-tertiary">{action.kind}</span>
            </div>
          </div>
        </header>

        <div className="grid grid-cols-1 lg:grid-cols-5 gap-5">
          <section className="lg:col-span-3 space-y-3 min-w-0" aria-label={t('What will happen')}>
            <p className="flex items-center gap-1.5 text-[0.6875rem] uppercase tracking-wider font-bold text-text-tertiary">
              <Icon name={info.icon} className="text-[0.95rem] text-gold" />
              {open ? t('What will happen') : t('What it did')}
            </p>
            {Summary && <Summary action={action} payload={shown} />}
            {action.editableFields.map((field) =>
              editable ? (
                <label key={field} className="block">
                  <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t(FIELD_LABEL[field] ?? field)}</span>
                  {LONG_FIELDS.has(field) ? (
                    <textarea
                      value={draft[field]}
                      onChange={(e) => setDraft((d) => ({ ...d, [field]: e.target.value }))}
                      rows={field === 'body' || field === 'caption' ? 4 : 3}
                      aria-label={t(FIELD_LABEL[field] ?? field)}
                      className="mt-1 w-full px-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-sm leading-relaxed text-slate-100 focus:outline-none focus:border-border-focused focus:ring-2 focus:ring-amber-400/20 transition"
                    />
                  ) : (
                    <TextInput
                      className="mt-1"
                      data-field={field}
                      value={draft[field]}
                      aria-label={t(FIELD_LABEL[field] ?? field)}
                      onChange={(e) => setDraft((d) => ({ ...d, [field]: e.target.value }))}
                    />
                  )}
                </label>
              ) : (
                <div key={field}>
                  {field === 'title' ? (
                    <h3 className="font-heading text-[1.0625rem] leading-6 font-semibold text-text-primary">{text(shown[field])}</h3>
                  ) : (
                    <p className="text-body-sm text-text-secondary whitespace-pre-line">{text(shown[field])}</p>
                  )}
                </div>
              ),
            )}
            {previewMessage !== null && <MessagePreview action={action} message={previewMessage} />}
            {previewCaption !== null && <PostPreview action={action} caption={previewCaption} />}
            {action.editableFields.length === 0 && !Summary && (
              <pre className="text-[0.75rem] bg-slate-950/50 border border-border-strong rounded-lg p-2 overflow-x-auto">{JSON.stringify(shown, null, 2)}</pre>
            )}
            {copyText && (
              <Button size="xs" variant="ghost" icon="content_copy" onClick={() => void copy()} data-testid="agent-action-copy">
                {t('Copy text')}
              </Button>
            )}
            {href && (
              <Link to={href} className="inline-flex items-center gap-1 text-label-md font-semibold text-sky-400 hover:underline">
                <Icon name={leadKey ? 'person_search' : 'build'} className="text-[1rem]" />
                {leadKey ? t('Open lead') : `${t('How to fix')}: ${fixLabel ?? href}`}
              </Link>
            )}
          </section>

          <div className="lg:col-span-2 self-start rounded-xl border border-border-strong bg-slate-950/50 min-w-0">
            <button
              type="button"
              onClick={() => setWhyOpen((v) => !v)}
              aria-expanded={whyOpen}
              className="w-full flex items-center justify-between px-4 py-3 text-label-md font-semibold text-text-primary"
            >
              <span className="flex items-center gap-1.5">
                <Icon name="psychology" className="text-[1.05rem] text-ai-accent" />
                {t('Why')}
              </span>
              <Icon name={whyOpen ? 'expand_less' : 'expand_more'} className="text-[1.125rem] text-text-tertiary" />
            </button>
            {whyOpen && (
              <div className="px-4 pb-4 space-y-3">
                <p className="text-body-sm text-text-secondary leading-relaxed">{action.rationale}</p>
                {action.confidence !== null && <ConfidenceMeter value={action.confidence} />}
                {action.evidence.length > 0 && (
                  <dl className="divide-y divide-border-subtle rounded-lg border border-border-subtle bg-slate-900" aria-label={t('Evidence')}>
                    {action.evidence.map((e, i) => (
                      <div key={`${e.label}-${i}`} className="flex items-baseline justify-between gap-3 px-3 py-2">
                        <dt className="text-[0.75rem] text-text-secondary" title={e.source ? `${t('Source')}: ${e.source}` : undefined}>
                          {e.label}
                        </dt>
                        {e.kb?.length ? (
                          <dd className="flex flex-wrap justify-end gap-1 min-w-0" data-testid="action-knowledge-used">
                            {e.kb.map((k) => (
                              <Badge key={k.id} tone="ai" className="font-mono-code">
                                {k.key} v{k.version}
                              </Badge>
                            ))}
                          </dd>
                        ) : (
                          <dd className="text-[0.8125rem] font-semibold text-text-primary tnum text-right break-words min-w-0">{text(e.value)}</dd>
                        )}
                      </div>
                    ))}
                  </dl>
                )}
                {sources.length > 0 && (
                  <p className="text-[0.6875rem] text-text-tertiary">
                    {t('Data from')}: <span className="font-mono-code">{sources.join(' · ')}</span>
                  </p>
                )}
              </div>
            )}
          </div>
        </div>

        {!open && (
          <ol className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.75rem] text-text-tertiary" aria-label={t('History')}>
            <li className="flex items-center gap-1">
              <Icon name="add_circle" className="text-[0.9rem]" />
              {t('Proposed {time}', { time: relativeTime(t, action.createdAt) })}
            </li>
            {action.decidedAt && (
              <li className="flex items-center gap-1">
                <Icon name="how_to_reg" className="text-[0.9rem]" />
                {t('Decided {time}', { time: relativeTime(t, action.decidedAt) })}
                {action.decidedBy ? ` · ${action.decidedBy}` : ''}
              </li>
            )}
            {action.executedAt && (
              <li className="flex items-center gap-1">
                <Icon name="task_alt" className="text-[0.9rem] text-emerald-400" />
                {t('Carried out {time}', { time: relativeTime(t, action.executedAt) })}
              </li>
            )}
            {action.result && typeof action.result.reason === 'string' && <li>{t('Reason: {reason}', { reason: action.result.reason })}</li>}
            {action.result && typeof action.result.error === 'string' && <li className="text-rose-400">{t('Error: {error}', { error: action.result.error })}</li>}
          </ol>
        )}

        {open && canDecide && (
          <footer className="border-t border-border-subtle pt-4">
            {rejecting ? (
              <div className="flex flex-wrap items-center gap-2">
                <TextInput
                  ref={reasonRef}
                  aria-label={t('Reason for rejecting')}
                  placeholder={t('Why is this wrong? (optional, helps the agent learn)')}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !busy) onReject(reason.trim());
                    if (e.key === 'Escape') setRejecting(false);
                  }}
                  className="flex-1 min-w-[220px]"
                />
                <Button size="sm" variant="danger" icon="block" disabled={busy} onClick={() => onReject(reason.trim())}>
                  {t('Confirm reject')}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setRejecting(false)}>
                  {t('Cancel')}
                </Button>
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                {!action.suggestionOnly && (
                  <>
                    <Button size="sm" variant="primary" icon="check" disabled={busy || edited} onClick={onApprove} aria-keyshortcuts="a">
                      {t('Approve')}
                    </Button>
                    <Button size="sm" icon="edit" disabled={busy || !edited} onClick={() => onModify(changed)}>
                      {t('Edit & approve')}
                    </Button>
                  </>
                )}
                <Button size="sm" variant="ghost" icon="block" disabled={busy} onClick={() => setRejecting(true)} aria-keyshortcuts="r">
                  {action.suggestionOnly ? t('Dismiss') : t('Reject')}
                </Button>
                {edited && (
                  <button type="button" className="text-[0.75rem] text-text-tertiary hover:text-text-primary underline" onClick={() => setDraft(initial)}>
                    {t('Undo my edits')}
                  </button>
                )}
                {focused && (
                  <span className="ml-auto hidden sm:flex items-center gap-1 text-[0.6875rem] text-text-tertiary" aria-hidden="true">
                    {['A', 'E', 'R'].map((k) => (
                      <kbd key={k} className="px-1.5 rounded border border-slate-700 bg-slate-800 font-mono-code">
                        {k}
                      </kbd>
                    ))}
                  </span>
                )}
              </div>
            )}
          </footer>
        )}
        {action.status === 'done' && action.canUndo && canDecide && (
          <div className="border-t border-border-subtle pt-4">
            <Button size="sm" icon="undo" disabled={busy} onClick={onUndo}>
              {t('Undo')}
            </Button>
          </div>
        )}
      </div>
    </article>
  );
}
