import { useT } from "@/i18n/I18nContext";
import { KpiCard } from "@/components/ui/KpiCard";
import { ProgressPanel, ProgressTile, shareOf } from "@/components/ui/ProgressPanel";
import { TrendRow } from "@/components/ui/TrendTile";
import { Notice } from "@/components/ui/Misc";
import { Skeleton } from "@/components/ui/States";
import type { AdsSummary } from "@/types/ads";
import { formatCount, formatInr, formatInrPrecise } from "./adsFormat";
import { SpentSplitLine } from "./PlatformCostComparison";

/** Ads dashboard numbers: trend tiles for spend, leads and cost per lead; a progress panel for running ads, strongly
 * qualified leads and each platform's share of spend. */
export function AdsKpis({ summary }: { summary: AdsSummary }) {
  const t = useT();
  const strong =
    summary.qualificationCounts.sbi_strong +
    summary.qualificationCounts.esaf_strong;
  const missing = summary.insightsMissing ?? [];
  const spendTiles = summary.byPlatform;
  return (
    <div className="space-y-3">
      {missing.length > 0 && (
        <Notice
          tone="warning"
          icon="warning"
          title={t("Numbers for {count} ads could not be read from Meta", {
            count: missing.length,
          })}
        >
          {t(
            "These ads are left out of the totals below until the next successful refresh: {names}",
            {
              names: missing.map((m) => m.adName ?? m.adId).join(", "),
            },
          )}
        </Notice>
      )}
      <TrendRow cols={3}>
        <KpiCard
          label="Total spent"
          icon="payments"
          tone="gold"
          value={formatInr(summary.spend)}
          footnote={
            summary.byPlatform && (
              <SpentSplitLine
                facebook={summary.byPlatform.facebook.spend}
                instagram={summary.byPlatform.instagram.spend}
              />
            )
          }
        />
        <KpiCard
          label="Leads"
          icon="contact_page"
          tone="teal"
          value={formatCount(summary.leads)}
          hint="People who filled the form in an ad."
          footnote={t("{count} website signups", {
            count: formatCount(summary.websiteSignups),
          })}
        />
        <KpiCard
          label="Cost per ad lead"
          icon="price_check"
          tone="ai"
          hint="Only ad leads count, because that is where the money is spent: total spent on ads divided by ad leads. Comment and DM leads are free."
          value={formatInrPrecise(summary.costPerLead)}
          footnote={t("{cost} per strong lead", {
            cost: formatInrPrecise(summary.costPerQualifiedLead),
          })}
        />
      </TrendRow>
      <ProgressPanel count={spendTiles ? 4 : 2}>
        <ProgressTile
          label="Ads running"
          icon="play_circle"
          color="mint"
          value={formatCount(summary.activeAdCount)}
          share={shareOf(summary.activeAdCount, summary.adCount)}
          caption={t("{active} of {total} ads running", {
            active: summary.activeAdCount,
            total: summary.adCount,
          })}
        />
        <ProgressTile
          label="Strongly qualified"
          icon="verified"
          color="amber"
          value={formatCount(strong)}
          share={shareOf(strong, summary.leads)}
          hint="Strongly qualified for SBI or ESAF."
          caption={`${t("Share of all leads")} · ${t("SBI {sbi} · ESAF {esaf}", {
            sbi: summary.qualificationCounts.sbi_strong,
            esaf: summary.qualificationCounts.esaf_strong,
          })}`}
        />
        {spendTiles && (
          <>
            <ProgressTile
              label="Facebook spend"
              icon="thumb_up"
              color="sky"
              value={formatInr(spendTiles.facebook.spend)}
              share={shareOf(spendTiles.facebook.spend, summary.spend)}
              caption={t("Share of total spent")}
            />
            <ProgressTile
              label="Instagram spend"
              icon="photo_camera"
              color="pink"
              value={formatInr(spendTiles.instagram.spend)}
              share={shareOf(spendTiles.instagram.spend, summary.spend)}
              caption={t("Share of total spent")}
            />
          </>
        )}
      </ProgressPanel>
    </div>
  );
}

export function AdsKpisSkeleton() {
  return (
    <div className="grid gap-4 grid-cols-2 lg:grid-cols-4" aria-hidden>
      {Array.from({ length: 4 }, (_, i) => (
        <Skeleton key={i} className="h-28" />
      ))}
    </div>
  );
}
