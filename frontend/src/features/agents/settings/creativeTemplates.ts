import { msg } from '@/i18n/I18nContext';

/** Creative studio template library (mirrors backend/app/agents/creative_studio.py and Ad Studio's locked rules). */
export type CreativeAngle = 'earnings' | 'trust_sbi' | 'zero_investment_esaf' | 'community_women' | 'local_language';
export type CreativeLanguage = 'hindi' | 'english';

export interface CreativeTemplate {
  id: string;
  angle: CreativeAngle;
  language: CreativeLanguage;
  headline: string;
  primaryText: string;
  description: string;
  ctaText: string;
  enabled?: boolean;
}

export const CREATIVE_ANGLES: { id: CreativeAngle; label: string }[] = [
  { id: 'earnings', label: msg('Earnings') },
  { id: 'trust_sbi', label: msg('Trust / SBI brand') },
  { id: 'zero_investment_esaf', label: msg('Zero-investment ESAF') },
  { id: 'community_women', label: msg('Community / women') },
  { id: 'local_language', label: msg('Local language') },
];
export const CREATIVE_LANGUAGES: { id: CreativeLanguage; label: string }[] = [
  { id: 'hindi', label: msg('Hindi') },
  { id: 'english', label: msg('English') },
];
/** The 4 approved CTAs (Ad Studio `rules.APPROVED_CTAS`), used verbatim. */
export const APPROVED_CTAS = ['आज ही आवेदन करें', 'अभी आवेदन करें', 'आज ही शुरुआत करें', 'अभी जानकारी प्राप्त करें'];
const BANNED_PHRASES = ['Check Eligibility', 'पात्रता जांचें', 'पात्रता जांच'];
const PLACEHOLDERS = ['district', 'state'];

export const DEFAULT_CREATIVE_TEMPLATES: CreativeTemplate[] = [
  { id: 'earn-hi', angle: 'earnings', language: 'hindi', headline: 'SBI Kiosk Operator बनने का अवसर', primaryText: 'अपने इलाके में बैंकिंग सेवाओं से जुड़ें और स्थिर मासिक आय का अवसर पाएं।', description: 'स्थिर मासिक आय का अवसर', ctaText: 'आज ही आवेदन करें' },
  { id: 'earn-en', angle: 'earnings', language: 'english', headline: 'Earn a steady local income', primaryText: 'Become an SBI Kiosk Operator and build a steady monthly income serving people in your own area.', description: 'Steady monthly income', ctaText: 'आज ही आवेदन करें' },
  { id: 'sbi-hi', angle: 'trust_sbi', language: 'hindi', headline: 'SBI के साथ सीधा जुड़ाव', primaryText: 'अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं। SBI Kiosk Operator बनने का अवसर जानें।', description: 'SBI Kiosk Operator बनने का अवसर जानें', ctaText: 'अभी आवेदन करें' },
  { id: 'sbi-en', angle: 'trust_sbi', language: 'english', headline: 'Work with the trusted SBI name', primaryText: 'Run an SBI Customer Service Point in your area and bring trusted banking to your neighbours.', description: 'Training and support included', ctaText: 'अभी जानकारी प्राप्त करें' },
  { id: 'esaf-hi', angle: 'zero_investment_esaf', language: 'hindi', headline: 'बिना निवेश के बैंकिंग सेवा', primaryText: '12वीं पास हैं? ESAF बैंक के साथ बिना निवेश के अपने इलाके में बैंकिंग सेवाएं दें।', description: 'प्रशिक्षण एवं सहयोग उपलब्ध', ctaText: 'अभी जानकारी प्राप्त करें' },
  { id: 'esaf-en', angle: 'zero_investment_esaf', language: 'english', headline: 'Start with no investment', primaryText: '12th pass? Offer ESAF Bank banking services in your area with no investment.', description: 'Training and support included', ctaText: 'अभी जानकारी प्राप्त करें' },
  { id: 'women-hi', angle: 'community_women', language: 'hindi', headline: 'अपने इलाके में नई पहचान बनाएं', primaryText: 'महिलाओं के लिए सम्मानजनक काम: अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं।', description: 'अपने क्षेत्र में सम्मानजनक कार्य', ctaText: 'आज ही शुरुआत करें' },
  { id: 'women-en', angle: 'community_women', language: 'english', headline: 'A respected role in your community', primaryText: 'Women and community leaders: bring banking services to your neighbours as an SBI Kiosk Operator.', description: 'Respected work close to home', ctaText: 'आज ही शुरुआत करें' },
  { id: 'local-hi', angle: 'local_language', language: 'hindi', headline: '{district} में बैंकिंग सेवा केंद्र', primaryText: '{district} में अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं। SBI Kiosk Operator बनने का अवसर जानें।', description: 'अपने इलाके में बैंकिंग सेवाएं', ctaText: 'आज ही आवेदन करें' },
  { id: 'local-en', angle: 'local_language', language: 'english', headline: 'Banking for {district}', primaryText: 'Bring SBI banking services to {district}: become a Kiosk Operator in your own area.', description: 'Your area, your kiosk', ctaText: 'अभी आवेदन करें' },
];

/** Same checks as the server (`template_problems`): approved CTA, no eligibility wording, known placeholders. */
export function templateProblems(tpl: CreativeTemplate): string[] {
  const problems: string[] = [];
  if (!tpl.headline.trim() || !tpl.primaryText.trim()) problems.push(msg('Needs a headline and a primary text.'));
  if (!APPROVED_CTAS.includes(tpl.ctaText)) problems.push(msg('The call-to-action must be one of the 4 approved phrases.'));
  const text = `${tpl.headline} ${tpl.primaryText} ${tpl.description}`;
  if (BANNED_PHRASES.some((p) => text.toLowerCase().includes(p.toLowerCase()))) problems.push(msg('Eligibility-check wording is not allowed.'));
  const unknown = [...text.matchAll(/\{([a-z_]+)\}/g)].map((m) => m[1]).filter((p) => !PLACEHOLDERS.includes(p));
  if (unknown.length) problems.push(msg('Only the district and state placeholders can be used.'));
  return problems;
}

export function templatesOf(value: unknown): CreativeTemplate[] {
  if (!Array.isArray(value)) return DEFAULT_CREATIVE_TEMPLATES;
  return value
    .filter((t): t is Record<string, unknown> => typeof t === 'object' && t !== null)
    .map((t, i) => ({
      id: String(t.id ?? `tpl-${i + 1}`),
      angle: (CREATIVE_ANGLES.some((a) => a.id === t.angle) ? t.angle : 'earnings') as CreativeAngle,
      language: (t.language === 'english' ? 'english' : 'hindi') as CreativeLanguage,
      headline: String(t.headline ?? ''),
      primaryText: String(t.primaryText ?? ''),
      description: String(t.description ?? ''),
      ctaText: String(t.ctaText ?? APPROVED_CTAS[0]),
      enabled: t.enabled !== false,
    }));
}
