"use client";

/**
 * The clinic administrator's pages share one list grammar on top of the
 * workbench cards (@/components/uz/workbench):
 *
 *   CTBL          the table geometry: a real <table> once the card body is
 *                 56rem wide, stacked rows below it (each cell prints its
 *                 column name above its value). Native table elements keep
 *                 their roles explicitly, so a stacked row is still a row.
 *   ListToolbar   the strip under a card header: search grows, then filters,
 *                 one 40px height
 *   NoticeRegion  the `.admin-user-notice` live region the clinic e2e flows
 *                 read the outcome of an action from; empty, it takes no room
 *   ListFooter    the range text on the left, the pager on the right
 *   usePaged      client-side paging over the rows a page already read
 *   ClinicListSkeleton  loading, in the geometry of a figures strip and a
 *                 list card
 */
import { useState, type ReactNode } from "react";

import { fill, useLanguage } from "@/lib/i18n";
import { clinicUiCopy } from "@/lib/clinic-ui-copy";
import { cn } from "@/lib/utils";
import { Alert, type AlertStatus } from "@/components/uz/ui/alert";
import { Pagination } from "@/components/uz/ui/pagination";
import { WbCard, WbFooter } from "@/components/uz/workbench";

export const CTBL = {
  wrap: "@container/tbl min-w-0",
  table: "block w-full border-collapse text-left @4xl/tbl:table",
  head: "sr-only @4xl/tbl:not-sr-only @4xl/tbl:table-header-group",
  th: "h-10 border-b border-line bg-surface-2 px-3 text-left align-middle text-label-xs whitespace-nowrap text-muted-foreground first:pl-panel last:pr-panel",
  body: "block @4xl/tbl:table-row-group",
  /** A row's cells as a 2- (then 4-) column grid while stacked. */
  row: "grid grid-cols-2 gap-x-4 gap-y-3 border-b border-line px-panel py-3 last:border-b-0 @lg/tbl:grid-cols-4 @4xl/tbl:table-row @4xl/tbl:p-0 @4xl/tbl:transition-colors @4xl/tbl:duration-200 @4xl/tbl:hover:bg-surface-2",
  td: "block min-w-0 align-middle text-paragraph-sm text-foreground before:mb-1 before:block before:text-paragraph-xs before:text-muted-foreground before:content-[attr(data-label)] @4xl/tbl:table-cell @4xl/tbl:h-14 @4xl/tbl:px-3 @4xl/tbl:py-2 @4xl/tbl:before:hidden @4xl/tbl:first:pl-panel @4xl/tbl:last:pr-panel",
  /** The identity cell: the whole width while stacked, no label. */
  lead: "col-span-full before:hidden @4xl/tbl:col-auto",
  /** The actions cell: the whole width while stacked, no label, right-aligned in the table. */
  actions: "col-span-full before:hidden @4xl/tbl:col-auto",
  /** An actions cell shown only as a table column; while stacked the row
      draws the same actions at the end of its lead line instead. */
  actionsTable: "hidden before:hidden @4xl/tbl:table-cell",
  /** Those actions inside the lead cell, while stacked only. */
  actionsStacked: "shrink-0 @4xl/tbl:hidden",
  /** A figure: right-aligned in the table. */
  end: "tabular-nums @4xl/tbl:text-right",
} as const;

/** The strip under a card header: search grows, then the filters. */
export function ListToolbar({ search, filters }: { search: ReactNode; filters?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3" data-toolbar="">
      <div className="min-w-[min(100%,16rem)] flex-1">{search}</div>
      {filters ? <div className="flex max-w-full min-w-0 flex-wrap items-center gap-2">{filters}</div> : null}
    </div>
  );
}

/**
 * The live region the clinic flows read (`.admin-user-notice`, asserted by
 * admin-operations-truth and clinic-membership-lifecycle). It stays mounted
 * so a new message is announced; empty, it has no height.
 */
export function NoticeRegion({ notice, status = "information", className }: { notice: string; status?: AlertStatus; className?: string }) {
  return (
    <div aria-live="polite" data-admin-notice="" className={cn("admin-user-notice min-h-0", notice && className)}>
      {notice ? <Alert status={status}>{notice}</Alert> : null}
    </div>
  );
}

/** Client-side paging over rows already read; the page is clamped when a filter shrinks the list. */
export function usePaged<T>(rows: readonly T[], pageSize: number) {
  const [requested, setPage] = useState(1);
  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
  const page = Math.min(requested, totalPages);
  const start = (page - 1) * pageSize;
  return {
    page,
    setPage,
    totalPages,
    pageRows: rows.slice(start, start + pageSize),
    from: rows.length ? start + 1 : 0,
    to: Math.min(start + pageSize, rows.length),
    total: rows.length,
  };
}

/** Range text on the left, the pager on the right (its own "Page x of y" stays for screen readers). */
export function ListFooter({ from, to, total, page, totalPages, onPageChange, label }: { from: number; to: number; total: number; page: number; totalPages: number; onPageChange: (page: number) => void; label: string }) {
  const { lang } = useLanguage();
  const copy = clinicUiCopy[lang];
  return (
    <WbFooter className="justify-between">
      <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.range, { from, to, total })}</p>
      <Pagination className="[&>p]:sr-only" label={label} onPageChange={onPageChange} page={page} totalPages={totalPages} />
    </WbFooter>
  );
}

/** Loading, in the geometry of what it waits for: a figures strip, then a list card. */
export function ClinicListSkeleton({ label, figures = 3, rows = 6 }: { label: string; figures?: number; rows?: number }) {
  const bone = "uz-shimmer rounded-sm bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div className={cn("grid gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line", figures === 3 ? "sm:grid-cols-3" : "sm:grid-cols-2 xl:grid-cols-4")}>
        {Array.from({ length: figures }, (_, cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, "h-4 w-28")} />
            <span className={cn(bone, "h-7 w-12")} />
          </div>
        ))}
      </div>
      <WbCard as="div">
        <div className="flex min-h-14 items-center gap-3 border-b border-line px-panel py-3">
          <span className={cn(bone, "h-4 w-32")} />
          <span className={cn(bone, "h-3 w-8")} />
          <span className={cn(bone, "ml-auto hidden h-10 w-36 rounded-[10px] sm:block")} />
        </div>
        <div className="flex items-center gap-3 border-b border-line px-panel py-3">
          <span className={cn(bone, "h-10 flex-1 rounded-[10px]")} />
          <span className={cn(bone, "hidden h-10 w-64 rounded-[10px] sm:block")} />
        </div>
        <div className="h-10 border-b border-line bg-surface-2" />
        {Array.from({ length: rows }, (_, row) => (
          <div className="flex min-h-14 items-center gap-4 border-b border-line px-panel py-3 last:border-b-0" key={row}>
            <span className={cn(bone, "size-8 shrink-0 rounded-full")} />
            <span className="grid flex-1 gap-2">
              <span className={cn(bone, "h-3 w-40 max-w-full")} />
              <span className={cn(bone, "h-3 w-24 max-w-full")} />
            </span>
            <span className={cn(bone, "hidden h-3 w-24 md:block")} />
            <span className={cn(bone, "hidden h-6 w-20 md:block")} />
          </div>
        ))}
      </WbCard>
    </div>
  );
}
