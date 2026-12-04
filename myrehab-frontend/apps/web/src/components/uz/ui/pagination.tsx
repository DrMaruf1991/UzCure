"use client";

/**
 * Align UI Pagination (alignui pagination.tsx, "basic" group): 32px square
 * page buttons with an 8px radius — white with a hairline ring at rest, the
 * current page on bg-weak-50 in text-strong — flanked by previous/next, and
 * a "Page x of y" caption. Buttons are 40px targets for the workspace floor.
 */
import { ChevronLeft, ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";

/** Pages to show: first, last, current ±1, with gaps as null. */
function pageWindow(page: number, total: number): Array<number | null> {
  const pages = new Set<number>([1, total, page - 1, page, page + 1].filter((p) => p >= 1 && p <= total));
  const sorted = [...pages].sort((a, b) => a - b);
  const out: Array<number | null> = [];
  sorted.forEach((p, i) => {
    if (i > 0 && p - sorted[i - 1] > 1) out.push(null);
    out.push(p);
  });
  return out;
}

const cell =
  "grid size-10 place-content-center rounded-[10px] text-sm font-medium tabular text-muted-foreground ring-1 ring-inset ring-line bg-surface-1 transition-colors duration-200 hover:bg-weak hover:text-foreground hover:ring-transparent disabled:pointer-events-none disabled:text-disabled";

export function Pagination({
  page,
  totalPages,
  onPageChange,
  label,
  alwaysShow = false,
  disabled = false,
  className,
}: {
  page: number;
  totalPages: number;
  onPageChange: (page: number) => void;
  /** Accessible name of the pager ("User list pages"); defaults to "Pagination". */
  label?: string;
  /** Keep the pager (and its "Page 1 of 1") on a single page. */
  alwaysShow?: boolean;
  /** Disable every page button, e.g. while a page is loading. */
  disabled?: boolean;
  className?: string;
}) {
  const { t } = useLanguage();
  if (totalPages <= 1 && !alwaysShow) return null;
  return (
    <nav aria-label={label ?? t("paginationLabel", "Pagination")} aria-busy={disabled || undefined} className={cn("flex flex-wrap items-center justify-between gap-3", className)}>
      <p className="text-sm text-muted-foreground">
        {t("paginationPageOf", "Page {page} of {total}").replace("{page}", String(page)).replace("{total}", String(totalPages))}
      </p>
      <div className="flex items-center gap-2">
        <button type="button" className={cell} onClick={() => onPageChange(page - 1)} disabled={disabled || page <= 1} aria-label={t("paginationPrevious", "Previous page")}>
          <ChevronLeft aria-hidden="true" className="size-5" />
        </button>
        {pageWindow(page, totalPages).map((p, i) =>
          p === null ? (
            <span key={`gap-${i}`} aria-hidden="true" className="grid size-10 place-content-center text-sm text-soft-foreground">
              {"…"}
            </span>
          ) : (
            <button
              key={p}
              type="button"
              aria-current={p === page ? "page" : undefined}
              disabled={disabled}
              onClick={() => onPageChange(p)}
              className={cn(cell, p === page && "bg-weak text-foreground ring-transparent")}
            >
              {p}
            </button>
          ),
        )}
        <button type="button" className={cell} onClick={() => onPageChange(page + 1)} disabled={disabled || page >= totalPages} aria-label={t("paginationNext", "Next page")}>
          <ChevronRight aria-hidden="true" className="size-5" />
        </button>
      </div>
    </nav>
  );
}
