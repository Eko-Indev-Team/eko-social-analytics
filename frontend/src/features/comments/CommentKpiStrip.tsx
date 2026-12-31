import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { TrendRow } from '@/components/ui/TrendTile';
import { msg, useT } from '@/i18n/I18nContext';
import { formatNumber } from '@/lib/format';
import type { CommentSummary } from '@/types/comments';
import { pct } from './commentMeta';

/**
 * Comment numbers in the two chosen looks: trend tiles (comments with the change vs last month, need a reply, possible
 * leads, average mood) and a progress panel for the mood split (positive, neutral and negative as a share of all
 * comments).
 */
export function CommentKpiStrip({ summary, onShowAwaiting, onShowLeads }: { summary: CommentSummary; onShowAwaiting: () => void; onShowLeads: () => void }) {
  const t = useT();
  const { totalComments: total, sentiment } = summary;
  const mood = (n: number) => ({ value: formatNumber(n), share: shareOf(n, total), caption: t('{pct} of all comments', { pct: pct(n, total) }) });
  return (
    <div className="space-y-4">
      <TrendRow>
        <KpiCard label={msg('Comments')} icon="chat_bubble" tone="teal" value={formatNumber(total)} delta={summary.totalDeltaPct} deltaLabel={msg('vs last month')} />
        <KpiCard label={msg('Need a reply')} icon="reply" tone="warning" value={formatNumber(summary.needsResponse)} onClick={onShowAwaiting} footnote={t('Click to show them')} />
        <KpiCard
          label={msg('Possible leads')}
          icon="person_add"
          value={formatNumber(summary.potentialLeads)}
          highlight
          onClick={onShowLeads}
          footnote={t('AI estimate from the comment text')}
        />
        <KpiCard
          label={msg('Average mood')}
          icon="mood"
          tone="ai"
          value={<span>{summary.avgSentimentScore}<span className="text-label-md font-normal opacity-80">/100</span></span>}
          footnote={t('{points} points vs last month', { points: `+${summary.avgSentimentDeltaPts}` })}
          hint={msg('Average feeling of all comments, from 0 (very negative) to 100 (very positive).')}
        />
      </TrendRow>
      <ProgressPanel title={msg('Comments')} icon="chat_bubble" total={formatNumber(total)} count={3}>
        <ProgressTile label={msg('Positive')} icon="sentiment_satisfied" color="mint" {...mood(sentiment.positive)} />
        <ProgressTile label={msg('Neutral')} icon="sentiment_neutral" color="sky" {...mood(sentiment.neutral)} />
        <ProgressTile label={msg('Negative')} icon="sentiment_dissatisfied" color="pink" {...mood(sentiment.negative)} />
      </ProgressPanel>
    </div>
  );
}
