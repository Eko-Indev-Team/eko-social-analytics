import { Area, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ChartLegend } from '@/components/charts/TrendChart';
import { chartTooltipStyle } from '@/components/charts/chartTheme';
import { useT } from '@/i18n/I18nContext';
import { formatCompact, formatDate, formatNumber } from '@/lib/format';
import type { FacebookDailyPoint } from '@/types/facebook';
import { FB_BLUE } from './facebookMeta';

const REACH_COLOR = 'var(--chart-muted)';

/**
 * Followers (Facebook blue line, left scale) and daily reach (soft muted area, right scale) by day. Same chart
 * styling as the dashboard trends: dashed grid, no axis lines, themed tooltip.
 */
export function FacebookGrowthChart({ daily, height = 260 }: { daily: FacebookDailyPoint[]; height?: number }) {
  const t = useT();
  const followersLabel = t('Followers');
  const reachLabel = t('People reached');
  const data = daily.map((d) => ({
    ...d,
    label: formatDate(d.date, { year: false }),
  }));
  return (
    <div>
      <div
        role="img"
        aria-label={t('Followers and people reached by day, last {days} days', {
          days: daily.length,
        })}
        style={{ height }}
        className="w-full"
      >
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 10, right: 8, left: 8, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--chart-track)" strokeDasharray="4 4" />
            <XAxis
              dataKey="label"
              tickLine={false}
              axisLine={false}
              tick={{ fill: 'var(--app-muted)', fontSize: 11 }}
              interval={4}
              dy={8}
              padding={{ left: 14, right: 14 }}
            />
            <YAxis yAxisId="followers" hide domain={['dataMin - 40', 'dataMax + 20']} />
            <YAxis yAxisId="reach" hide orientation="right" domain={[0, (max: number) => Math.round(max * 1.6)]} />
            <Tooltip
              cursor={{
                stroke: 'var(--app-border-strong)',
                strokeDasharray: '3 3',
              }}
              contentStyle={chartTooltipStyle}
              labelStyle={{ color: 'var(--app-text)', fontWeight: 600 }}
              formatter={(value: number, name: string) => [
                name === 'followers' ? formatNumber(value) : formatCompact(value),
                name === 'followers' ? followersLabel : reachLabel,
              ]}
            />
            <Area
              yAxisId="reach"
              type="monotone"
              dataKey="reach"
              stroke={REACH_COLOR}
              strokeWidth={1.5}
              fill={REACH_COLOR}
              fillOpacity={0.12}
              dot={false}
              activeDot={{ r: 3 }}
            />
            <Line
              yAxisId="followers"
              type="monotone"
              dataKey="followers"
              stroke={FB_BLUE}
              strokeWidth={2.5}
              dot={false}
              activeDot={{ r: 4, stroke: 'var(--app-surface)', strokeWidth: 2 }}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="pt-2">
        <ChartLegend
          items={[
            { label: followersLabel, color: FB_BLUE },
            { label: reachLabel, color: REACH_COLOR },
          ]}
        />
      </div>
    </div>
  );
}
