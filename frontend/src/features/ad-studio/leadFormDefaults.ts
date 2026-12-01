import { msg } from '@/i18n/I18nContext';
import type { LeadFormQuestion, LeadFormSpec } from '@/types/adStudio';

/**
 * Default Meta lead form (Instant Form) for Eko's SBI / ESAF recruitment ads (docs/UNIFIED_PLATFORM_PLAN.md, Part A).
 * The answers map onto the lead qualification fields (docs/LEAD_QUALIFICATION.md): PIN code → pincode, education →
 * education level, invest → can invest, ESAF → ESAF answer. The `key`s are what the server maps on, so keep them stable.
 *
 * These are the words people see in the form (content sent to Meta, editable per campaign), not app UI text,
 * so they are not run through t().
 */
export const LEAD_FORM_KEYS = {
  fullName: 'full_name',
  phone: 'phone',
  pincode: 'pincode',
  education: 'education',
  canInvest: 'can_invest',
  esaf: 'esaf_interest',
} as const;

export const DEFAULT_LEAD_FORM_QUESTIONS: LeadFormQuestion[] = [
  { key: LEAD_FORM_KEYS.fullName, type: 'full_name', label: 'Full name' },
  { key: LEAD_FORM_KEYS.phone, type: 'phone', label: 'Phone number' },
  { key: LEAD_FORM_KEYS.pincode, type: 'zip', label: 'PIN code' },
  {
    key: LEAD_FORM_KEYS.education,
    type: 'custom',
    label: 'Highest education',
    options: ['10th', '12th or Intermediate', 'Graduate', 'Post-graduate'],
  },
  {
    key: LEAD_FORM_KEYS.canInvest,
    type: 'custom',
    label: 'Can you invest ₹3–5 lakh?',
    options: ['Yes', 'No'],
  },
  {
    key: LEAD_FORM_KEYS.esaf,
    type: 'custom',
    label: 'If not, would you consider ESAF (zero investment, ₹1,999 registration)?',
    options: ['Yes', 'No'],
  },
];

/** Question keys the qualification rules rely on; removing them is allowed but warned about. */
export const QUALIFYING_KEYS: string[] = [LEAD_FORM_KEYS.pincode, LEAD_FORM_KEYS.education, LEAD_FORM_KEYS.canInvest, LEAD_FORM_KEYS.esaf];

export function defaultLeadForm(): LeadFormSpec {
  return {
    intro: 'Become an SBI banking point (CSP) in your village. Share a few details and our team will call you.',
    questions: DEFAULT_LEAD_FORM_QUESTIONS.map((q) => ({
      ...q,
      options: q.options ? [...q.options] : undefined,
    })),
    privacyPolicyUrl: '',
    thankYouText: 'Thank you! Our team will call you within 2 working days.',
  };
}

/** Problems that stop a lead form from being saved (English source text; translate with t() when shown). */
export function leadFormProblems(form: LeadFormSpec, opts: { serverPrivacyUrl?: boolean } = {}): string[] {
  const out: string[] = [];
  const url = form.privacyPolicyUrl.trim();
  // The server's META_ADS_LEAD_FORM_PRIVACY_URL is used when the form leaves the link empty.
  if (url ? !/^https?:\/\/[^\s/]+\.[^\s]+/i.test(url) : !opts.serverPrivacyUrl)
    out.push(msg('Add the privacy policy link (an http(s) address). Meta requires it on every lead form.'));
  if (form.questions.length === 0) out.push(msg('Add at least one question.'));
  if (form.questions.some((q) => !q.label.trim())) out.push(msg('Every question needs text.'));
  if (form.questions.some((q) => q.type === 'custom' && q.options && q.options.filter((o) => o.trim()).length < 2))
    out.push(msg('A multiple-choice question needs at least two answers.'));
  if (!form.thankYouText.trim()) out.push(msg('Add a thank-you message.'));
  return out;
}
