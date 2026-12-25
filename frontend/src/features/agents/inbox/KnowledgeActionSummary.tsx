import { KnowledgeChange } from '../KnowledgeSection';
import type { ActionSummaryProps } from './AdsActionSummary';

/** propose_kb_change: the agent's own knowledge entry before and after the proposed change. */
export function KnowledgeChangeSummary({ payload }: ActionSummaryProps) {
  return <KnowledgeChange payload={payload} />;
}
