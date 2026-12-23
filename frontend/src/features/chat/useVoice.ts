/**
 * Voice for Chat with NADIA: speak a question instead of typing it.
 *
 * Uses the browser's Web Speech API (SpeechRecognition / webkitSpeechRecognition in Chrome, Edge and Safari).
 * Chrome sends the audio to Google's speech service to turn it into text. Firefox has no SpeechRecognition, so the
 * mic is shown disabled there. Words heard so far show in the input (interim results); the final text is sent
 * exactly like a typed question. Speaking answers aloud (speechSynthesis) stays off until the person turns it on.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

export type VoiceLang = 'hi-IN' | 'en-IN';

interface Alternative { transcript: string }
interface Result { isFinal: boolean; 0: Alternative; length: number }
interface ResultEvent { results: ArrayLike<Result> }
interface Recognition {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  maxAlternatives: number;
  onresult: ((e: ResultEvent) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  onstart: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

const LANG_KEY = 'nadia-chat-voice-lang';
const SPEAK_KEY = 'nadia-chat-speak';

function stored(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}
function store(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* storage blocked: the choice lasts for this page only */
  }
}

const ERRORS: Record<string, string> = {
  'not-allowed': 'Microphone permission was blocked. Click the 🔒 in the address bar → Microphone → Allow.',
  'service-not-allowed': 'Microphone permission was blocked. Click the 🔒 in the address bar → Microphone → Allow.',
  'no-speech': "I didn't hear anything. Tap the mic and speak again.",
  'audio-capture': 'No microphone found. Plug one in and try again.',
  network: 'Voice needs an internet connection to turn speech into text.',
  'language-not-supported': 'This browser cannot listen in that language. Try EN.',
};

export function useVoice(onFinal: (text: string) => void) {
  const Ctor = recognitionCtor();
  const [lang, setLangState] = useState<VoiceLang>(() => (stored(LANG_KEY) === 'en-IN' ? 'en-IN' : 'hi-IN'));
  const [speak, setSpeakState] = useState(() => stored(SPEAK_KEY) === '1');
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState('');
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<Recognition | null>(null);
  const finalRef = useRef(onFinal);
  finalRef.current = onFinal;

  const setLang = (l: VoiceLang) => {
    setLangState(l);
    store(LANG_KEY, l);
  };
  const setSpeak = (on: boolean) => {
    setSpeakState(on);
    store(SPEAK_KEY, on ? '1' : '0');
    if (!on) window.speechSynthesis?.cancel();
  };

  const stop = useCallback(() => rec.current?.stop(), []);

  const start = useCallback(() => {
    if (!Ctor) return;
    rec.current?.abort();
    window.speechSynthesis?.cancel();
    setError(null);
    setInterim('');
    const r = new Ctor();
    r.lang = lang;
    r.interimResults = true;
    r.continuous = false;
    r.maxAlternatives = 1;
    let sent = false;
    r.onstart = () => setListening(true);
    r.onresult = (e) => {
      let heard = '';
      let final = '';
      for (let i = 0; i < e.results.length; i++) {
        const res = e.results[i];
        if (res.isFinal) final += res[0].transcript;
        else heard += res[0].transcript;
      }
      setInterim((final + heard).trim());
      if (final.trim() && !sent) {
        sent = true;
        setInterim('');
        finalRef.current(final.trim());
      }
    };
    r.onerror = (e) => {
      if (e.error !== 'aborted') setError(ERRORS[e.error] ?? `Voice did not work (${e.error}).`);
    };
    r.onend = () => {
      setListening(false);
      rec.current = null;
    };
    rec.current = r;
    try {
      r.start();
    } catch {
      setListening(false);
    }
  }, [Ctor, lang]);

  useEffect(
    () => () => {
      rec.current?.abort();
      window.speechSynthesis?.cancel();
    },
    [],
  );

  /** Reads the first line of an answer aloud, when the speaker is on. */
  const say = useCallback(
    (text: string) => {
      if (!speak || !('speechSynthesis' in window)) return;
      const line = text.replace(/\*\*|`/g, '').split('\n')[0].slice(0, 260).trim();
      if (!line) return;
      const u = new SpeechSynthesisUtterance(line);
      const answerLang = /[\u0900-\u097F]/.test(line) ? 'hi-IN' : lang;
      u.lang = answerLang;
      const voice = window.speechSynthesis.getVoices().find((v) => v.lang.replace('_', '-').startsWith(answerLang.slice(0, 2)));
      if (voice) u.voice = voice;
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(u);
    },
    [speak, lang],
  );

  return {
    supported: !!Ctor,
    canSpeak: typeof window !== 'undefined' && 'speechSynthesis' in window,
    lang, setLang, speak, setSpeak, listening, interim, error, setError, start, stop, say,
  };
}
