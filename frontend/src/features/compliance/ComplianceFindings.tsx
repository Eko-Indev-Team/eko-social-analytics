import { useEffect, useState } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Notice } from '@/components/ui/Misc';
import { useT } from '@/i18n/I18nContext';
import { complianceService } from '@/services/compliance';
import type { ComplianceChannel, ComplianceFinding, ComplianceResult } from '@/types/compliance';

/** A check that could not run (network, server or permission error). Never treated as "no findings". */
export interface ComplianceCheckFailure {
  error: string;
}

export type ComplianceCheckState = ComplianceResult | ComplianceCheckFailure | null;

export const isComplianceFailure = (state: ComplianceCheckState): state is ComplianceCheckFailure => !!state && 'error' in state;

/** Debounced compliance check of a text: null while empty or not checked yet; a failed check returns its error. */
export function useComplianceCheck(text: string, channel: ComplianceChannel, audienceLanguage?: string | null, delayMs = 500): ComplianceCheckState {
  const [result, setResult] = useState<ComplianceCheckState>(null);
  useEffect(() => {
    if (!text.trim()) {
      setResult(null);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      complianceService
        .check(text, channel, audienceLanguage)
        .then((r) => !cancelled && setResult(r))
        .catch((e: unknown) => !cancelled && setResult({ error: e instanceof Error && e.message ? e.message : 'Unknown error' }));
    }, delayMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [text, channel, audienceLanguage, delayMs]);
  return result;
}

/** The findings list (block first). Used inline in New campaign, the Facebook composer and the settings test box. */
export function ComplianceFindingsList({ findings }: { findings: ComplianceFinding[] }) {
  const t = useT();
  return (
    <ul className="space-y-1.5" aria-label={t('Compliance findings')}>
      {findings.map((f) => (
        <li key={f.ruleId} className="flex flex-wrap items-start gap-2 text-body-sm">
          <Badge tone={f.severity === 'block' ? 'error' : 'amber'}>{f.severity === 'block' ? t('Must fix') : t('Warning')}</Badge>
          <span className="min-w-0 flex-1">
            <span className="font-semibold text-text-primary">{t(f.label)}</span>
            <span className="text-text-secondary"> — {t(f.message)}</span>
            <span className="text-text-tertiary"> ({t('found: {match}', { match: f.match })})</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Small inline warning: nothing when the text is clean; a visible warning when the check itself failed. */
export function ComplianceNotice({ result, className }: { result: ComplianceCheckState; className?: string }) {
  const t = useT();
  if (isComplianceFailure(result)) {
    return (
      <div data-testid="compliance-error" className={className}>
        <Notice tone="warning" icon="error" title={t('The compliance check could not run')}>
          {t('This text has not been checked. Review it yourself or try again. ({reason})', { reason: result.error })}
        </Notice>
      </div>
    );
  }
  if (!result || result.findings.length === 0) return null;
  return (
    <div data-testid="compliance-notice" className={className}>
      <Notice
        tone="warning"
        icon="policy"
        title={result.blocked ? t('Compliance: {n} problem(s) must be fixed before this goes out', { n: result.blocks }) : t('Compliance: {n} warning(s)', { n: result.warnings })}
      >
        <ComplianceFindingsList findings={result.findings} />
      </Notice>
    </div>
  );
}
