/**
 * The doctor workspace's local parts on top of the workbench card grammar
 * (@/components/uz/workbench): the pieces every doctor page repeats and
 * neither the workbench nor the kit carries.
 *
 *   WbToolbar      the strip under a card header: search grows, filters keep
 *                  their size, one 40px control height, a hairline beneath
 *   WB_TH          the header-cell look for a kit <Th> set flush in a card:
 *                  40px, surface-2 ground, label-xs in the muted colour
 *   WbRowsSkeleton loading rows in the geometry of a WbList (48px rows)
 *   RegionHead     the heading row of a page region that is not a card (a
 *                  figures strip, a group of cards): h2 left, actions right
 */
import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "@/lib/utils";

export function WbToolbar({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("flex flex-wrap items-center gap-3 border-b border-line px-panel py-3", className)} data-toolbar="" {...props} />;
}

/** Merged over the kit Th: one header row height and type on every doctor table. */
export const WB_TH = "h-10 bg-surface-2 py-0 text-label-xs text-muted-foreground";

export function WbRowsSkeleton({ label, rows = 4, className }: { label: string; rows?: number; className?: string }) {
  const bone = "uz-shimmer rounded-sm bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className={cn("grid divide-y divide-line", className)} role="status">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, row) => (
        <span aria-hidden="true" className="flex min-h-14 items-center gap-3 px-panel py-3" key={row}>
          <span className={cn(bone, "size-8 shrink-0 rounded-full")} />
          <span className="grid flex-1 gap-2">
            <span className={cn(bone, "h-3", row % 2 ? "w-2/5" : "w-1/2")} />
            <span className={cn(bone, "h-3", row % 3 ? "w-3/4" : "w-3/5")} />
          </span>
        </span>
      ))}
    </div>
  );
}

export function RegionHead({ title, titleId, meta, actions, className }: { title: ReactNode; titleId?: string; meta?: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <div className={cn("flex min-h-10 flex-wrap items-center justify-between gap-x-4 gap-y-2", className)}>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1">
        <h2 className="text-label-md text-foreground" id={titleId}>
          {title}
        </h2>
        {meta ? <span className="text-paragraph-xs text-muted-foreground tabular-nums">{meta}</span> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-3">{actions}</div> : null}
    </div>
  );
}
