import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";
import type { MyHubBrief } from "./contract";
import type { TodayCopy } from "./copy";

export const MYHUB_SUMMARY_LINE = "m-0 truncate text-paragraph-sm text-muted-foreground";

/** "Open MyHub". The skeleton keeps it `invisible`, not absent, so it still
 *  holds the width and height the real link will. */
export function MyHubLink({ label, reserveOnly = false }: { label: string; reserveOnly?: boolean }) {
  if (reserveOnly) {
    return (
      <span aria-hidden="true" className="invisible inline-flex min-h-10 items-center gap-1 text-label-sm">
        {label}
        <ArrowRight className="size-4" />
      </span>
    );
  }
  return (
    <Link href="/dashboard/news" prefetch={false} className="inline-flex min-h-10 items-center gap-1 text-label-sm text-primary no-underline hover:underline">
      {label}
      <ArrowRight aria-hidden="true" className="size-4" />
    </Link>
  );
}

/**
 * §5.3 MyHub Brief — "compact, never competing with patient-care tasks".
 * Deliberately the smallest, plainest panel on the page: one line of count +
 * latest headline, no table, no severity colour. `build_doctor_today`
 * collapses the block to a count for exactly this reason (see its module
 * docstring); the page must not re-expand it into something visually loud.
 */
export function MyHubBriefSection({ copy, brief }: { copy: TodayCopy; brief: MyHubBrief | null | undefined }) {
  const count = typeof brief?.count === "number" ? brief.count : 0;
  return (
    <WbCard>
      <WbHeader title={copy.myHub.title} actions={<MyHubLink label={copy.myHub.viewAll} />} />
      <WbBody>
        <p className={MYHUB_SUMMARY_LINE}>
          {count > 0 ? (brief?.latest_title ? `${copy.myHub.itemsCount(count)} — ${brief.latest_title}` : copy.myHub.itemsCount(count)) : copy.myHub.empty}
        </p>
      </WbBody>
    </WbCard>
  );
}
