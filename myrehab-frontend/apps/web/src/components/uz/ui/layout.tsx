"use client";

/**
 * Page-level layout parts every workspace screen is assembled from, so a
 * list page, a dashboard and a detail page share one rhythm (the spacing
 * tokens in uzcure-theme.css: gutter · section · panel · stack).
 *
 *   PageSection   a titled band of a page: heading row (title, description,
 *                 actions) over its content
 *   Toolbar       the row above a list: search, filters, then actions
 *   StatStrip     one card holding a row of figures divided by hairlines
 *   StatCard      one figure in it — icon, label, hint, value, link
 */
import type { ReactNode } from "react";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";
import { kitCopy } from "@/lib/kit-copy";
import { Absent } from "../primitives";

/* ------------------------------------------------------------ section -- */

export function PageSection({
  title,
  description,
  actions,
  titleId,
  className,
  children,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  titleId?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={title ? titleId : undefined} className={cn("grid min-w-0 gap-stack", className)}>
      {title || actions ? (
        <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
          <div className="min-w-0">
            {title ? (
              <h2 id={titleId} className="text-label-md text-foreground">
                {title}
              </h2>
            ) : null}
            {description ? <p className="mt-0.5 text-paragraph-sm text-muted-foreground">{description}</p> : null}
          </div>
          {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

/* ------------------------------------------------------------ toolbar -- */

/** Search grows; filters and actions keep their size and wrap as a group. */
export function Toolbar({ search, filters, actions, className }: { search?: ReactNode; filters?: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <div className={cn("flex flex-wrap items-center gap-3", className)} data-toolbar="">
      {search ? <div className="min-w-[min(100%,16rem)] flex-1 sm:max-w-md">{search}</div> : null}
      {filters ? <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">{filters}</div> : null}
      {actions ? <div className="ml-auto flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

/* --------------------------------------------------------------- stats -- */

export type StatTone = "brand" | "neutral" | "warning" | "danger" | "violet" | "success";

const toneChip: Record<StatTone, string> = {
  brand: "bg-primary-soft text-primary",
  neutral: "bg-surface-3 text-muted-foreground",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
  violet: "bg-caution-soft text-caution",
  success: "bg-success-soft text-success",
};

/**
 * One card, figures divided by hairlines (the grid's 1px gaps show the line
 * colour beneath). Pass the grid columns for the page — the strip does not
 * guess how many figures a screen holds.
 */
export function StatStrip({ className, children, ...props }: { className?: string; children: ReactNode; "data-testid"?: string; "aria-label"?: string }) {
  return (
    // data-stat-strip: the strip may carry a legacy hook class
    // (`dashboard-session-summary`) for a spec; this keeps that class's old
    // metric-strip rules off it.
    <div data-stat-strip="" className={cn("grid gap-px overflow-hidden rounded-xl bg-line shadow-regular-xs ring-1 ring-line", className)} {...props}>
      {children}
    </div>
  );
}

/**
 * One figure: the service's value or "—" (never a substituted 0). The label
 * and hint sit on top and wrap between words only; the value is pinned to the
 * cell's foot so every figure in a strip sits on one line.
 */
export function StatCard({
  label,
  value,
  loading = false,
  hint,
  tone = "brand",
  icon,
  href,
  viewLabel,
  source,
  className,
}: {
  label: string;
  value: ReactNode | number | null;
  loading?: boolean;
  hint?: ReactNode;
  tone?: StatTone;
  icon?: ReactNode;
  href?: string;
  viewLabel?: string;
  /** The response field the figure was read from (data-uz-source). */
  source?: string;
  className?: string;
}) {
  const { lang } = useLanguage();
  const copy = kitCopy[lang];
  const view = viewLabel ?? copy.view;
  return (
    <div className={cn("uz-kpi group/stat relative flex min-w-0 flex-col gap-4 bg-surface-1 p-panel transition-colors duration-200 hover:bg-surface-2", className)}>
      <div className="flex items-start gap-2.5">
        {icon ? (
          <span aria-hidden="true" className={cn("grid size-8 shrink-0 place-content-center rounded-sm [&_svg]:size-4.5", toneChip[tone])}>
            {icon}
          </span>
        ) : null}
        <div className="min-w-0 flex-1">
          <p data-uz-metric-label="" className="text-label-sm break-normal hyphens-none text-foreground">
            {label}
          </p>
          {hint ? <p className="mt-0.5 text-paragraph-xs text-soft-foreground">{hint}</p> : null}
        </div>
      </div>
      <div className="mt-auto flex items-end justify-between gap-2">
        {loading ? (
          <span aria-hidden="true" className="block h-8 w-14 animate-pulse rounded-md bg-surface-3" />
        ) : (
          <p className="uz-kpi-value tabular text-[1.75rem] leading-none font-medium tracking-tight text-foreground" data-uz-metric-value="" data-uz-source={source}>
            {value === null || value === undefined ? <Absent label={copy.noFigure} /> : value}
          </p>
        )}
        {href ? (
          <Link
            href={href}
            prefetch={false}
            aria-label={`${view}: ${label}`}
            title={view}
            className="-mr-1.5 -mb-1.5 grid size-10 shrink-0 place-content-center rounded-[10px] text-soft-foreground transition-colors duration-200 group-hover/stat:text-primary hover:bg-weak"
          >
            <ArrowUpRight aria-hidden="true" className="size-5" />
          </Link>
        ) : null}
      </div>
    </div>
  );
}
