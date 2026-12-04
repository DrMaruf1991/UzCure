"use client";

/**
 * The family-doctor workspace: every GP route renders this with its page id,
 * and each page is its own screen under ./gp (the served territorial read it
 * answers, and its layout on the workbench grammar):
 *
 *   gp-today            role home — the day's list, the queues, the territories
 *   gp-population       the queue hub — the caseload by queue, its distributions
 *   gp-patients         the caseload as one searchable table
 *   gp-alerts           open alerts, grouped by the service's severity
 *   gp-newly-enrolled   \
 *   gp-returning-home    > one persisted queue each (+ handover packets)
 *   gp-follow-ups       /
 *   gp-care-plans       approved continuity plans, one open in place
 *
 * Four routes (new assignments, returning home, follow-up, care plans) are not
 * in the sidebar. They are reached from Today and Territorial patients through
 * the queue navigation, and each leads back to Territorial patients.
 */
import { useLanguage } from "@/lib/i18n";
import { EmptyState } from "./states";
import { GpAlerts } from "./gp/alerts";
import { GpCarePlans } from "./gp/care-plans";
import { GpCaseload } from "./gp/caseload";
import { GpPopulation } from "./gp/population";
import { GpQueue } from "./gp/queue";
import { GpToday } from "./gp/today";

export function GpPanel({ page }: { page: string }) {
  const { t } = useLanguage();
  switch (page) {
    case "gp-today":
      return <GpToday />;
    case "gp-population":
      return <GpPopulation />;
    case "gp-patients":
      return <GpCaseload />;
    case "gp-alerts":
      return <GpAlerts />;
    case "gp-newly-enrolled":
      return <GpQueue queue="acknowledgement" />;
    case "gp-returning-home":
      return <GpQueue queue="handover" />;
    case "gp-follow-ups":
      return <GpQueue queue="follow_up" />;
    case "gp-care-plans":
      return <GpCarePlans />;
    default:
      return (
        <EmptyState
          variant="not-reported"
          title={t("gpUnavailableTitle", "No data is available yet")}
          description={t(
            "gpUnavailableDescription",
            "This workflow does not yet have a served query contract. Nothing is shown instead of a placeholder because invented clinical data would be indistinguishable from real data.",
          )}
        />
      );
  }
}
