import type { ComplianceChannel, ComplianceFinding, ComplianceResult, ComplianceRule, ComplianceRuleEdit } from '@/types/compliance';

/**
 * The compliance rules engine for demo mode and the settings preview. Same defaults and behaviour as the server
 * (`backend/app/agents/compliance_rules.py`); in api mode the server's check is the one that counts.
 */
export const DEFAULT_COMPLIANCE_RULES: ComplianceRule[] = [
  {
    id: 'claim_guaranteed_income',
    category: 'banned_claim',
    label: 'Guaranteed income claim',
    severity: 'block',
    type: 'phrases',
    enabled: true,
    phrases: ['guaranteed income', 'guaranteed earning', 'guaranteed earnings', 'guaranteed salary', 'guaranteed profit', 'fixed income', 'fixed monthly income', 'assured income', 'pakki kamai', 'pakki income', 'guaranteed kamai', 'fix kamai', 'गारंटीड इनकम', 'गारंटीड कमाई', 'पक्की कमाई', 'निश्चित आय', 'गारंटी आय'],
    message: 'Do not promise a guaranteed or fixed income. Say that CSPs earn a commission on each transaction.',
  },
  {
    id: 'claim_100_guaranteed',
    category: 'banned_claim',
    label: '"100% guaranteed" claim',
    severity: 'block',
    type: 'regex',
    enabled: true,
    patterns: ['100\\s*(%|percent|pratishat|प्रतिशत)\\s*(guarantee[d]?|pakka|sure|गारंटी|पक्का)', '\\bguarantee[d]?\\s*100\\s*%'],
    message: 'Do not write "100% guaranteed" (or "100% pakka").',
  },
  {
    id: 'claim_no_risk',
    category: 'banned_claim',
    label: '"No risk" claim',
    severity: 'block',
    type: 'phrases',
    enabled: true,
    phrases: ['no risk', 'zero risk', 'risk free', 'risk-free', 'without any risk', 'koi risk nahi', 'bina risk', 'bilkul safe', 'कोई रिस्क नहीं', 'बिना जोखिम', 'कोई जोखिम नहीं', 'जोखिम मुक्त'],
    message: 'Every business has some risk. Do not say "no risk" or "risk free".',
  },
  {
    id: 'claim_government_job',
    category: 'banned_claim',
    label: 'Government or bank job claim',
    severity: 'block',
    type: 'phrases',
    enabled: true,
    phrases: ['government job', 'govt job', 'govt. job', 'sarkari naukri', 'sarkari job', 'bank job', 'bank ki naukri', 'permanent job', 'सरकारी नौकरी', 'बैंक की नौकरी', 'बैंक में नौकरी', 'पक्की नौकरी'],
    message: 'A CSP is a business partnership with Eko, not a government or bank job.',
  },
  {
    id: 'fake_urgency',
    category: 'banned_claim',
    label: 'Fake urgency',
    severity: 'warn',
    type: 'phrases',
    enabled: true,
    phrases: ['last chance', 'only today', 'today only', 'limited seats', 'offer ends today', 'hurry up', 'apply immediately', 'only few seats', 'sirf aaj', 'aaj hi apply', 'aakhri mauka', 'jaldi karein', 'jaldi karo', 'आखिरी मौका', 'सिर्फ आज', 'केवल आज', 'जल्दी करें', 'सीमित सीटें'],
    message: 'Avoid pressure words like "last chance" or "only today" unless there is a real deadline.',
  },
  {
    id: 'brand_sbi_impersonation',
    category: 'brand',
    label: 'Implies being SBI',
    severity: 'block',
    type: 'regex',
    enabled: true,
    patterns: [
      '\\bwe\\s+are\\s+(the\\s+)?(sbi|state\\s+bank)\\b',
      '\\b(sbi|state\\s+bank\\s+of\\s+india)\\s+official\\b',
      '\\bofficial\\s+(sbi|state\\s+bank)\\b',
      '\\bthis\\s+is\\s+(sbi|state\\s+bank)\\b',
      '\\b(sbi|state\\s+bank)\\s+(team|branch)\\s+(here|se)\\b',
      '\\bhum\\s+(sbi|state\\s+bank)\\s+(se\\s+)?(hai|hain)\\b',
      'हम\\s*(एसबीआई|sbi|स्टेट\\s*बैंक)\\s*(से)?\\s*(है|हैं)',
      '\\bsbi\\s+ki\\s+(taraf|or)\\s+se\\b',
    ],
    message: 'Do not imply that NADIA or Eko is SBI. Say "SBI CSP (Customer Service Point) through Eko".',
  },
  {
    id: 'brand_sbi_csp_wording',
    category: 'brand',
    label: 'SBI without "CSP"',
    severity: 'warn',
    type: 'builtin',
    check: 'sbi_without_csp',
    enabled: true,
    channels: ['post', 'ad'],
    message: 'When you name SBI, say "SBI CSP" or "SBI Customer Service Point" so it is clear this is a CSP, not the bank.',
  },
  {
    id: 'brand_esaf_name',
    category: 'brand',
    label: 'ESAF name',
    severity: 'warn',
    type: 'regex',
    enabled: true,
    patterns: ['\\besaf\\s+bank\\b'],
    message: 'The bank\'s name is "ESAF Small Finance Bank" (not "ESAF Bank").',
  },
  {
    id: 'meta_personal_attributes',
    category: 'meta_policy',
    label: 'Personal attributes (Meta policy)',
    severity: 'block',
    type: 'regex',
    enabled: true,
    patterns: [
      '\\bare\\s+you\\s+(poor|unemployed|jobless|in\\s+debt|broke|struggling|bankrupt|sick|disabled|divorced|depressed)\\b',
      "\\b(you\\s+are|you're)\\s+(poor|unemployed|jobless|in\\s+debt|broke)\\b",
      '\\bkya\\s+aap\\s+(berozgar|garib|gareeb|bekar|kangal|karz\\s+mein)\\b',
      '\\baap\\s+(berozgar|garib|gareeb)\\s+(ho|hain|hai)\\b',
      'क्या\\s+आप\\s+(बेरोजगार|गरीब|कर्ज\\s*में|बेकार)',
    ],
    message: 'Meta does not allow text that asserts or implies a personal attribute (finances, job, health). Talk about the opportunity instead.',
  },
  {
    id: 'meta_sensitive_words',
    category: 'meta_policy',
    label: 'Policy-sensitive words',
    severity: 'warn',
    type: 'phrases',
    enabled: true,
    phrases: ['get rich', 'rich quick', 'double your money', 'paisa double', 'loan guaranteed', 'instant loan', 'earn lakhs', 'lakhs per month', 'पैसा डबल', 'लाखों कमाएं'],
    message: 'Meta reviews "get rich" style money claims strictly; rephrase as commission per transaction.',
  },
  {
    id: 'pii_phone',
    category: 'pii',
    label: 'Phone number in public text',
    severity: 'block',
    type: 'builtin',
    check: 'phone',
    enabled: true,
    channels: ['public_reply', 'post', 'ad'],
    message: 'Do not post a phone number publicly. Ask the person to send a direct message or fill the form.',
  },
  {
    id: 'pii_aadhaar',
    category: 'pii',
    label: 'Aadhaar-like number',
    severity: 'block',
    type: 'builtin',
    check: 'aadhaar',
    enabled: true,
    channels: ['public_reply', 'post', 'ad', 'message', 'email'],
    message: 'A 12-digit Aadhaar-like number must never be posted or sent.',
  },
  {
    id: 'pii_email',
    category: 'pii',
    label: 'Email address in a public reply',
    severity: 'warn',
    type: 'builtin',
    check: 'email',
    enabled: true,
    channels: ['public_reply'],
    message: 'Avoid personal email addresses in public replies.',
  },
  {
    id: 'style_all_caps',
    category: 'style',
    label: 'ALL CAPS',
    severity: 'warn',
    type: 'builtin',
    check: 'all_caps',
    enabled: true,
    message: 'Too much text in capital letters reads as shouting (and Meta may reject the ad).',
  },
  {
    id: 'style_punctuation',
    category: 'style',
    label: 'Excessive punctuation',
    severity: 'warn',
    type: 'builtin',
    check: 'punctuation',
    enabled: true,
    message: 'Use at most one ! or ? at a time.',
  },
  {
    id: 'language_mismatch',
    category: 'language',
    label: 'Language does not match the audience',
    severity: 'warn',
    type: 'builtin',
    check: 'language_mismatch',
    enabled: true,
    message: 'The text is in a different language from its audience (for example an English reply to a Hindi comment).',
  },
];

const DEFAULT_IDS = new Map(DEFAULT_COMPLIANCE_RULES.map((r) => [r.id, r]));
const EDITABLE = ['enabled', 'severity', 'label', 'message', 'phrases', 'channels'] as const;
const DEVANAGARI = /[ऀ-ॿ]/g;
const LATIN = /[A-Za-z]/g;
const HINGLISH = new Set(
  'hai hain kya kaise kaisa kaisi mujhe mera meri mere chahiye kitna kitni kitne nahi nahin haan karna karein karo kahan kaha milega milegi sakte sakta sakti aap aapka hoga hogi bhai ji kab kyu kyun kyon accha achha acha toh tha thi lagega lagta batao bataye bataiye apna humko hume hamein wala wali gaon kaun jankari chahta chahti dijiye kijiye'.split(
    ' ',
  ),
);

export type DetectedLanguage = 'hi' | 'hinglish' | 'en';

export function detectLanguage(text: string): DetectedLanguage {
  const deva = (text.match(DEVANAGARI) ?? []).length;
  const latin = (text.match(LATIN) ?? []).length;
  if (deva && deva >= 0.3 * (deva + latin)) return 'hi';
  return (text.toLowerCase().match(/[a-z]+/g) ?? []).some((w) => HINGLISH.has(w)) ? 'hinglish' : 'en';
}

const AUDIENCE: Record<string, DetectedLanguage> = { hi: 'hi', hindi: 'hi', hinglish: 'hinglish', en: 'en', english: 'en' };
const LANGUAGE_NAME: Record<DetectedLanguage, string> = { hi: 'Hindi', hinglish: 'Hinglish', en: 'English' };

const normalize = (text: string) => text.normalize('NFC').replace(/\s+/g, ' ').trim().toLowerCase();
const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

function phraseRe(phrase: string): RegExp | null {
  const p = normalize(phrase);
  if (!p) return null;
  const escaped = escapeRe(p).replace(/ /g, '\\s+');
  return /[ऀ-ॿ]/.test(p) ? new RegExp(escaped) : new RegExp(`(?<![a-z0-9])${escaped}(?![a-z0-9])`);
}

function maskDigits(value: string) {
  const d = value.replace(/\D/g, '');
  return d.length > 4 ? `${d.slice(0, 2)}${'•'.repeat(d.length - 4)}${d.slice(-2)}` : '•'.repeat(d.length);
}

const PHONE = /(?<![\d+])(?:\+91[\s-]?|91[\s-]|0)?[6-9](?:[\s-]?\d){9}(?!\d)/g;
const AADHAAR = /(?<!\d)[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?!\d)/g;
const EMAIL = /[\w.+-]+@[\w-]+\.[\w.-]+/g;
const CAPS_OK = new Set(['SBI', 'CSP', 'ESAF', 'EKO', 'AEPS', 'PIN', 'KYC', 'ATM', 'UPI', 'DM', 'IST', 'NADIA']);

function builtin(check: string | undefined, text: string, audienceLanguage?: string | null): string | null {
  switch (check) {
    case 'phone':
      return (text.match(PHONE) ?? []).slice(0, 3).map(maskDigits).join(', ') || null;
    case 'aadhaar':
      return (text.match(AADHAAR) ?? []).slice(0, 3).map(maskDigits).join(', ') || null;
    case 'email':
      return (text.match(EMAIL) ?? []).slice(0, 3).map((e) => `${e.slice(0, 2)}…@${e.split('@')[1]}`).join(', ') || null;
    case 'all_caps': {
      const letters = text.match(LATIN) ?? [];
      const upper = letters.filter((c) => c === c.toUpperCase()).length;
      const capsWords = (text.match(/\b[A-Z]{3,}\b/g) ?? []).filter((w) => !CAPS_OK.has(w));
      return (letters.length >= 12 && upper / letters.length > 0.7) || capsWords.length >= 3 ? capsWords.slice(0, 5).join(' ') || text.slice(0, 40) : null;
    }
    case 'punctuation': {
      const found = text.match(/[!?]{3,}|[!?](?:\s*[!?]){2,}/);
      const bangs = (text.match(/!/g) ?? []).length;
      return found ? found[0] : bangs > 3 ? '!'.repeat(bangs) : null;
    }
    case 'sbi_without_csp': {
      const low = text.toLowerCase();
      return /\bsbi\b|एसबीआई|state bank/.test(low) && !/\bcsp\b|customer service point|ग्राहक सेवा केंद्र|सीएसपी|kiosk|कियोस्क|\bbc\b/.test(low) ? 'SBI' : null;
    }
    case 'language_mismatch': {
      const audience = AUDIENCE[String(audienceLanguage ?? '').toLowerCase()];
      if (!audience) return null;
      const lang = detectLanguage(text);
      const ok = lang === audience || lang === 'hinglish' || audience === 'hinglish';
      return ok ? null : `text ${LANGUAGE_NAME[lang]}, audience ${LANGUAGE_NAME[audience]}`;
    }
    default:
      return null;
  }
}

/** Built-in rules with the workspace's edits applied, followed by its custom phrase rules (same merge as the server). */
export function effectiveRules(saved: ComplianceRuleEdit[] | null | undefined): ComplianceRule[] {
  const overrides = new Map<string, ComplianceRuleEdit>();
  const custom: ComplianceRuleEdit[] = [];
  for (const r of saved ?? []) {
    if (!r || typeof r !== 'object' || !r.id) continue;
    if (DEFAULT_IDS.has(r.id)) overrides.set(r.id, r);
    else custom.push(r);
  }
  const apply = (base: ComplianceRule, edit?: ComplianceRuleEdit): ComplianceRule => {
    const out: ComplianceRule = { ...base, builtIn: DEFAULT_IDS.has(base.id) };
    for (const key of EDITABLE) if (edit && edit[key] !== undefined && edit[key] !== null) (out as unknown as Record<string, unknown>)[key] = edit[key];
    if (out.severity !== 'block' && out.severity !== 'warn') out.severity = 'warn';
    return out;
  };
  const seen = new Set(DEFAULT_IDS.keys());
  const out = DEFAULT_COMPLIANCE_RULES.map((r) => apply(r, overrides.get(r.id)));
  for (const c of custom) {
    if (seen.has(c.id)) continue;
    seen.add(c.id);
    out.push(apply({ id: c.id, category: 'custom', label: c.id, severity: 'warn', type: 'phrases', message: '', enabled: true, phrases: [] }, c));
  }
  return out;
}

export function checkContent(
  text: string,
  context: { channel?: ComplianceChannel; audienceLanguage?: string | null } = {},
  rules: ComplianceRule[] = effectiveRules([]),
): ComplianceFinding[] {
  if (!text.trim()) return [];
  const raw = text.slice(0, 20_000);
  const norm = normalize(raw);
  const channel = context.channel ?? 'public_reply';
  const findings: ComplianceFinding[] = [];
  for (const rule of rules) {
    if (!rule.enabled) continue;
    if (rule.channels?.length && !rule.channels.includes(channel)) continue;
    let match: string | null = null;
    if (rule.type === 'phrases') {
      for (const phrase of rule.phrases ?? []) {
        const m = phraseRe(phrase)?.exec(norm);
        if (m) {
          match = m[0];
          break;
        }
      }
    } else if (rule.type === 'regex') {
      for (const pattern of rule.patterns ?? DEFAULT_IDS.get(rule.id)?.patterns ?? []) {
        const m = new RegExp(pattern, 'i').exec(norm);
        if (m) {
          match = m[0];
          break;
        }
      }
    } else {
      match = builtin(rule.check ?? DEFAULT_IDS.get(rule.id)?.check, raw, context.audienceLanguage);
    }
    if (match) findings.push({ ruleId: rule.id, label: rule.label, category: rule.category, severity: rule.severity, message: rule.message, match: match.slice(0, 80) });
  }
  return findings.sort((a, b) => Number(a.severity !== 'block') - Number(b.severity !== 'block') || a.ruleId.localeCompare(b.ruleId));
}

export function summarize(findings: ComplianceFinding[]): ComplianceResult {
  const blocks = findings.filter((f) => f.severity === 'block').length;
  return { findings, blocked: blocks > 0, blocks, warnings: findings.length - blocks };
}
