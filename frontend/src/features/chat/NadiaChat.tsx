/**
 * Chat with NADIA: a floating assistant that knows the app (pages, buttons, tables, agents) and the live numbers
 * (leads by campaign, best ads, Facebook vs Instagram, spend). Instant answers come from the API in milliseconds;
 * strategy and copy questions go to Claude through the owner's host bridge, capped per day and per 5 hours.
 *
 * - Opened from the top-bar pill (`openNadiaChat()`), Ctrl+/ toggles, Esc closes.
 * - Floats top-right under the bar; a full-screen sheet on phones.
 * - Changes (agents ON/OFF) always go through a confirm card; publishing, replies and ad spend are never done here.
 * - Voice: Web Speech API (see useVoice). Kept in the main bundle so it opens instantly.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { asset } from '@/lib/asset';
import { isDemoMode } from '@/lib/config';
import { cn } from '@/lib/format';
import { Icon } from '@/components/ui/Icon';
import { useAuth } from '@/app/AuthContext';
import { invalidateQueries } from '@/hooks/useQuery';
import { chatService, type ChatAction, type ChatReply, type ChatSummary } from '@/services/chat';
import { ChatCards, type CardHandlers } from './ChatCards';
import { useVoice } from './useVoice';

const TOGGLE_EVENT = 'nadia:chat-toggle';

/** Opens (or closes) the chat panel from anywhere, e.g. the top-bar pill. */
export function toggleNadiaChat() {
  window.dispatchEvent(new CustomEvent(TOGGLE_EVENT));
}

interface Msg {
  id: string;
  role: 'user' | 'bot';
  text: string;
  reply?: ChatReply;
  pending?: { questionId?: string; since: number };
  error?: boolean;
}

let summaryCache: ChatSummary | null = null;
let summaryPromise: Promise<ChatSummary> | null = null;
function loadSummary(force = false): Promise<ChatSummary> {
  if (!force && summaryPromise) return summaryPromise;
  summaryPromise = chatService.summary().then((s) => (summaryCache = s));
  summaryPromise.catch(() => (summaryPromise = null));
  return summaryPromise;
}

/**
 * Query-key prefixes of every view that shows agent state: the Agents page, inbox, runs and metrics, the agent settings
 * drawers (all `agents:…`) and the activity log (the change is logged as an activity event).
 */
export const AGENT_STATE_QUERY_PREFIXES = ['agents:', 'activity'] as const;

/** Applies a confirmed chat action (agents ON/OFF), then refreshes every open view of agent state so none shows the old one. */
export async function confirmChatAction(action: ChatAction): Promise<ChatReply> {
  const reply = await chatService.confirm({ ...action, lang: action.lang ?? 'en' });
  for (const prefix of AGENT_STATE_QUERY_PREFIXES) invalidateQueries(prefix);
  return reply;
}

const inr = (v: number | null | undefined) =>
  v == null ? '—' : v >= 1e5 ? `₹${(v / 1e5).toFixed(1)} L` : `₹${Math.round(v).toLocaleString('en-IN')}`;
const uid = () => Math.random().toString(36).slice(2, 10);

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  return <>{Math.max(0, Math.round((now - since) / 1000))}s</>;
}

export function NadiaChat() {
  const navigate = useNavigate();
  const auth = useAuth();
  const enabled = !isDemoMode && auth.status === 'authenticated';
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState('');
  const [summary, setSummary] = useState<ChatSummary | null>(summaryCache);
  const [busy, setBusy] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const polls = useRef<Map<string, number>>(new Map());

  const voice = useVoice((text) => void send(text));

  // Prefetch the welcome numbers when the browser is idle, so the panel opens with them.
  useEffect(() => {
    if (!enabled) return;
    const run = () => loadSummary().then(setSummary).catch(() => undefined);
    const w = window as Window & { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number };
    if (w.requestIdleCallback) w.requestIdleCallback(run, { timeout: 4000 });
    else window.setTimeout(run, 1500);
  }, [enabled]);

  useEffect(() => {
    const toggle = () => setOpen((o) => !o);
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === '/') {
        e.preventDefault();
        toggle();
      } else if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener(TOGGLE_EVENT, toggle);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener(TOGGLE_EVENT, toggle);
      window.removeEventListener('keydown', onKey);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    window.setTimeout(() => inputRef.current?.focus(), 30);
    if (enabled) loadSummary(true).then(setSummary).catch(() => undefined);
  }, [open, enabled]);

  // Keep the latest question at the top so its answer reads from the start (long card answers don't jump past it).
  useEffect(() => {
    const list = listRef.current;
    const users = list?.querySelectorAll<HTMLElement>('.nc-user');
    const last = users?.[users.length - 1];
    if (list && !last) list.scrollTo({ top: 0 });
    else if (list && last) list.scrollTo({ top: Math.max(0, last.offsetTop - list.offsetTop - 8), behavior: 'smooth' });
  }, [msgs]);

  useEffect(() => () => polls.current.forEach((t) => window.clearTimeout(t)), []);

  const update = (id: string, patch: Partial<Msg>) => setMsgs((m) => m.map((x) => (x.id === id ? { ...x, ...patch } : x)));

  const poll = useCallback((msgId: string, questionId: string) => {
    const tick = async () => {
      try {
        const r = await chatService.question(questionId);
        if (r.tier === 'waiting') {
          polls.current.set(msgId, window.setTimeout(tick, 1500));
          return;
        }
        polls.current.delete(msgId);
        setMsgs((m) => m.map((x) => (x.id === msgId ? { ...x, text: r.text, reply: r, pending: undefined } : x)));
        voice.say(r.text);
        loadSummary(true).then(setSummary).catch(() => undefined); // Claude calls left today
      } catch {
        polls.current.set(msgId, window.setTimeout(tick, 4000));
      }
    };
    polls.current.set(msgId, window.setTimeout(tick, 1200));
  }, [voice]);

  const send = useCallback(
    async (raw: string) => {
      const question = raw.trim().slice(0, 600);
      if (!question || busy) return;
      setInput('');
      const botId = uid();
      setMsgs((m) => [...m, { id: uid(), role: 'user', text: question }, { id: botId, role: 'bot', text: '', pending: { since: Date.now() } }]);
      if (!enabled) {
        update(botId, {
          pending: undefined,
          text: isDemoMode ? 'Chat with NADIA needs the live app — this is the sample-data build.' : 'Sign in to chat with NADIA.',
          error: true,
        });
        return;
      }
      setBusy(true);
      try {
        const r = await chatService.ask(question);
        if (r.tier === 'waiting' && r.question_id) {
          update(botId, { text: r.text, reply: r, pending: { questionId: r.question_id, since: Date.now() } });
          poll(botId, r.question_id);
          loadSummary(true).then(setSummary).catch(() => undefined);
        } else {
          update(botId, { text: r.text, reply: r, pending: undefined });
          voice.say(r.text);
          const auto = r.intent === 'open' ? r.cards.find((c) => c.type === 'link' && c.auto) : undefined;
          if (auto) navigate(String(auto.path));
        }
      } catch (e) {
        update(botId, { pending: undefined, error: true, text: e instanceof Error ? e.message : 'Something went wrong. Try again.' });
      } finally {
        setBusy(false);
      }
    },
    [busy, enabled, navigate, poll, voice],
  );

  const handlers: CardHandlers = {
    open: (path) => {
      navigate(path);
      if (window.matchMedia('(max-width: 640px)').matches) setOpen(false);
    },
    ask: (q) => void send(q),
    propose: (action, title, body) =>
      setMsgs((m) => [
        ...m,
        {
          id: uid(),
          role: 'bot',
          text: 'Please confirm this change.',
          reply: {
            tier: 'instant', lang: 'en', text: '', ms: 0, suggestions: [],
            cards: [{ type: 'confirm', action, title, body, confirmLabel: action.enabled ? 'Turn on' : 'Turn off', danger: !action.enabled }],
          },
        },
      ]),
    confirm: async (action: ChatAction) => {
      const r = await confirmChatAction(action);
      setMsgs((m) => [...m, { id: uid(), role: 'bot', text: r.text, reply: r }]);
      loadSummary(true).then(setSummary).catch(() => undefined);
    },
  };

  const s = summary?.snapshot;
  const claude = summary?.claude;
  const lang = voice.lang === 'hi-IN' ? 'hinglish' : 'en';
  const chips = summary?.suggestions?.[lang] ?? [];

  return (
    <>
      {open && <div className="nc-scrim" onClick={() => setOpen(false)} aria-hidden />}
      <div className={cn('nc-panel', open && 'nc-open')} role="dialog" aria-label="Chat with NADIA" aria-hidden={!open}>
        <header className="nc-head">
          <img src={asset('eko-logo.png')} alt="" className="nc-logo" />
          <div className="nc-head-text">
            <strong>Chat with NADIA</strong>
            <span>
              <span className="nc-live-dot" /> Live data
              {claude && (
                <>
                  {' · '}
                  <span className={cn(claude.online && !claude.blocked ? 'nc-ok' : 'nc-off')}>
                    ✦ Claude {claude.blocked ? 'paused' : claude.online ? `${Math.max(0, claude.calls_day_cap - claude.calls_day)} left today` : 'offline'}
                  </span>
                </>
              )}
            </span>
          </div>
          {msgs.length > 0 && (
            <button type="button" className="nc-icon-btn nc-head-btn" onClick={() => setMsgs([])} aria-label="New chat" title="New chat">
              <Icon name="edit_square" />
            </button>
          )}
          <button type="button" className="nc-icon-btn nc-head-btn" onClick={() => setOpen(false)} aria-label="Close (Esc)" title="Close (Esc)">
            <Icon name="close" />
          </button>
        </header>

        <div className="nc-body-scroll" ref={listRef}>
          {msgs.length === 0 ? (
            <div className="nc-welcome">
              <h3>Hi! Ask me anything about NADIA.</h3>
              <p>Leads, campaigns, ads, Facebook vs Instagram, spend, agents, pages and tables — in English, Hinglish or हिंदी. Type or tap the mic.</p>
              {isDemoMode && <p className="nc-demo-note"><Icon name="info" /> This is the sample-data build. Chat works on the live app.</p>}
              {s && (
                <div className="nc-tiles nc-welcome-tiles">
                  <div className="nc-tile nc-tone-gold"><span className="nc-tile-label">Leads</span><span className="nc-tile-value">{s.leads.toLocaleString()}</span></div>
                  <div className="nc-tile nc-tone-blue"><span className="nc-tile-label">Meta spend</span><span className="nc-tile-value">{inr(s.spend)}</span></div>
                  <div className="nc-tile nc-tone-pink"><span className="nc-tile-label">CPL</span><span className="nc-tile-value">{inr(s.cpl)}</span></div>
                  <div className="nc-tile nc-tone-green"><span className="nc-tile-label">Agents on</span><span className="nc-tile-value">{s.agents_on}/{s.agents_total}</span></div>
                </div>
              )}
              {s?.top_campaign && (
                <p className="nc-welcome-top"><Icon name="emoji_events" filled /> Top campaign: <b>{s.top_campaign}</b></p>
              )}
              <div className="nc-chips">
                {(chips.length ? chips : ['Which campaign brought the most leads?', 'Facebook vs Instagram — which is better?', 'Which ad performs best?']).map((c) => (
                  <button key={c} type="button" className="nc-chip-btn" onClick={() => void send(c)}>{c}</button>
                ))}
              </div>
            </div>
          ) : (
            msgs.map((m) =>
              m.role === 'user' ? (
                <div key={m.id} className="nc-msg nc-user"><p>{m.text}</p></div>
              ) : (
                <div key={m.id} className={cn('nc-msg nc-bot', m.error && 'nc-error')}>
                  {m.pending && !m.pending.questionId && !m.text ? (
                    <div className="nc-typing" aria-label="NADIA is typing"><span /><span /><span /></div>
                  ) : (
                    <>
                      {m.text && <p className="nc-text">{m.text}</p>}
                      {m.pending?.questionId && (
                        <div className="nc-thinking">
                          <span className="nc-orbit" />
                          <div>
                            <strong>✦ Claude is thinking</strong>
                            <span>Using NADIA's live numbers · <Elapsed since={m.pending.since} /></span>
                          </div>
                        </div>
                      )}
                      {m.reply && m.reply.cards.length > 0 && <ChatCards cards={m.reply.cards} h={handlers} />}
                      {m.reply && !m.pending && (
                        <div className="nc-meta">
                          {m.reply.tier === 'instant' && <span className="nc-badge nc-badge-instant">⚡ Instant · {Math.round(m.reply.ms)} ms</span>}
                          {m.reply.tier === 'cache' && <span className="nc-badge nc-badge-claude">✦ Claude · saved answer</span>}
                          {m.reply.tier === 'claude' && <span className="nc-badge nc-badge-claude">✦ Claude</span>}
                          {m.reply.tier === 'fallback' && <span className="nc-badge">Claude unavailable</span>}
                        </div>
                      )}
                      {m.reply && m.reply.suggestions.length > 0 && !m.pending && (
                        <div className="nc-chips nc-chips-inline">
                          {m.reply.suggestions.map((c) => (
                            <button key={c} type="button" className="nc-chip-btn" onClick={() => void send(c)}>{c}</button>
                          ))}
                        </div>
                      )}
                    </>
                  )}
                </div>
              ),
            )
          )}
        </div>

        <footer className="nc-foot">
          {voice.error && (
            <p className="nc-voice-error" role="alert">
              <Icon name="mic_off" /> {voice.error}
              <button type="button" className="nc-icon-btn" onClick={() => voice.setError(null)} aria-label="Dismiss"><Icon name="close" /></button>
            </p>
          )}
          <form
            className={cn('nc-input', voice.listening && 'nc-listening')}
            onSubmit={(e) => {
              e.preventDefault();
              void send(input);
            }}
          >
            <textarea
              ref={inputRef}
              rows={1}
              value={voice.listening ? voice.interim || input : input}
              placeholder={voice.listening ? (voice.lang === 'hi-IN' ? 'सुन रही हूँ… बोलिए' : 'Listening… speak now') : 'Ask NADIA… (Ctrl + /)'}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  void send(input);
                }
              }}
              maxLength={600}
              aria-label="Your question"
            />
            <div className="nc-input-tools">
              <div className="nc-lang" role="group" aria-label="Voice language">
                <button type="button" className={cn(voice.lang === 'hi-IN' && 'nc-on')} onClick={() => voice.setLang('hi-IN')}>हिं</button>
                <button type="button" className={cn(voice.lang === 'en-IN' && 'nc-on')} onClick={() => voice.setLang('en-IN')}>EN</button>
              </div>
              {voice.canSpeak && (
                <button
                  type="button"
                  className={cn('nc-icon-btn', voice.speak && 'nc-on')}
                  onClick={() => voice.setSpeak(!voice.speak)}
                  aria-pressed={voice.speak}
                  title={voice.speak ? 'Stop reading answers aloud' : 'Read answers aloud'}
                  aria-label="Read answers aloud"
                >
                  <Icon name={voice.speak ? 'volume_up' : 'volume_off'} />
                </button>
              )}
              <span title={voice.supported ? (voice.listening ? 'Stop listening' : 'Speak your question') : 'Voice works in Chrome, Edge and Safari'}>
                <button
                  type="button"
                  className={cn('nc-mic', voice.listening && 'nc-mic-on')}
                  disabled={!voice.supported}
                  onClick={() => (voice.listening ? voice.stop() : voice.start())}
                  aria-label={voice.listening ? 'Stop listening' : 'Speak'}
                >
                  <Icon name={voice.listening ? 'graphic_eq' : 'mic'} />
                </button>
              </span>
              <button type="submit" className="nc-send" disabled={!input.trim() || busy} aria-label="Send">
                <Icon name="arrow_upward" />
              </button>
            </div>
          </form>
          <p className="nc-foot-note">Changes need your click to confirm. NADIA never publishes, replies or changes ad spend from chat.</p>
        </footer>
      </div>
    </>
  );
}

/** Top-bar launcher pill. */
export function NadiaChatPill() {
  return (
    <button type="button" className="nc-pill" onClick={toggleNadiaChat} title="Chat with NADIA (Ctrl + /)" aria-label="Chat with NADIA">
      <span className="nc-pill-spark"><Icon name="auto_awesome" filled /></span>
      <span className="nc-pill-text">Ask NADIA</span>
      <kbd className="nc-pill-kbd">Ctrl /</kbd>
    </button>
  );
}
