import { KpiCard, type KpiTone } from '@/components/ui/KpiCard';
import { ProgressPanel, ProgressTile, shareOf } from '@/components/ui/ProgressPanel';
import { TrendRow } from '@/components/ui/TrendTile';
import { msg, useT } from '@/i18n/I18nContext';
import { formatCompact, formatPercent } from '@/lib/format';
import type { Campaign, CampaignMetrics } from '@/types/domain';
import { pctDelta } from '../campaignUtils';

interface KpiDef {
  key: keyof CampaignMetrics;
  label: string;
  icon: string;
  tone: KpiTone;
  format: (v: number) => string;
  highlight?: boolean;
  hint?: string;
}

const MAIN: KpiDef[] = [
  { key: 'views', label: msg('Views'), icon: 'visibility', tone: 'teal', format: (v) => formatCompact(v) },
  { key: 'reach', label: msg('People reached'), icon: 'groups', tone: 'ai', format: (v) => formatCompact(v) },
  {
    key: 'engagementRate',
    label: msg('Engagement'),
    icon: 'favorite',
    tone: 'success',
    format: (v) => formatPercent(v),
    hint: msg('Likes, comments, shares and saves as a share of people reached.'),
  },
  { key: 'leads', label: msg('Leads'), icon: 'person_add', tone: 'gold', format: (v) => formatCompact(v), highlight: true },
];

const MORE: KpiDef[] = [
  { key: 'likes', label: msg('Likes'), icon: 'thumb_up', tone: 'ai', format: (v) => formatCompact(v) },
  { key: 'comments', label: msg('Comments'), icon: 'chat_bubble', tone: 'success', format: (v) => formatCompact(v) },
  { key: 'shares', label: msg('Shares'), icon: 'share', tone: 'teal', format: (v) => formatCompact(v) },
  { key: 'saves', label: msg('Saves'), icon: 'bookmark', tone: 'warning', format: (v) => formatCompact(v) },
];

const MORE_COLOR = { likes: 'pink', comments: 'mint', shares: 'sky', saves: 'amber' } as const;

/**
 * One campaign's numbers in the two chosen looks: trend tiles for views, reach, engagement and leads (change vs the
 * previous month), and a progress panel for likes, comments, shares and saves, each as a share of all interactions.
 */
export function CampaignKpiGrid({ metrics, baseline }: { metrics: CampaignMetrics; baseline: Campaign['baseline'] }) {
  const t = useT();
  const card = (k: KpiDef) => (
    <KpiCard
      key={k.key}
      label={k.label}
      icon={k.icon}
      tone={k.tone}
      highlight={k.highlight}
      hint={k.hint}
      value={k.format(metrics[k.key])}
      delta={pctDelta(metrics[k.key], baseline?.[k.key])}
      deltaLabel={msg('vs last month')}
    />
  );
  const interactions = MORE.reduce((a, k) => a + (metrics[k.key] ?? 0), 0);
  return (
    <section className="space-y-4" aria-label={t('Campaign numbers')}>
      <TrendRow>{MAIN.map(card)}</TrendRow>
      <ProgressPanel title={msg('Interactions')} icon="touch_app" total={formatCompact(interactions)}>
        {MORE.map((k) => (
          <ProgressTile
            key={k.key}
            label={k.label}
            icon={k.icon}
            color={MORE_COLOR[k.key as keyof typeof MORE_COLOR]}
            value={k.format(metrics[k.key])}
            share={shareOf(metrics[k.key], interactions)}
            caption={t('Share of all interactions')}
          />
        ))}
      </ProgressPanel>
    </section>
  );
}
