import Link from "next/link";
import { ArrowRight } from "lucide-react";

import type { LanguageCode } from "@/lib/i18n";
import { Absent, Avatar, Badge } from "@/components/uz/primitives";
import { EmptyState } from "@/components/uz/states";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";
import { WB_TH } from "@/components/uz/doctor-wb";
import type { TodayItem } from "./contract";
import type { TodayCopy } from "./copy";
import { resolveTodayLink } from "./links";
import { TODAY_TABLE_ROW } from "./queue-section";
import { relativeTime, waitingHoursLabel } from "./time";

// `severity` on a plan-review row is `plan.risk_level` (canonical taxonomy:
// no_risk/low_risk/moderate_risk/high_risk — app/domain/plan/lifecycle.py
// RiskLevel) or the fallback literal "normal". "low"/"critical"/"high" are
// kept for forward/legacy compatibility with the notification-priority
// vocabulary other Today blocks use, but plan rows never emit them today.
const RISK_TONE: Record<string, "danger" | "warning" | "brand" | "neutral"> = {
  critical: "danger",
  high: "warning",
  high_risk: "warning",
  moderate_risk: "warning",
  normal: "neutral",
  low: "neutral",
  no_risk: "neutral",
  low_risk: "neutral",
};
const NON_FLAGGED_SEVERITIES = new Set(["normal", "low", "no_risk", "low_risk"]);

// `reason` on a plan-review row is `plan.safety_verdict or plan.status or
// "pending approval"` (be doctor_today.py:_plan_review_items). RESTRICT and
// HARD_RESTRICT are the fortress's own safety verdict (app/domain/plan/
// lifecycle.py SafetyVerdict) — a plan carrying either MUST read as flagged
// in the Issues column even when `severity` (a *different* backend field,
// plan.risk_level) is null or "normal". Treating "no severity" as "no issues"
// was the false-negative the ROOT-TRUTH review reproduced: a HARD_RESTRICT
// plan with risk_level=null rendered "No safety flags raised".
const SAFETY_VERDICT_FLAGS = new Set(["RESTRICT", "HARD_RESTRICT"]);

// The ROOT-TRUTH review's second-round finding: "no issues" was reachable
// whenever `reason` was anything OTHER than RESTRICT/HARD_RESTRICT — which
// includes every value the fortress never actually confirmed as safe
// (draft, validated, "pending approval", and the production reality that
// safety_verdict is NULL on every live plan today per the review's own
// query). A safety check that was never recorded is not evidence of safety;
// PROCESS.md forbids labelling missing data as benign. Only the fortress's
// own explicit "OK" verdict may read as "no safety flags raised" — every
// other non-flagged reason reads as an honest "not recorded" instead.
const CONFIRMED_SAFE_REASON = "OK";

const PLAN_REVIEWS_TITLE_ID = "doctor-today-plan-reviews-title";

function patientLabel(copy: TodayCopy, item: TodayItem): string {
  if (item.patient_name) return item.patient_name;
  if (typeof item.patient_id === "number") return copy.unknownPatient(item.patient_id);
  return copy.patient;
}

/**
 * §4.3 "Plans Awaiting Approval" — the row §4.3 specifies verbatim:
 * Patient | reason | generated/updated time | issues requiring attention |
 * Review Plan. Sourced from `blocks.plan_reviews`
 * (doctor_today._plan_review_items), which reads canonical generation drafts
 * and legacy pending plans independently of notification delivery.
 */
export function PlanReviewsSection({
  lang,
  copy,
  items,
  nowMs,
}: {
  lang: LanguageCode;
  copy: TodayCopy;
  items: TodayItem[];
  /** The server's own clock (`today.generated_at`) — see queue-section.tsx. */
  nowMs?: number;
}) {
  return (
    <WbCard aria-labelledby={PLAN_REVIEWS_TITLE_ID}>
      <WbHeader title={copy.planReviews.title} titleId={PLAN_REVIEWS_TITLE_ID} description={copy.planReviews.description} />
      {items.length === 0 ? (
        <WbBody flush>
          <EmptyState size="inline" title={copy.planReviews.empty} description={copy.planReviews.emptyHint} />
        </WbBody>
      ) : (
        <WbBody flush>
          <Table aria-labelledby={PLAN_REVIEWS_TITLE_ID} caption={copy.planReviews.title} stack>
            <thead>
              <tr>
                <Th className={WB_TH}>{copy.patient}</Th>
                <Th className={WB_TH}>{copy.planReviews.reason}</Th>
                <Th className={WB_TH}>{copy.planReviews.generated}</Th>
                <Th className={WB_TH}>{copy.planReviews.issues}</Th>
                <Th className={WB_TH}><span className="sr-only">{copy.planReviews.action}</span></Th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const href = resolveTodayLink(item);
                const waiting = waitingHoursLabel(item.context?.waiting_hours as number | null | undefined, copy.waiting, copy.waitingUnits);
                const severityKey = item.severity ? String(item.severity) : null;
                const severityFlagged = severityKey !== null && !NON_FLAGGED_SEVERITIES.has(severityKey);
                const reasonKey = typeof item.reason === "string" ? item.reason : null;
                const safetyFlagged = reasonKey !== null && SAFETY_VERDICT_FLAGS.has(reasonKey);
                const flagged = severityFlagged || safetyFlagged;
                const confirmedSafe = reasonKey === CONFIRMED_SAFE_REASON;
                const reasonText = reasonKey ? (copy.planReviews.reasonLabels[reasonKey] ?? null) : null;
                return (
                  <Tr key={`${item.source}:${item.id}`} className={TODAY_TABLE_ROW}>
                    <Td data-lead="">
                      <span className="flex min-w-0 items-center gap-3">
                        <Avatar name={patientLabel(copy, item)} className="size-8" />
                        <span className="min-w-0 truncate text-label-sm text-foreground">{patientLabel(copy, item)}</span>
                      </span>
                    </Td>
                    <Td data-label={copy.planReviews.reason} className="text-paragraph-sm text-muted-foreground">
                      {reasonText || <Absent label={copy.notRecorded} />}
                    </Td>
                    <Td data-label={copy.planReviews.generated} className="text-paragraph-sm whitespace-nowrap text-muted-foreground">
                      <span className="tabular">{relativeTime(lang, copy, item.occurred_at, nowMs)}</span>
                      {waiting ? <span className="block text-paragraph-xs">{waiting}</span> : null}
                    </Td>
                    <Td data-label={copy.planReviews.issues}>
                      {flagged ? (
                        <span className="flex flex-wrap gap-1">
                          {safetyFlagged ? (
                            <Badge tone="danger">{copy.planReviews.safetyFlag[reasonKey as string] ?? copy.notRecorded}</Badge>
                          ) : null}
                          {severityFlagged ? (
                            <Badge tone={RISK_TONE[severityKey as string] ?? "warning"}>{copy.severity[severityKey as string] ?? severityKey}</Badge>
                          ) : null}
                        </span>
                      ) : confirmedSafe ? (
                        <span className="text-paragraph-sm text-muted-foreground">{copy.planReviews.noIssues}</span>
                      ) : (
                        // No RESTRICT/HARD_RESTRICT verdict and no flagged
                        // severity is NOT the same fact as "the fortress
                        // checked this plan and found it safe" — every
                        // production plan today has a NULL safety_verdict.
                        // Reads as an honest gap, in warning tone, never as
                        // reassurance.
                        <Badge tone="warning">{copy.planReviews.notRecordedIssue}</Badge>
                      )}
                    </Td>
                    <Td align="end" data-label={copy.planReviews.action}>
                      {href ? (
                        <Link data-row-action="" href={href} prefetch={false} className="inline-flex items-center gap-1 text-label-sm whitespace-nowrap text-primary no-underline hover:underline">
                          {copy.planReviews.action}
                          <ArrowRight aria-hidden="true" className="size-4" />
                        </Link>
                      ) : null}
                    </Td>
                  </Tr>
                );
              })}
            </tbody>
          </Table>
        </WbBody>
      )}
    </WbCard>
  );
}
