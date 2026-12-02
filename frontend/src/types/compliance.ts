/** compliance_guard (docs/AGENTS_PLAN.md #6) — mirrors `backend/app/agents/compliance_rules.py`. */

export type ComplianceSeverity = 'block' | 'warn';
export type ComplianceChannel = 'public_reply' | 'post' | 'ad' | 'message' | 'email';
export type ComplianceRuleType = 'phrases' | 'regex' | 'builtin';

export interface ComplianceFinding {
  ruleId: string;
  label: string;
  category: string;
  severity: ComplianceSeverity;
  message: string;
  /** What matched (phone and Aadhaar numbers are masked). */
  match: string;
}

export interface ComplianceResult {
  findings: ComplianceFinding[];
  blocked: boolean;
  blocks: number;
  warnings: number;
}

export interface ComplianceRule {
  id: string;
  category: string;
  label: string;
  severity: ComplianceSeverity;
  type: ComplianceRuleType;
  message: string;
  enabled: boolean;
  phrases?: string[];
  patterns?: string[];
  check?: string;
  channels?: ComplianceChannel[] | null;
  builtIn?: boolean;
}

/** What a workspace saves in the compliance_guard settings: overrides of built-in rules (same id) and custom phrase rules. */
export type ComplianceRuleEdit = Partial<Pick<ComplianceRule, 'enabled' | 'severity' | 'label' | 'message' | 'phrases' | 'channels'>> & { id: string };

export interface ComplianceRulesOut {
  rules: ComplianceRule[];
  defaults: ComplianceRule[];
  defaultIds: string[];
}
