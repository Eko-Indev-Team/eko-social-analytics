import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Field, Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import { agentsService } from '@/services/agents';
import type { AgentAction, KnowledgeEntry, KnowledgeKind, KnowledgeSource } from '@/types/agents';
import { formatDateTime, relativeTime } from './agentMeta';

/**
 * The agent's own knowledge base (docs/AGENTS_PLAN.md §2b (d)): rules, templates, FAQ, playbooks and examples it decides
 * from. Only this agent reads them; a person edits them here (a new version, kept as history) and the agent can only
 * propose a change, which always waits for approval.
 */

export const KIND_LABEL: Record<KnowledgeKind, { label: string; icon: string }> = {
  rule: { label: msg('Rules'), icon: 'gavel' },
  template: { label: msg('Templates'), icon: 'text_snippet' },
  faq: { label: msg('FAQ'), icon: 'help' },
  playbook: { label: msg('Playbooks'), icon: 'menu_book' },
  threshold: { label: msg('Thresholds'), icon: 'tune' },
  example: { label: msg('Examples'), icon: 'lightbulb' },
};
const KINDS = Object.keys(KIND_LABEL) as KnowledgeKind[];

const SOURCE: Record<KnowledgeSource, { label: string; tone: 'neutral' | 'scheduled' | 'ai' }> = {
  seed: { label: msg('Built-in'), tone: 'neutral' },
  manual: { label: msg('Edited by a person'), tone: 'scheduled' },
  learned: { label: msg('Learned (approved)'), tone: 'ai' },
};

const AREA =
  'mt-1 w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 focus:outline-none focus:border-border-focused';

const isText = (v: unknown): v is string => typeof v === 'string';
const shown = (v: unknown) => (isText(v) ? v : JSON.stringify(v));

/** An entry's body as label/value lines: text fields as text, anything else as compact JSON. */
export function KnowledgeBody({ body, className }: { body: Record<string, unknown> | null | undefined; className?: string }) {
  const fields = Object.entries(body ?? {});
  if (!fields.length) return <p className={cn('text-[0.75rem] text-text-tertiary', className)}>—</p>;
  return (
    <dl className={cn('space-y-1', className)}>
      {fields.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[minmax(4.5rem,auto)_1fr] gap-2 text-[0.75rem]">
          <dt className="font-mono-code text-text-tertiary">{k}</dt>
          <dd className={cn('text-text-primary whitespace-pre-line break-words', !isText(v) && 'font-mono-code text-text-secondary')}>{shown(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Who approved a version and when (built-in seeds say so). */
function Provenance({ entry }: { entry: KnowledgeEntry }) {
  const t = useT();
  const who = entry.approvedByName ?? (entry.source === 'seed' ? t('Built in') : null);
  return (
    <p className="text-[0.6875rem] text-text-tertiary" title={formatDateTime(entry.approvedAt ?? entry.createdAt)}>
      {who
        ? t('Approved by {who} · {when}', { who, when: relativeTime(t, entry.approvedAt ?? entry.createdAt) })
        : t('Added {when}', { when: relativeTime(t, entry.createdAt) })}
      {entry.note ? ` · ${entry.note}` : ''}
    </p>
  );
}

function EntryBadges({ entry }: { entry: KnowledgeEntry }) {
  const t = useT();
  const source = SOURCE[entry.source] ?? SOURCE.seed;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="font-mono-code text-[0.75rem] font-semibold text-text-primary">{entry.key}</span>
      <Badge tone="neutral" className="font-mono-code">
        v{entry.version}
      </Badge>
      <Badge tone={source.tone}>{t(source.label)}</Badge>
      {entry.status !== 'active' && <Badge tone={entry.status === 'draft' ? 'draft' : 'paused'}>{entry.status === 'draft' ? t('Draft') : t('Retired')}</Badge>}
    </div>
  );
}

interface Draft {
  text: Record<string, string>;
  rest: string;
  note: string;
}

const toDraft = (body: Record<string, unknown>): Draft => {
  const text: Record<string, string> = {};
  const rest: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(body)) (isText(v) ? (text[k] = v) : (rest[k] = v));
  return { text, rest: Object.keys(rest).length ? JSON.stringify(rest, null, 2) : '', note: '' };
};

function fromDraft(draft: Draft): Record<string, unknown> {
  const rest: unknown = draft.rest.trim() ? JSON.parse(draft.rest) : {};
  if (!rest || typeof rest !== 'object' || Array.isArray(rest)) throw new Error('not an object');
  return { ...draft.text, ...(rest as Record<string, unknown>) };
}

/** Edit one entry: a text box per text field, JSON for the rest; saving asks for a confirm first. */
function EntryEditor({
  entry,
  saving,
  onCancel,
  onSave,
}: {
  entry: KnowledgeEntry;
  saving: boolean;
  onCancel: () => void;
  onSave: (body: Record<string, unknown>, note: string) => void;
}) {
  const t = useT();
  const [draft, setDraft] = useState<Draft>(() => toDraft(entry.body));
  const [confirming, setConfirming] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const id = `kb-${entry.id}`;

  const review = () => {
    try {
      const body = fromDraft(draft);
      if (JSON.stringify(body) === JSON.stringify(entry.body)) {
        setError(t('Nothing changed.'));
        return;
      }
      setError(null);
      setConfirming(body);
    } catch {
      setError(t('The other fields must be a JSON object.'));
    }
  };

  return (
    <div className="mt-2 space-y-2 rounded-lg border border-border-strong bg-surface-card-subtle p-3" data-testid={`kb-editor-${entry.key}`}>
      {Object.entries(draft.text).map(([field, value]) => (
        <label key={field} className="block">
          <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{field}</span>
          <textarea
            className={AREA}
            rows={Math.min(6, Math.max(2, Math.ceil(value.length / 70)))}
            aria-label={t('{key}: {field}', { key: entry.key, field })}
            value={value}
            disabled={!!confirming}
            onChange={(e) => setDraft((d) => ({ ...d, text: { ...d.text, [field]: e.target.value } }))}
          />
        </label>
      ))}
      {(draft.rest || !Object.keys(draft.text).length) && (
        <label className="block">
          <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t('Other fields (JSON)')}</span>
          <textarea
            className={cn(AREA, 'font-mono-code')}
            rows={Math.min(10, Math.max(3, draft.rest.split('\n').length))}
            aria-label={t('{key}: other fields (JSON)', { key: entry.key })}
            value={draft.rest}
            disabled={!!confirming}
            onChange={(e) => setDraft((d) => ({ ...d, rest: e.target.value }))}
          />
        </label>
      )}
      <Field label={t('Why (optional)')} htmlFor={`${id}-note`}>
        <TextInput id={`${id}-note`} value={draft.note} disabled={!!confirming} onChange={(e) => setDraft((d) => ({ ...d, note: e.target.value }))} />
      </Field>
      {error && (
        <p role="alert" className="text-[0.75rem] text-error font-medium">
          {error}
        </p>
      )}
      {confirming ? (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-status-paused/30 bg-status-paused-subtle px-3 py-2" role="alertdialog" aria-label={t('Confirm the new version')}>
          <Icon name="help" className="text-[1rem] text-status-paused" />
          <span className="text-[0.75rem] text-text-primary flex-1 min-w-[12rem]">
            {t('Save as version {n}? The agent uses it from its next run; v{old} stays in the history.', { n: entry.version + 1, old: entry.version })}
          </span>
          <Button size="xs" onClick={() => setConfirming(null)} disabled={saving}>
            {t('Back')}
          </Button>
          <Button size="xs" variant="primary" loading={saving} onClick={() => onSave(confirming, draft.note.trim())}>
            {t('Confirm')}
          </Button>
        </div>
      ) : (
        <div className="flex justify-end gap-2">
          <Button size="xs" variant="ghost" onClick={onCancel}>
            {t('Cancel')}
          </Button>
          <Button size="xs" variant="primary" icon="save" onClick={review}>
            {t('Save new version')}
          </Button>
        </div>
      )}
    </div>
  );
}

function EntryCard({
  entry,
  versions,
  canEdit,
  busy,
  onEdit,
  onRetire,
  onRestore,
}: {
  entry: KnowledgeEntry;
  versions: KnowledgeEntry[];
  canEdit: boolean;
  busy: boolean;
  onEdit: (body: Record<string, unknown>, note: string) => Promise<boolean>;
  onRetire: () => void;
  onRestore: (version: KnowledgeEntry) => void;
}) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [retiring, setRetiring] = useState(false);
  const older = versions.filter((v) => v.id !== entry.id);
  return (
    <li className="rounded-lg border border-border-subtle bg-surface-card p-3" data-testid={`kb-entry-${entry.key}`}>
      <div className="flex flex-wrap items-start gap-2">
        <div className="flex-1 min-w-0 space-y-0.5">
          <EntryBadges entry={entry} />
          <Provenance entry={entry} />
        </div>
        {canEdit && !editing && (
          <div className="flex gap-1">
            <Button size="xs" variant="ghost" icon="edit" onClick={() => setEditing(true)} aria-label={t('Edit {key}', { key: entry.key })}>
              {t('Edit')}
            </Button>
            <Button size="xs" variant="ghost" icon="archive" onClick={() => setRetiring(true)} aria-label={t('Retire {key}', { key: entry.key })}>
              {t('Retire')}
            </Button>
          </div>
        )}
      </div>
      {retiring && (
        <div className="mt-2 flex flex-wrap items-center gap-2 rounded-lg border border-status-paused/30 bg-status-paused-subtle px-3 py-2" role="alertdialog" aria-label={t('Confirm retiring')}>
          <span className="text-[0.75rem] text-text-primary flex-1 min-w-[12rem]">{t('Retire {key}? The agent goes back to its built-in default for it. You can restore it from the history.', { key: entry.key })}</span>
          <Button size="xs" onClick={() => setRetiring(false)}>
            {t('Back')}
          </Button>
          <Button
            size="xs"
            variant="danger"
            loading={busy}
            onClick={() => {
              setRetiring(false);
              onRetire();
            }}
          >
            {t('Retire')}
          </Button>
        </div>
      )}
      {editing ? (
        <EntryEditor
          entry={entry}
          saving={busy}
          onCancel={() => setEditing(false)}
          onSave={async (body, note) => {
            if (await onEdit(body, note)) setEditing(false);
          }}
        />
      ) : (
        <KnowledgeBody body={entry.body} className="mt-2 rounded-md bg-surface-card-subtle px-2.5 py-2" />
      )}
      {older.length > 0 && (
        <div className="mt-2">
          <button
            type="button"
            aria-expanded={historyOpen}
            onClick={() => setHistoryOpen((v) => !v)}
            className="flex items-center gap-1 text-[0.75rem] font-semibold text-ai-accent hover:underline"
          >
            <Icon name={historyOpen ? 'expand_less' : 'history'} className="text-[0.9rem]" />
            {historyOpen ? t('Hide history') : t('{n} earlier version(s)', { n: older.length })}
          </button>
          {historyOpen && <VersionList versions={older} canEdit={canEdit} busy={busy} onRestore={onRestore} />}
        </div>
      )}
    </li>
  );
}

function VersionList({ versions, canEdit, busy, onRestore }: { versions: KnowledgeEntry[]; canEdit: boolean; busy: boolean; onRestore: (v: KnowledgeEntry) => void }) {
  const t = useT();
  return (
    <ol className="mt-2 space-y-2 border-l-2 border-border-subtle pl-3">
      {versions.map((v) => (
        <li key={v.id} className="space-y-1" data-testid={`kb-version-${v.key}-v${v.version}`}>
          <div className="flex flex-wrap items-center gap-2">
            <EntryBadges entry={v} />
            {canEdit && v.status !== 'active' && (
              <Button size="xs" variant="ghost" icon="restore" loading={busy} onClick={() => onRestore(v)} aria-label={t('Restore {key} v{n}', { key: v.key, n: v.version })}>
                {t('Restore')}
              </Button>
            )}
          </div>
          <Provenance entry={v} />
          <KnowledgeBody body={v.body} className="opacity-80" />
        </li>
      ))}
    </ol>
  );
}

/** A proposal from the agent to change its own knowledge: before and after, waiting in the inbox. */
export function KnowledgeChange({ payload }: { payload: Record<string, unknown> }) {
  const t = useT();
  const op = String(payload.op ?? 'change');
  const before = (payload.before ?? null) as Record<string, unknown> | null;
  const after = (payload.after ?? null) as Record<string, unknown> | null;
  const opLabel = op === 'add' ? t('Add') : op === 'retire' ? t('Retire') : t('Change');
  return (
    <div className="rounded-lg border border-border-strong bg-surface-card-subtle p-3 space-y-2" data-testid="kb-change">
      <div className="flex flex-wrap items-center gap-1.5 text-[0.75rem]">
        <Icon name="menu_book" className="text-[1rem] text-ai-accent" />
        <Badge tone="ai">{opLabel}</Badge>
        <span className="font-mono-code font-semibold text-text-primary">{String(payload.key ?? '')}</span>
        {typeof payload.baseVersion === 'number' && (
          <Badge tone="neutral" className="font-mono-code">
            v{payload.baseVersion} → v{payload.baseVersion + 1}
          </Badge>
        )}
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <div className="rounded-md border border-border-subtle p-2">
          <p className="mb-1 text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t('Before')}</p>
          {before ? <KnowledgeBody body={before} /> : <p className="text-[0.75rem] text-text-tertiary">{t('Not in the knowledge base yet')}</p>}
        </div>
        <div className="rounded-md border border-ai-border bg-ai-subtle/40 p-2">
          <p className="mb-1 text-[0.6875rem] uppercase tracking-wide text-ai-accent font-semibold">{t('After')}</p>
          {after && op !== 'retire' ? <KnowledgeBody body={after} /> : <p className="text-[0.75rem] text-text-tertiary">{t('Retired: the built-in default applies')}</p>}
        </div>
      </div>
    </div>
  );
}

function PendingProposals({ pending }: { pending: AgentAction[] }) {
  const t = useT();
  if (!pending.length) return null;
  return (
    <div className="space-y-2" data-testid="kb-pending">
      <p className="flex items-center gap-1.5 text-label-sm font-semibold text-text-primary">
        <Icon name="pending_actions" className="text-[1rem] text-ai-accent" />
        {t('Proposed by the agent ({n}), waiting for approval', { n: pending.length })}
      </p>
      {pending.map((a) => (
        <div key={a.id} className="space-y-1.5">
          <KnowledgeChange payload={a.finalPayload ?? a.payload} />
          <p className="text-[0.75rem] text-text-secondary">
            {a.rationale}{' '}
            <Link to="/agents/inbox" className="font-semibold text-sky-400 hover:underline">
              {t('Decide in the inbox')}
            </Link>
          </p>
        </div>
      ))}
    </div>
  );
}

/** A new entry for a key the agent does not have yet. */
function NewEntry({ saving, onSave, onCancel }: { saving: boolean; onSave: (key: string, kind: KnowledgeKind, body: Record<string, unknown>, note: string) => void; onCancel: () => void }) {
  const t = useT();
  const [key, setKey] = useState('');
  const [kind, setKind] = useState<KnowledgeKind>('example');
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const valid = /^[a-z0-9_.-]+$/.test(key);
  return (
    <div className="space-y-2 rounded-lg border border-border-strong bg-surface-card-subtle p-3" data-testid="kb-new">
      <div className="grid grid-cols-2 gap-2">
        <Field label={t('Key')} htmlFor="kb-new-key" hint={t('Lower case, e.g. example.best_reply')}>
          <TextInput id="kb-new-key" value={key} onChange={(e) => setKey(e.target.value.trim())} />
        </Field>
        <Field label={t('Kind')} htmlFor="kb-new-kind">
          <Select id="kb-new-kind" value={kind} onChange={(e) => setKind(e.target.value as KnowledgeKind)}>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {t(KIND_LABEL[k].label)}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <label className="block">
        <span className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary font-semibold">{t('Text')}</span>
        <textarea className={AREA} rows={3} aria-label={t('Text of the new entry')} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {error && (
        <p role="alert" className="text-[0.75rem] text-error font-medium">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button size="xs" variant="ghost" onClick={onCancel}>
          {t('Cancel')}
        </Button>
        <Button
          size="xs"
          variant="primary"
          icon="add"
          loading={saving}
          disabled={!valid || !text.trim()}
          onClick={() => {
            if (!window.confirm(t('Add {key} to this agent’s knowledge? It uses it from its next run.', { key }))) return;
            setError(null);
            onSave(key, kind, { text: text.trim() }, '');
          }}
        >
          {t('Add entry')}
        </Button>
      </div>
    </div>
  );
}

/** "Knowledge base" in the agent's settings drawer. */
export function KnowledgeSection({ agentKey, canManage }: { agentKey: string; canManage: boolean }) {
  const t = useT();
  const query = useQuery(`agents:knowledge:${agentKey}`, () => agentsService.knowledge(agentKey));
  const [adding, setAdding] = useState(false);
  const toast = useToast();
  const done = (title: string) => () => toast({ tone: isDemoMode ? 'demo' : 'success', title: t(title) });
  const invalidate = ['agents:knowledge:'];
  const edit = useMutation(
    (entry: { key: string; body: Record<string, unknown>; kind?: KnowledgeKind; note?: string }) => agentsService.editKnowledge(agentKey, entry),
    { invalidate, onSuccess: done(msg('New version saved')) },
  );
  const retire = useMutation((id: string) => agentsService.retireKnowledge(agentKey, id), { invalidate, onSuccess: done(msg('Entry retired')) });
  const restore = useMutation((id: string) => agentsService.restoreKnowledge(agentKey, id), { invalidate, onSuccess: done(msg('Version restored')) });
  const data = query.data;
  const canEdit = canManage && !!data?.canEdit;
  const busy = edit.isPending || retire.isPending || restore.isPending;

  const groups = useMemo(() => {
    const entries = data?.entries ?? [];
    const retiredOnly = (data?.history ?? []).filter((h) => h.status !== 'active' && !entries.some((e) => e.key === h.key));
    const latestRetired = [...new Map(retiredOnly.map((h) => [h.key, h])).values()];
    return KINDS.map((kind) => ({ kind, entries: entries.filter((e) => e.kind === kind), retired: latestRetired.filter((e) => e.kind === kind) })).filter(
      (g) => g.entries.length || g.retired.length,
    );
  }, [data]);
  const versionsOf = (key: string) => (data?.history ?? []).filter((h) => h.key === key).sort((a, b) => b.version - a.version);
  const counts = useMemo(() => {
    const entries = data?.entries ?? [];
    return { total: entries.length, edited: entries.filter((e) => e.source !== 'seed').length };
  }, [data]);

  return (
    <section className="space-y-3 rounded-xl border border-border-strong bg-surface-card-subtle p-3" data-testid="knowledge-section" aria-label={t('Knowledge base')}>
      <div className="flex items-start gap-2">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-ai-subtle text-ai-accent">
          <Icon name="menu_book" className="text-[1.1rem]" />
        </span>
        <div className="flex-1 min-w-0">
          <p className="text-label-md font-semibold text-text-primary">{t('Knowledge base')}</p>
          <p className="text-[0.75rem] text-text-secondary">
            {t('What this agent decides from. Only this agent reads it; every run records which versions it used. The agent can only propose changes, and they always wait for approval.')}
          </p>
        </div>
        {data && (
          <div className="flex shrink-0 flex-col items-end gap-1">
            <Badge tone="ai">{t('{n} entries', { n: counts.total })}</Badge>
            {counts.edited > 0 && <span className="text-[0.6875rem] text-text-tertiary">{t('{n} changed from built-in', { n: counts.edited })}</span>}
          </div>
        )}
      </div>
      {query.status === 'loading' && <Skeleton className="h-24" />}
      {query.status === 'error' && <Notice tone="warning">{query.error?.message ?? t('The knowledge base could not be loaded.')}</Notice>}
      {data && (
        <>
          <PendingProposals pending={data.pending} />
          {!canManage && <p className="text-[0.75rem] text-text-tertiary">{t('Only Admins and the Owner can edit the knowledge base.')}</p>}
          {groups.length === 0 && <p className="text-[0.75rem] text-text-tertiary">{t('This agent has no knowledge entries yet.')}</p>}
          {groups.map((g) => (
            <details key={g.kind} open className="group rounded-lg border border-border-subtle" data-testid={`kb-group-${g.kind}`}>
              <summary className="flex cursor-pointer items-center gap-2 px-3 py-2 text-label-sm font-semibold text-text-primary">
                <Icon name={KIND_LABEL[g.kind].icon} className="text-[1rem] text-text-tertiary" />
                {t(KIND_LABEL[g.kind].label)}
                <span className="font-normal text-text-tertiary">({g.entries.length})</span>
                <Icon name="expand_more" className="ml-auto text-[1rem] text-text-tertiary transition-transform group-open:rotate-180" />
              </summary>
              <ul className="space-y-2 px-3 pb-3">
                {g.entries.map((e) => (
                  <EntryCard
                    key={e.id}
                    entry={e}
                    versions={versionsOf(e.key)}
                    canEdit={canEdit}
                    busy={busy}
                    onEdit={async (body, note) => !!(await edit.mutate({ key: e.key, body, note: note || undefined }))}
                    onRetire={() => void retire.mutate(e.id)}
                    onRestore={(v) => void restore.mutate(v.id)}
                  />
                ))}
                {g.retired.map((e) => (
                  <li key={e.id} className="rounded-lg border border-dashed border-border-subtle p-3" data-testid={`kb-retired-${e.key}`}>
                    <p className="mb-1 text-[0.6875rem] text-text-tertiary">{t('Retired: the built-in default applies.')}</p>
                    <VersionList versions={versionsOf(e.key)} canEdit={canEdit} busy={busy} onRestore={(v) => void restore.mutate(v.id)} />
                  </li>
                ))}
              </ul>
            </details>
          ))}
          {canEdit &&
            (adding ? (
              <NewEntry
                saving={edit.isPending}
                onCancel={() => setAdding(false)}
                onSave={async (key, kind, body, note) => {
                  if (await edit.mutate({ key, kind, body, note: note || undefined })) setAdding(false);
                }}
              />
            ) : (
              <Button size="xs" variant="ghost" icon="add" onClick={() => setAdding(true)}>
                {t('Add an entry')}
              </Button>
            ))}
        </>
      )}
    </section>
  );
}
