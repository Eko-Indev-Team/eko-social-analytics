import { useT } from "@/i18n/I18nContext";
import { KpiCard } from "@/components/ui/KpiCard";
import { Notice } from "@/components/ui/Misc";
import { Skeleton } from "@/components/ui/States";
import type { AdsSummary } from "@/types/ads";
import { formatCount, formatInr, formatInrPrecise } from "./adsFormat";
import { SpentSplitLine } from "./PlatformCostComparison";

/** Ads dashboard number tiles. */
export function AdsKpis({ summary }: { summary: AdsSummary }) {
  const t = useT();
  const strong =
    summary.qualificationCounts.sbi_strong +
    summary.qualificationCounts.esaf_strong;
  const missing = summary.insightsMissing ?? [];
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
      <div className="grid gap-4 grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Total spent"
          icon="payments"
          tone="gold"
          value={formatInr(summary.spend)}
          footnote={
            <span className="flex flex-col gap-0.5">
              {summary.byPlatform && (
                <SpentSplitLine
                  facebook={summary.byPlatform.facebook.spend}
                  instagram={summary.byPlatform.instagram.spend}
                />
              )}
              <span>
                {t("{active} of {total} ads running", {
                  active: summary.activeAdCount,
                  total: summary.adCount,
                })}
              </span>
            </span>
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
          label="Strongly qualified"
          icon="verified"
          tone="success"
          value={formatCount(strong)}
          hint="Strongly qualified for SBI or ESAF."
          footnote={t("SBI {sbi} · ESAF {esaf}", {
            sbi: summary.qualificationCounts.sbi_strong,
            esaf: summary.qualificationCounts.esaf_strong,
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
      </div>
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
