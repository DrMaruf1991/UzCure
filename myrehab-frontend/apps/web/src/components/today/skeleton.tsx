import type { ReactNode } from "react";

import { cn } from "@/lib/utils";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbHeader, WbList, WbListRow } from "@/components/uz/workbench";
import { WB_TH } from "@/components/uz/doctor-wb";
import { AssignedFooter } from "./assigned-patients";
import { MYHUB_SUMMARY_LINE, MyHubLink } from "./myhub-brief";
import { QUEUE_ACTION_LINE, QUEUE_NAME_LINE, QUEUE_REASON_LINE, QUEUE_ROW, QUEUE_TIME_LINE, TODAY_TABLE_ROW } from "./queue-section";

/**
 * Loading placeholders sized to match each section's SETTLED geometry, so the
 * skeleton -> data swap changes content inside a card rather than the card's
 * own box.
 *
 * THE DEFECT THIS CLOSES (ROOT-TRUTH review, blocking #1). One generic row
 * shape for every section moved Assigned Patients by 122px and MyHub Brief by
 * 255px even with the row COUNT right, because a list row, a table row and the
 * MyHub card are different shapes. So there is one skeleton per row SHAPE, and
 * each one is built from the ready component's own boxes: the same WbCard and
 * WbHeader, the same row classes (exported by queue-section.tsx), the same
 * Table with its real translated header, the same footer notes and the same
 * (invisible) MyHub link. A bar sits inside a line box of the real text class,
 * so a skeleton line is exactly as tall as the text that replaces it.
 */
function Bar({ className }: { className?: string }) {
  return <span aria-hidden="true" className={cn("inline-block animate-pulse rounded bg-surface-3 align-middle", className)} />;
}

/** A line box of `lineClass` holding a bar: the height comes from the text
 *  class's own line-height, never from the bar. */
function Line({ lineClass, barClass }: { lineClass: string; barClass: string }) {
  return (
    <span className={cn("block", lineClass)}>
      <Bar className={barClass} />
      <span aria-hidden="true">{"​"}</span>
    </span>
  );
}

function QueueRowsSkeleton({ n }: { n: number }) {
  return (
    <WbList aria-hidden="true">
      {Array.from({ length: n }).map((_, i) => (
        <WbListRow key={i} className={QUEUE_ROW}>
          <span className="size-8 shrink-0 animate-pulse rounded-full bg-surface-3" />
          <div className="min-w-0 flex-1">
            <Line lineClass={QUEUE_NAME_LINE} barClass="h-3.5 w-36 max-w-full" />
            <Line lineClass={QUEUE_REASON_LINE} barClass="h-3 w-56 max-w-full" />
          </div>
          <div className="flex shrink-0 flex-col items-end gap-1">
            <Line lineClass={QUEUE_TIME_LINE} barClass="h-3 w-16" />
            <Line lineClass={QUEUE_ACTION_LINE} barClass="h-3.5 w-20" />
          </div>
        </WbListRow>
      ))}
    </WbList>
  );
}

export function QueueSectionSkeleton({ title, description, rows }: { title: string; description?: string; rows: number }) {
  return (
    <WbCard>
      <WbHeader title={title} description={description} />
      <WbBody flush>
        <QueueRowsSkeleton n={rows} />
      </WbBody>
    </WbCard>
  );
}

/**
 * Table-shaped skeleton for §4.3 Plans Awaiting Approval and §5.2 Assigned
 * Patients — the same Table the real sections render. The header is the real,
 * translated column labels rather than bars: those strings are static copy
 * that does not depend on the network response.
 */
export function TableSectionSkeleton({
  title,
  description,
  action,
  columns,
  rows,
  leadSubline = false,
  footerNotes,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  /** Real, translated header labels, first-to-last exactly as the ready
   *  table renders them (the last one may be a screen-reader-only action
   *  header). */
  columns: ReactNode[];
  rows: number;
  /** Assigned Patients' lead cell carries a second "ID n" line under the
   *  name; Plans Awaiting Approval's does not. */
  leadSubline?: boolean;
  /** Static footer copy rendered below the table (Assigned Patients'
   *  sortNote/columnsNote). Omitting it left the ready card ~80px taller than
   *  its skeleton (ROOT-TRUTH review round 4, blocking #1). */
  footerNotes?: string[];
}) {
  return (
    <WbCard>
      <WbHeader title={title} description={description} actions={action} />
      <WbBody flush aria-hidden="true">
        <Table stack>
          <thead>
            <tr>
              {columns.map((label, i) => (
                <Th key={i} className={WB_TH}>
                  {label}
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: rows }).map((_, i) => (
              <Tr key={i} className={TODAY_TABLE_ROW}>
                <Td data-lead="">
                  <span className="flex min-w-0 items-center gap-3">
                    <span className="size-8 shrink-0 animate-pulse rounded-full bg-surface-3" />
                    <span className="grid min-w-0 gap-0.5">
                      <Line lineClass="text-label-sm" barClass="h-3.5 w-28 max-w-full" />
                      {leadSubline ? <Line lineClass="text-paragraph-xs" barClass="h-3 w-14" /> : null}
                    </span>
                  </span>
                </Td>
                {columns.slice(1, -1).map((_, ci) => (
                  <Td key={ci}>
                    <Line lineClass="text-paragraph-sm" barClass="h-3.5 w-20 max-w-full" />
                  </Td>
                ))}
                <Td align="end">
                  <Line lineClass="text-label-sm" barClass="h-3.5 w-16" />
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      </WbBody>
      {footerNotes?.length ? <AssignedFooter notes={footerNotes} /> : null}
    </WbCard>
  );
}

/**
 * §5.3 MyHub Brief's own shape. The heading is real, visible copy — it must
 * NOT be aria-hidden (ROOT-TRUTH review round 4, blocking #1: a heading inside
 * an aria-hidden wrapper made the no-jump barrier compare ready-vs-ready).
 * Only the summary bar and the invisible link are decorative.
 */
export function MyHubBriefSkeleton({ title, viewAllLabel }: { title: string; viewAllLabel: string }) {
  return (
    <WbCard>
      <WbHeader title={title} actions={<MyHubLink label={viewAllLabel} reserveOnly />} />
      <WbBody>
        <Line lineClass={MYHUB_SUMMARY_LINE} barClass="h-3.5 w-48 max-w-full" />
      </WbBody>
    </WbCard>
  );
}

/** The one `role="status"` region wrapping every loading placeholder above,
 *  so assistive tech announces "loading" once for the whole composition
 *  rather than once per card. */
export function TodayLoadingStatus({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-section" role="status" aria-label={label}>
      {children}
    </div>
  );
}
