import { useEffect, useState } from 'react';
import { Badge } from '@/components/ui/Badge';
import { Notice } from '@/components/ui/Misc';
import { useT } from '@/i18n/I18nContext';
import { complianceService } from '@/services/compliance';
import type { ComplianceChannel, ComplianceFinding, ComplianceResult } from '@/types/compliance';

/** Debounced compliance check of a text (null while empty or not checked yet; a failed check shows nothing). */
export function useComplianceCheck(text: string, channel: ComplianceChannel, audienceLanguage?: string | null, delayMs = 500): ComplianceResult | null {
  const [result, setResult] = useState<ComplianceResult | null>(null);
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
        .catch(() => !cancelled && setResult(null));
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

/** Small inline warning: nothing when the text is clean. */
export function ComplianceNotice({ result, className }: { result: ComplianceResult | null; className?: string }) {
  const t = useT();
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
