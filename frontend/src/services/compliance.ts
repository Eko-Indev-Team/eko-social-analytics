import { mutateSource, fromSource } from '@/lib/api/source';
import { checkContent, DEFAULT_COMPLIANCE_RULES, effectiveRules, summarize } from '@/features/compliance/complianceRules';
import type { ComplianceChannel, ComplianceResult, ComplianceRulesOut } from '@/types/compliance';

/**
 * compliance_guard checks. Api mode: `POST /agents/compliance/check` with the workspace's rules. Demo mode: the same
 * rules run in the browser (built-in defaults; nothing is sent anywhere).
 */
export const complianceService = {
  check: (text: string, channel: ComplianceChannel = 'post', audienceLanguage?: string | null) =>
    mutateSource<ComplianceResult>(() => summarize(checkContent(text, { channel, audienceLanguage })), {
      method: 'post',
      path: '/agents/compliance/check',
      body: { text, channel, ...(audienceLanguage ? { audienceLanguage } : {}) },
    }),

  rules: () =>
    fromSource<ComplianceRulesOut>(
      () => ({ rules: effectiveRules([]), defaults: effectiveRules([]), defaultIds: DEFAULT_COMPLIANCE_RULES.map((r) => r.id) }),
      '/agents/compliance/rules',
    ),
};
