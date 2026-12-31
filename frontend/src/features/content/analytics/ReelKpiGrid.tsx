import { AiBadge } from '@/components/ui/Badge';
import { Icon } from '@/components/ui/Icon';
import { InfoTip } from '@/components/ui/InfoTip';
import { KpiCard } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatNumber, formatPercent } from '@/lib/format';
import { ratio } from '../contentMeta';
import type { AnalyticsPageData } from './model';

/** This post's numbers in the two chosen looks: trend tiles for views, reach, engagement and leads; a progress panel for
 * likes, comments, shares and saves, each as a share of all interactions. */
export function ReelKpiGrid({ data }: { data: AnalyticsPageData }) {
  const t = useT();
  const { item, analytics, overview } = data;
  const m = item.metrics;
  const story = item.type === 'story';
  const accountEr = overview.engagementRate.value;
  const storyHint = msg('Not tracked for Stories');
  // Stories do not track likes, comments or saves, so no shares of a whole are shown for them.
  const interactions = m.likes + m.comments + m.shares + m.saves;
  const part = (n: number) => (story ? {} : { share: shareOf(n, interactions), caption: t('Share of all interactions') });

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <KpiCard
          label={msg('Views')}
          icon="visibility"
          tone="teal"
          value={formatCompact(m.views)}
          delta={analytics?.viewsDeltaPct}
          deltaLabel={msg('vs your usual for this type')}
        />
        <KpiCard label={msg('People reached')} icon="groups" tone="ai" value={formatCompact(m.reach)} />
        <KpiCard
          label={msg('Engagement')}
          icon="favorite"
          tone="success"
          value={formatPercent(m.engagementRate)}
          delta={analytics?.engagementDeltaPct}
          deltaLabel={msg('vs your usual for this type')}
          footnote={m.engagementRate >= accountEr ? t('Above your average ({value})', { value: formatPercent(accountEr) }) : t('Below your average ({value})', { value: formatPercent(accountEr) })}
        />
        <KpiCard
          label={msg('Leads')}
          icon="person_add"
          value={formatNumber(m.leads)}
          highlight
          footnote={m.comments > 0 ? t('{pct} of comments became leads', { pct: formatPercent(ratio(m.leads, m.comments), 1) }) : undefined}
        />
      </div>
      <ProgressPanel title={msg('Interactions')} icon="touch_app" total={story ? undefined : formatCompact(interactions)} count={2}>
        <ProgressTile label={msg('Likes')} icon="thumb_up" color="pink" value={story ? '—' : formatCompact(m.likes)} hint={story ? storyHint : undefined} {...part(m.likes)} />
        <ProgressTile label={msg('Comments')} icon="chat_bubble" color="mint" value={story ? '—' : formatNumber(m.comments)} hint={story ? msg('Story replies arrive as DMs') : undefined} {...part(m.comments)} />
        <ProgressTile label={msg('Shares')} icon="share" color="sky" value={formatNumber(m.shares)} {...part(m.shares)} />
        <ProgressTile label={msg('Saves')} icon="bookmark" color="amber" value={story ? '—' : formatCompact(m.saves)} hint={story ? storyHint : undefined} {...part(m.saves)} />
      </ProgressPanel>
    </div>
  );
}

/** Short AI summary of this post (or an honest "none yet" line). */
export function AiVerdictBanner({ data }: { data: AnalyticsPageData }) {
  const t = useT();
  const verdict = data.analytics?.verdict;
  return (
    <div className="bg-ai-subtle border border-ai-border rounded-xl p-4 flex items-start gap-3">
      <span className="w-9 h-9 rounded-full bg-surface-card text-ai-accent flex items-center justify-center shrink-0">
        <Icon name="auto_awesome" className="text-[1.125rem]" />
      </span>
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2 mb-1">
          <span className="font-semibold text-text-primary">{t('AI summary')}</span>
          <AiBadge />
          <InfoTip text={t('Written by AI from sample data. Check before you act on it.')} className="ml-auto" />
        </div>
        {verdict ? (
          <>
            <p className="text-label-md font-semibold text-text-primary">{verdict.title}</p>
            <p className="text-body-sm text-text-secondary mt-0.5">{verdict.body}</p>
          </>
        ) : (
          <p className="text-body-sm text-text-secondary">{t('No AI summary for this post yet.')}</p>
        )}
      </div>
    </div>
  );
}
