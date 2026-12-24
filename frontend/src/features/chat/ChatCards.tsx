/**
 * Answer cards for Chat with NADIA. Calm white cards: colour only on the icon, the thin top edge and the labels.
 * Every card is plain JSON from the API (app/chat/live.py + service.py); unknown types render nothing.
 */
import { useState } from 'react';
import { Icon } from '@/components/ui/Icon';
import { cn } from '@/lib/format';
import type { ChatAction, ChatCard } from '@/services/chat';

type Tone = 'gold' | 'green' | 'blue' | 'pink' | 'muted' | 'info' | 'warn' | 'violet';

export interface CardHandlers {
  open: (path: string) => void;
  ask: (question: string) => void;
  /** Turn an ON/OFF click into a confirm card (nothing changes until the person confirms). */
  propose: (action: ChatAction, title: string, body?: string) => void;
  confirm: (action: ChatAction) => Promise<void>;
}

/* eslint-disable @typescript-eslint/no-explicit-any */
type Any = any;

function Shell({ tone, icon, title, children, className }: { tone: Tone; icon: string; title?: string; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn('nc-card', `nc-tone-${tone}`, className)}>
      {title && (
        <header className="nc-card-head">
          <span className="nc-card-icon">
            <Icon name={icon} filled />
          </span>
          <h4>{title}</h4>
        </header>
      )}
      {children}
    </section>
  );
}

function Stats({ card }: { card: Any }) {
  return (
    <Shell tone="gold" icon="insights" title={card.title}>
      <div className="nc-tiles">
        {(card.tiles ?? []).map((t: Any) => (
          <div key={t.label} className={cn('nc-tile', `nc-tone-${t.tone ?? 'muted'}`)}>
            <span className="nc-tile-label">{t.label}</span>
            <span className="nc-tile-value">{t.value}</span>
          </div>
        ))}
      </div>
    </Shell>
  );
}

const METRIC_ICON: Record<string, string> = { leads: 'group_add', cpl: 'savings', ctr: 'ads_click', engagement: 'favorite', campaign: 'campaign' };

function Ranking({ card }: { card: Any }) {
  const items: Any[] = card.items ?? [];
  return (
    <Shell tone="blue" icon={METRIC_ICON[card.metric] ?? 'leaderboard'} title={card.title}>
      <ol className="nc-rank">
        {items.map((it, i) => (
          <li key={`${it.name}-${i}`} className="nc-rank-row">
            <span className={cn('nc-rank-pos', i === 0 && 'nc-rank-first')}>{i + 1}</span>
            <div className="nc-rank-main">
              <div className="nc-rank-line">
                <span className="nc-rank-name" title={it.name}>{it.name}</span>
                <span className="nc-rank-value">{it.display}</span>
              </div>
              <div className="nc-bar"><span style={{ width: `${Math.max(4, Math.round((card.metric === 'cpl' ? 1 - it.share + 0.15 : it.share) * 100))}%` }} /></div>
              {it.sub && <span className="nc-rank-sub">{it.sub}</span>}
            </div>
          </li>
        ))}
      </ol>
    </Shell>
  );
}

function Compare({ card }: { card: Any }) {
  return (
    <Shell tone="violet" icon="compare_arrows" title={card.title}>
      <div className="nc-vs-head">
        <span className={cn('nc-chip nc-fb', card.winner === 'facebook' && 'nc-win')}>
          {card.winner === 'facebook' && <Icon name="emoji_events" filled />} {card.left}
        </span>
        <span className="nc-vs">vs</span>
        <span className={cn('nc-chip nc-ig', card.winner === 'instagram' && 'nc-win')}>
          {card.winner === 'instagram' && <Icon name="emoji_events" filled />} {card.right}
        </span>
      </div>
      <div className="nc-vs-rows">
        {(card.rows ?? []).map((r: Any) => {
          const total = Math.abs(r.lv) + Math.abs(r.rv) || 1;
          return (
            <div key={r.label} className="nc-vs-row">
              <div className="nc-vs-line">
                <span className={cn('nc-vs-val', r.better === 'left' && 'nc-better')}>{r.left}</span>
                <span className="nc-vs-label">{r.label}</span>
                <span className={cn('nc-vs-val nc-right', r.better === 'right' && 'nc-better')}>{r.right}</span>
              </div>
              <div className="nc-split">
                <span className="nc-split-fb" style={{ width: `${(Math.abs(r.lv) / total) * 100}%` }} />
                <span className="nc-split-ig" style={{ width: `${(Math.abs(r.rv) / total) * 100}%` }} />
              </div>
              {r.hint && <span className="nc-vs-hint">{r.hint}</span>}
            </div>
          );
        })}
      </div>
      {card.note && <p className="nc-note">{card.note}</p>}
    </Shell>
  );
}

function Lead({ card }: { card: Any }) {
  const rows: [string, string | null | undefined][] = [
    ['Source', card.source],
    ['Platform', card.platform],
    ['Campaign', card.campaign],
    ['Ad', card.ad],
    ['Qualification', card.qualification],
    ['Created', card.created_at ? new Date(card.created_at).toLocaleString() : null],
  ];
  return (
    <Shell tone="green" icon="person_pin_circle" title={`Lead ${card.id}${card.name ? ` · ${card.name}` : ''}`}>
      <dl className="nc-kv">
        {rows.filter(([, v]) => v).map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd className={k === 'Platform' ? `nc-plat nc-plat-${String(v).toLowerCase().replace(/\s/g, '-')}` : undefined}>{v}</dd>
          </div>
        ))}
      </dl>
      {card.evidence && <p className="nc-note">{card.evidence}</p>}
    </Shell>
  );
}

const STATE_LABEL: Record<string, string> = { on: 'ON', off: 'OFF', paused: 'Paused', not_built: 'Not built' };

function Agents({ card, h }: { card: Any; h: CardHandlers }) {
  return (
    <Shell tone="green" icon="smart_toy" title={card.items?.length > 1 ? 'Agents' : undefined}>
      <ul className="nc-agents">
        {(card.items ?? []).map((a: Any) => (
          <li key={a.key} className="nc-agent">
            <span className={cn('nc-agent-dot', `nc-state-${a.state}`)} />
            <div className="nc-agent-main">
              <span className="nc-agent-title">{a.title}</span>
              <span className="nc-agent-desc">{a.description}</span>
            </div>
            {card.canManage && a.implemented ? (
              <button
                type="button"
                role="switch"
                aria-checked={a.state === 'on'}
                aria-label={`${a.title}: ${STATE_LABEL[a.state]}`}
                className={cn('nc-switch', a.state === 'on' && 'nc-switch-on')}
                onClick={() =>
                  h.propose({ kind: 'agent_toggle', key: a.key, enabled: a.state !== 'on' }, `${a.state === 'on' ? 'Turn off' : 'Turn on'}: ${a.title}`, a.description)
                }
              >
                <span />
              </button>
            ) : (
              <span className={cn('nc-state', `nc-state-${a.state}`)}>{STATE_LABEL[a.state] ?? a.state}</span>
            )}
          </li>
        ))}
      </ul>
    </Shell>
  );
}

function Tables({ card }: { card: Any }) {
  return (
    <Shell tone="blue" icon="database" title={`Database · ${card.total} tables`}>
      <ul className="nc-tables">
        {(card.items ?? []).map((t: Any) => (
          <li key={t.table}>
            <code>{t.table}</code>
            <span className="nc-tables-holds">{t.holds}</span>
            <span className="nc-tables-rows">{t.rows == null ? '—' : Number(t.rows).toLocaleString()}</span>
          </li>
        ))}
      </ul>
    </Shell>
  );
}

function Pages({ card, h }: { card: Any; h: CardHandlers }) {
  return (
    <>
      {(card.items ?? []).map((p: Any) => (
        <Shell key={p.path} tone="gold" icon="web" title={p.title}>
          <p className="nc-body">{p.purpose}</p>
          {p.buttons?.length > 0 && (
            <div className="nc-pills">
              {p.buttons.map((b: Any) => (
                <span key={typeof b === 'string' ? b : b.label} className="nc-pill-tag">{typeof b === 'string' ? b : b.label}</span>
              ))}
            </div>
          )}
          <button type="button" className="nc-link" onClick={() => h.open(p.path)}>
            Open {p.title} <Icon name="arrow_forward" />
          </button>
        </Shell>
      ))}
    </>
  );
}

function Creative({ card }: { card: Any }) {
  const [copied, setCopied] = useState<number | null>(null);
  return (
    <Shell tone="pink" icon="edit_note" title="Approved ad copy">
      <div className="nc-creative">
        {(card.items ?? []).map((c: Any, i: number) => (
          <article key={i} className="nc-copy">
            <div className="nc-copy-tags">
              {c.angle && <span className="nc-pill-tag">{c.angle}</span>}
              {c.language && <span className="nc-pill-tag">{c.language}</span>}
            </div>
            <strong>{c.headline}</strong>
            {c.primaryText && <p>{c.primaryText}</p>}
            <button
              type="button"
              className="nc-copy-btn"
              onClick={() => {
                void navigator.clipboard?.writeText([c.headline, c.primaryText, c.description].filter(Boolean).join('\n'));
                setCopied(i);
              }}
            >
              <Icon name={copied === i ? 'check' : 'content_copy'} /> {copied === i ? 'Copied' : 'Copy'}
            </button>
          </article>
        ))}
      </div>
    </Shell>
  );
}

function Notice({ card, h }: { card: Any; h: CardHandlers }) {
  return (
    <Shell tone={card.tone === 'warn' ? 'warn' : 'info'} icon={card.tone === 'warn' ? 'warning' : 'info'} title={card.title}>
      {card.text && <p className="nc-body">{card.text}</p>}
      {card.path && (
        <button type="button" className="nc-link" onClick={() => h.open(card.path)}>
          Go there <Icon name="arrow_forward" />
        </button>
      )}
    </Shell>
  );
}

function Confirm({ card, h }: { card: Any; h: CardHandlers }) {
  const [state, setState] = useState<'idle' | 'busy' | 'done' | 'cancelled'>('idle');
  return (
    <Shell tone={card.danger ? 'warn' : 'green'} icon="verified_user" title={card.title} className="nc-confirm">
      {card.body && <p className="nc-body">{card.body}</p>}
      <p className="nc-note">Nothing changes until you confirm. This is recorded in Activity.</p>
      {state === 'done' ? (
        <p className="nc-done"><Icon name="check_circle" filled /> Done</p>
      ) : state === 'cancelled' ? (
        <p className="nc-note">Cancelled — nothing changed.</p>
      ) : (
        <div className="nc-actions">
          <button
            type="button"
            className={cn('nc-btn', card.danger ? 'nc-btn-danger' : 'nc-btn-primary')}
            disabled={state === 'busy'}
            onClick={async () => {
              setState('busy');
              try {
                await h.confirm(card.action);
                setState('done');
              } catch {
                setState('idle');
              }
            }}
          >
            {state === 'busy' ? <Icon name="progress_activity" className="animate-spin" /> : null} {card.confirmLabel ?? 'Confirm'}
          </button>
          <button type="button" className="nc-btn nc-btn-ghost" onClick={() => setState('cancelled')} disabled={state === 'busy'}>
            Cancel
          </button>
        </div>
      )}
    </Shell>
  );
}

function Claude({ card }: { card: Any }) {
  const [copied, setCopied] = useState<number | null>(null);
  return (
    <section className="nc-card nc-claude">
      <header className="nc-card-head">
        <span className="nc-claude-badge">✦ Claude</span>
      </header>
      <p className="nc-body nc-pre">{card.text}</p>
      {card.bullets?.length > 0 && (
        <ul className="nc-bullets">
          {card.bullets.map((b: string, i: number) => <li key={i}>{b}</li>)}
        </ul>
      )}
      {card.options?.length > 0 && (
        <div className="nc-options">
          {card.options.map((o: Any, i: number) => (
            <div key={i} className={cn('nc-option', o.flags?.length && 'nc-option-flag')}>
              <span className="nc-option-n">{i + 1}</span>
              <div className="nc-option-main">
                <span>{o.text}</span>
                {o.note && <small>{o.note}</small>}
                {o.flags?.length > 0 && <small className="nc-flag"><Icon name="gpp_maybe" /> Brand check: {o.flags.join(', ')}</small>}
              </div>
              <button
                type="button"
                className="nc-icon-btn"
                aria-label="Copy"
                onClick={() => {
                  void navigator.clipboard?.writeText(o.text);
                  setCopied(i);
                }}
              >
                <Icon name={copied === i ? 'check' : 'content_copy'} />
              </button>
            </div>
          ))}
        </div>
      )}
      {card.flags?.length > 0 && <p className="nc-flag"><Icon name="gpp_maybe" /> Brand check flagged: {card.flags.join(', ')}</p>}
      <p className="nc-note">AI suggestion — review before using. Publishing still goes through approval.</p>
    </section>
  );
}

export function ChatCards({ cards, h }: { cards: ChatCard[]; h: CardHandlers }) {
  const links = cards.filter((c) => c.type === 'link');
  return (
    <div className="nc-cards">
      {cards.map((card, i) => {
        const c = card as Any;
        switch (card.type) {
          case 'stats': return <Stats key={i} card={c} />;
          case 'ranking': return <Ranking key={i} card={c} />;
          case 'compare': return <Compare key={i} card={c} />;
          case 'lead': return <Lead key={i} card={c} />;
          case 'agents': return <Agents key={i} card={c} h={h} />;
          case 'tables': return <Tables key={i} card={c} />;
          case 'pages': return <Pages key={i} card={c} h={h} />;
          case 'creative': return <Creative key={i} card={c} />;
          case 'notice': return <Notice key={i} card={c} h={h} />;
          case 'confirm': return <Confirm key={i} card={c} h={h} />;
          case 'claude': return <Claude key={i} card={c} />;
          default: return null;
        }
      })}
      {links.length > 0 && (
        <div className="nc-link-row">
          {links.map((l, i) => (
            <button key={i} type="button" className="nc-chip-link" onClick={() => h.open(String((l as Any).path))}>
              {String((l as Any).label)} <Icon name="north_east" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
