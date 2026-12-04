/**
 * The Align Table System for tables that are not a sortable DataTable
 * (uz/table/data-table.tsx): the same look, as plain semantic parts.
 *
 *   TableFrame  the rounded, hairline-bounded scroll region (keyboard
 *               reachable, named by its caption)
 *   Table       <table>; header cells sit on bg-weak-50 in sub-600 label
 *               type, rows are divided by stroke-soft-200 and tint on hover
 *   Th / Td     cells; `align="end"` for figures (tabular, right-aligned).
 *               The first and last column are inset by the panel padding, so
 *               a table set flush inside a Panel lines up with its header.
 *
 * Use DataTable when the reader needs to sort or choose columns; use these
 * for fixed clinical tables (a medication list, an audit ledger, a report).
 * Both render identically, so a screen never mixes two table styles.
 *
 * TEST CONTRACT (both systems): the table carries data-table, a header cell
 * data-col-head, a body row data-row and a body cell data-cell. Specs reach
 * tables by these hooks, never by tag or class (scripts/check-e2e-selectors.mjs).
 */
import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from "react";

import { cn } from "@/lib/utils";

export function TableFrame({ label, labelledBy, className, children }: { label?: string; /** id of a visible title naming the table (preferred over label). */ labelledBy?: string; className?: string; children: ReactNode }) {
  return (
    <div
      role="region"
      aria-label={labelledBy ? undefined : label}
      aria-labelledby={labelledBy}
      tabIndex={0}
      // relative: an absolutely positioned descendant (an sr-only label on a
      // cell control) must take this scroll frame as its containing block, or
      // it escapes the clip and widens the whole page on a phone.
      className={cn("relative max-w-full overflow-x-auto rounded-2xl border border-line bg-surface-1 shadow-regular-xs", className)}
    >
      {children}
    </div>
  );
}

/**
 * `stack`: under 768px every row becomes a card and each `<Td data-label>`
 * prints its column name beside its value (uzcure-theme.css ".uz-table");
 * `data-lead` marks the identity cell that heads the card without a label.
 * Use it for any table a phone user must read; give every Td a data-label.
 */
export function Table({ caption, stack = false, className, children, ...props }: HTMLAttributes<HTMLTableElement> & { caption?: string; stack?: boolean }) {
  // The table always sits in its own horizontal scroll box: a wide table set
  // flush in a Panel scrolls inside the panel instead of widening the page.
  return (
    <div className="relative max-w-full overflow-x-auto">
      <table className={cn("uz-align-table w-full border-collapse text-left text-sm", stack && "uz-table", className)} data-table="" {...props}>
        {caption ? <caption className="sr-only">{caption}</caption> : null}
        {children}
      </table>
    </div>
  );
}

export function Th({ align = "start", className, ...props }: Omit<ThHTMLAttributes<HTMLTableCellElement>, "align"> & { align?: "start" | "end" }) {
  return (
    <th
      data-col-head=""
      scope="col"
      className={cn(
        "border-b border-line bg-weak px-3 py-2.5 text-[0.8125rem] font-medium whitespace-nowrap text-muted-foreground first:pl-panel last:pr-panel",
        align === "end" ? "text-right" : "text-left",
        className,
      )}
      {...props}
    />
  );
}

export function Td({ align = "start", className, ...props }: Omit<TdHTMLAttributes<HTMLTableCellElement>, "align"> & { align?: "start" | "end" }) {
  return <td data-cell="" className={cn("px-3 py-3 align-middle text-foreground first:pl-panel last:pr-panel", align === "end" ? "tabular text-right" : "text-left", className)} {...props} />;
}

export function Tr({ className, ...props }: HTMLAttributes<HTMLTableRowElement>) {
  /* data-row on every row; a body row is `[data-row]:has([data-cell])`. */
  return <tr data-row="" className={cn("border-b border-line transition-colors duration-200 last:border-b-0 hover:bg-weak", className)} {...props} />;
}

/**
 * Align UI key/value list for detail pages: label in sub-600, value in
 * strong, rows divided by hairlines; two columns from `sm` up.
 */
export function DescriptionList({
  items,
  columns = 2,
  className,
}: {
  items: ReadonlyArray<{ label: ReactNode; value: ReactNode; key?: string }>;
  columns?: 1 | 2 | 3;
  className?: string;
}) {
  return (
    <dl
      className={cn(
        "grid gap-x-6",
        columns === 2 && "sm:grid-cols-2",
        columns === 3 && "sm:grid-cols-2 lg:grid-cols-3",
        className,
      )}
    >
      {items.map((item, index) => (
        <div key={item.key ?? index} className="grid gap-1 border-b border-line py-3" data-term={item.key}>
          <dt className="text-xs font-medium text-muted-foreground">{item.label}</dt>
          <dd className="min-w-0 break-normal hyphens-none text-sm text-foreground" data-term-value="">{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}
