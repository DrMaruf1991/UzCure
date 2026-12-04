"use client";

/**
 * The pieces every administrator screen shares (users, doctors, clinic
 * admins, clinics, audit, the operations routes), on top of the workbench
 * card grammar (@/components/uz/workbench), so each list reads the same way:
 * one card, a 40px header row on the table, 48px rows, the toolbar strip
 * under the card's header and the range and pager in its footer.
 *
 *   TH / TD         classes for the kit Th / Td: the header row on
 *                   surface-2 in label-xs at 40px, body cells at least 48px
 *                   (TD_STACK for a stacking table)
 *   ListToolbar     the strip under a list card's header: search grows,
 *                   filters and the submit keep their 40px size
 *   ListFooter      the card's foot: which rows are shown, then the pager
 *   NoticeRegion    the live region an action reports into
 *                   (`.admin-user-notice`, which the e2e flows read)
 *   stripColumns    equal StatStrip columns for a count of figures
 *   AdminSkeleton   loading, in the geometry of the page it waits for
 */
import type { FormEvent, ReactNode } from "react";

import { fill, useLanguage } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import { adminUiCopy } from "@/lib/admin-ui-copy";
import { cn } from "@/lib/utils";
import { Alert } from "@/components/uz/ui/alert";
import { WbCard, WbFooter } from "@/components/uz/workbench";

export const TH = "h-10 bg-surface-2 py-0 text-label-xs text-muted-foreground";
export const TD = "h-12";
/** A `<Table stack>` row turns into a card under 768px; its cells keep their own height there. */
export const TD_STACK = "md:h-12";

/** Search grows; filters and the submit keep their own 40px size and wrap as a group. */
export function ListToolbar({
  search,
  filters,
  actions,
  className,
  onSubmit,
  ...props
}: {
  search?: ReactNode;
  filters?: ReactNode;
  actions?: ReactNode;
  className?: string;
  role?: string;
  "aria-label"?: string;
  /** Makes the strip a form (a search that is submitted, not typed live). */
  onSubmit?: (event: FormEvent<HTMLFormElement>) => void;
}) {
  const body = (
    <>
      {search ? <div className="min-w-[min(100%,16rem)] flex-1">{search}</div> : null}
      {filters ? <div className="flex max-w-full min-w-0 flex-wrap items-center gap-3">{filters}</div> : null}
      {actions ? <div className="flex flex-wrap items-center gap-3">{actions}</div> : null}
    </>
  );
  const classes = cn("flex flex-wrap items-center gap-3 border-b border-line px-panel py-3", className);
  return onSubmit ? (
    <form className={classes} onSubmit={onSubmit} {...props}>
      {body}
    </form>
  ) : (
    <div className={classes} {...props}>
      {body}
    </div>
  );
}

/** "26–50 of 1 813", or nothing when there is nothing to count. */
export function RangeText({ from, to, total }: { from: number; to: number; total: number }) {
  const { lang } = useLanguage();
  if (!total || to < from) return null;
  return (
    <p className="text-paragraph-sm text-muted-foreground tabular-nums">
      {fill(adminUiCopy[lang].rangeOf, { from: formatNumber(lang, from), to: formatNumber(lang, to), total: formatNumber(lang, total) })}
    </p>
  );
}

/** The range on the left, the pager on the right, a note on its own line under both. */
export function ListFooter({ children, pager, note, className }: { children?: ReactNode; pager?: ReactNode; note?: ReactNode; className?: string }) {
  if (!children && !pager && !note) return null;
  return (
    <WbFooter className={cn("justify-between", className)}>
      {children ?? <span />}
      {pager ? <div className="ml-auto">{pager}</div> : null}
      {note ? (
        <p className="basis-full text-paragraph-xs text-muted-foreground" role="note">
          {note}
        </p>
      ) : null}
    </WbFooter>
  );
}

/**
 * The live region an action reports into. It must sit in a flex column with
 * `gap-section`: empty, it takes no height and gives back the gap after it,
 * so the page does not open a blank band where no notice is shown.
 */
export function NoticeRegion({ notice, onDismiss, dismissLabel, className }: { notice: string; onDismiss?: () => void; dismissLabel?: string; className?: string }) {
  return (
    <div aria-live="polite" data-admin-notice="" className={cn("admin-user-notice min-h-6 empty:-mb-section empty:min-h-0", className)}>
      {notice ? (
        <Alert dismissLabel={dismissLabel} onDismiss={onDismiss} status="information">
          {notice}
        </Alert>
      ) : null}
    </div>
  );
}

/**
 * The work grid (main | 22.5rem side), split by its own width rather than the
 * viewport's: beside an open sidebar at 1024px the main card would get 320px,
 * so the two columns start at a 56rem container and stack below it. Cards in
 * it are grid items and share the row height.
 */
export function WorkGrid({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className="@container min-w-0">
      <div className={cn("grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]", className)}>{children}</div>
    </div>
  );
}

/** Equal StatStrip columns: one row on a wide screen when the figures fit. */
export function stripColumns(count: number): string {
  if (count >= 6) return "sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6";
  if (count === 5) return "sm:grid-cols-2 lg:grid-cols-5";
  if (count === 4) return "sm:grid-cols-2 xl:grid-cols-4";
  if (count === 3) return "sm:grid-cols-3";
  if (count === 2) return "sm:grid-cols-2";
  return "";
}

const bone = "uz-shimmer rounded-sm bg-weak";

/**
 * Loading in the geometry of the screen: the figures strip, then either one
 * list card (header, toolbar, table rows, footer) or the work grid (a main
 * card and a side card of the same height).
 */
export function AdminSkeleton({ label, figures = 0, layout = "list" }: { label: string; figures?: number; layout?: "list" | "grid" | "wide" }) {
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      {figures ? (
        <div className={cn("grid gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line", stripColumns(figures))}>
          {Array.from({ length: figures }).map((_, index) => (
            <div className="grid gap-4 bg-surface-1 p-panel" key={index}>
              <span className={cn(bone, "h-4 w-32 max-w-full")} />
              <span className={cn(bone, "h-7 w-16")} />
            </div>
          ))}
        </div>
      ) : null}
      {layout === "list" ? (
        <WbCard as="div">
          <div className="flex min-h-14 items-center gap-3 border-b border-line px-panel py-3">
            <span className={cn(bone, "h-4 w-40")} />
            <span className={cn(bone, "h-3 w-10")} />
            <span className={cn(bone, "ml-auto hidden h-10 w-36 rounded-[10px] sm:block")} />
          </div>
          <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3">
            <span className={cn(bone, "h-10 min-w-[min(100%,16rem)] flex-1 rounded-[10px]")} />
            <span className={cn(bone, "h-10 w-44 rounded-[10px]")} />
          </div>
          <div className="h-10 border-b border-line bg-surface-2" />
          {[0, 1, 2, 3, 4, 5].map((row) => (
            <div className="flex min-h-12 items-center gap-3 border-b border-line px-panel py-3 last:border-b-0" key={row}>
              <span className={cn(bone, "size-8 shrink-0 rounded-full")} />
              <span className={cn(bone, "h-3 w-1/4")} />
              <span className={cn(bone, "ml-auto h-3 w-1/6")} />
            </div>
          ))}
        </WbCard>
      ) : (
        <WorkGrid className={layout === "grid" ? undefined : "@4xl:grid-cols-1"}>
          {(layout === "grid" ? [0, 1] : [0]).map((card) => (
            <WbCard as="div" className="min-h-80" key={card}>
              <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
                <span className={cn(bone, "h-4 w-40")} />
              </div>
              <div className="grid flex-1 content-start gap-4 p-panel">
                <span className={cn(bone, "h-3 w-3/4")} />
                <span className={cn(bone, "h-2 w-full rounded-full")} />
                <span className={cn(bone, "h-3 w-1/2")} />
                <span className={cn(bone, "h-2 w-full rounded-full")} />
              </div>
            </WbCard>
          ))}
        </WorkGrid>
      )}
    </div>
  );
}
