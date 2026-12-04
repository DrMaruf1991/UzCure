import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { useId } from "react";

import type { LanguageCode } from "@/lib/i18n";
import { Absent, Avatar, Badge } from "@/components/uz/primitives";
import { EmptyState } from "@/components/uz/states";
import { WbBody, WbCard, WbHeader, WbList, WbListRow } from "@/components/uz/workbench";
import type { TodayItem } from "./contract";
import type { TodayCopy } from "./copy";
import { resolveTodayLink } from "./links";
import { relativeTime } from "./time";

/** Row geometry shared with QueueRowsSkeleton (skeleton.tsx), so the
 *  loading -> ready swap changes a row's content, never its box. */
export const QUEUE_ROW = "flex-wrap items-start";
export const QUEUE_NAME_LINE = "flex min-w-0 flex-wrap items-center gap-2 text-label-sm";
export const QUEUE_REASON_LINE = "mt-0.5 truncate text-paragraph-xs text-muted-foreground";
export const QUEUE_TIME_LINE = "text-paragraph-xs whitespace-nowrap text-muted-foreground";
export const QUEUE_ACTION_LINE = "text-label-sm";
/** One fixed row height from md up (below it the table stacks into cards), tall
 *  enough for a two-line cell, so a ready row and its skeleton row match. */
export const TODAY_TABLE_ROW = "uz-row md:h-16";

const SEVERITY_TONE: Record<string, "danger" | "warning" | "brand" | "neutral"> = {
  critical: "danger",
  high: "warning",
  high_risk: "warning",
  moderate_risk: "warning",
  normal: "neutral",
  low: "neutral",
  no_risk: "neutral",
  low_risk: "neutral",
};

function patientLabel(copy: TodayCopy, item: TodayItem): string {
  if (item.patient_name) return item.patient_name;
  if (typeof item.patient_id === "number") return copy.unknownPatient(item.patient_id);
  return copy.patient;
}

/**
 * One §2 action-queue block: Needs Attention Now, Review Today, Priority
 * Messages and Today's Schedule all share the row contract "patient -> why
 * this matters -> time -> required action -> deep link", so they share this
 * renderer rather than four near-identical tables that could quietly drift.
 * Plan Reviews and the MyHub brief have their own shape and their own
 * component — see plan-reviews.tsx and myhub-brief.tsx.
 */
export function QueueSection({
  lang,
  copy,
  title,
  description,
  items,
  emptyTitle,
  emptyHint,
  showSeverity = false,
  linkFallbackLabel,
  nowMs,
}: {
  lang: LanguageCode;
  copy: TodayCopy;
  title: string;
  description: string;
  items: TodayItem[];
  emptyTitle: string;
  emptyHint: string;
  showSeverity?: boolean;
  linkFallbackLabel: string;
  /** The server's own clock (`today.generated_at`), so a doctor's machine
   *  running fast/slow can never render a past event as future. */
  nowMs?: number;
}) {
  const titleId = useId();
  return (
    <WbCard aria-labelledby={titleId}>
      <WbHeader title={title} titleId={titleId} description={description} />
      {items.length === 0 ? (
        <WbBody flush>
          <EmptyState size="inline" title={emptyTitle} description={emptyHint} />
        </WbBody>
      ) : (
        <WbBody flush>
          <WbList>
            {items.map((item) => {
              const href = resolveTodayLink(item);
              const actionLabel = (item.required_action && copy.requiredAction[item.required_action]) || linkFallbackLabel;
              const time = relativeTime(lang, copy, item.occurred_at, nowMs);
              return (
                <WbListRow key={`${item.source ?? "n"}-${item.id}`} className={QUEUE_ROW}>
                  <Avatar name={patientLabel(copy, item)} className="size-8" />
                  <div className="min-w-0 flex-1">
                    <div className={QUEUE_NAME_LINE}>
                      <span className="truncate text-foreground">{patientLabel(copy, item)}</span>
                      {showSeverity && item.severity ? (
                        <Badge tone={SEVERITY_TONE[item.severity] ?? "neutral"}>{copy.severity[item.severity] ?? item.severity}</Badge>
                      ) : null}
                      {item.escalated ? (
                        <Badge tone="warning">
                          <span aria-hidden="true">↗</span>
                          <span className="sr-only">{copy.escalated}</span>
                        </Badge>
                      ) : null}
                    </div>
                    <p className={QUEUE_REASON_LINE}>
                      {item.reason || item.title || <Absent label={copy.notRecorded} />}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    {time ? <span className={QUEUE_TIME_LINE}>{time}</span> : null}
                    {href ? (
                      <Link data-row-action="" href={href} prefetch={false} className={`${QUEUE_ACTION_LINE} inline-flex items-center gap-1 text-primary no-underline hover:underline`}>
                        {actionLabel}
                        <ArrowRight aria-hidden="true" className="size-4" />
                      </Link>
                    ) : (
                      <span className={`${QUEUE_ACTION_LINE} text-muted-foreground`}>{actionLabel}</span>
                    )}
                  </div>
                </WbListRow>
              );
            })}
          </WbList>
        </WbBody>
      )}
    </WbCard>
  );
}
