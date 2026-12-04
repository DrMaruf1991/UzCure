"use client";

/**
 * Align UI tab menus on Base UI's Tabs (roving focus, arrow keys, the
 * tab/tabpanel wiring, and the sliding indicator's measured position).
 *
 *   underline  TabMenuHorizontal: a hairline-bounded strip, label-sm tabs in
 *              text-sub-600, the active one text-strong-950 with a 2px
 *              primary bar that slides between tabs.
 *   pill       the segmented look: a bg-weak-50 track with the active tab on
 *              a white chip carrying the toggle shadow, also sliding.
 */
import type { ReactNode } from "react";
import { Tabs as BaseTabs } from "@base-ui/react/tabs";

import { cn } from "@/lib/utils";

export type TabItem<T extends string> = { value: T; label: ReactNode; icon?: ReactNode; count?: number; disabled?: boolean };

export function Tabs<T extends string>({
  value,
  onValueChange,
  items,
  variant = "underline",
  label,
  className,
  children,
}: {
  value: T;
  onValueChange: (value: T) => void;
  items: ReadonlyArray<TabItem<T>>;
  variant?: "underline" | "pill";
  /** Accessible name of the tab list. */
  label: string;
  className?: string;
  /** Panels (<TabPanel>) — optional when the tabs drive a route or a filter. */
  children?: ReactNode;
}) {
  return (
    <BaseTabs.Root value={value} onValueChange={(next) => onValueChange(next as T)} className={cn("min-w-0", className)}>
      <BaseTabs.List
        aria-label={label}
        className={cn(
          "relative isolate flex overflow-x-auto [scrollbar-width:thin]",
          variant === "underline" ? "gap-6 border-b border-line" : "gap-1 rounded-[10px] bg-weak p-1",
        )}
      >
        {items.map((item) => (
          <BaseTabs.Tab
            key={item.value}
            value={item.value}
            disabled={item.disabled}
            className={cn(
              "group/tab relative flex shrink-0 items-center justify-center gap-1.5 text-sm font-medium whitespace-nowrap outline-none transition-colors duration-200 data-disabled:cursor-not-allowed data-disabled:opacity-50 [&_svg]:size-5",
              variant === "underline"
                ? "h-12 text-muted-foreground hover:text-foreground data-active:text-foreground [&_svg]:text-soft-foreground data-active:[&_svg]:text-primary"
                : "min-h-10 flex-1 rounded-md px-3 text-soft-foreground hover:text-muted-foreground data-active:text-foreground",
            )}
          >
            {item.icon}
            {item.label}
            {typeof item.count === "number" ? (
              <span className="tabular grid h-5 min-w-5 place-content-center rounded-full bg-surface-3 px-1.5 text-xs text-muted-foreground group-data-active/tab:bg-primary-soft group-data-active/tab:text-primary-soft-foreground">
                {item.count}
              </span>
            ) : null}
          </BaseTabs.Tab>
        ))}
        <BaseTabs.Indicator
          className={cn(
            "absolute left-0 w-(--active-tab-width) translate-x-(--active-tab-left) transition-[translate,width] duration-300 ease-(--ease-uz) motion-reduce:transition-none",
            variant === "underline" ? "bottom-0 h-0.5 bg-primary" : "top-1 -z-10 h-[calc(100%-0.5rem)] rounded-md bg-surface-1 shadow-toggle",
          )}
        />
      </BaseTabs.List>
      {children}
    </BaseTabs.Root>
  );
}

export function TabPanel({
  value,
  className,
  children,
  keepMounted = false,
}: {
  value: string;
  className?: string;
  children: ReactNode;
  /** Keep an inactive panel in the document (hidden), so its landmarks stay reachable by deep link. */
  keepMounted?: boolean;
}) {
  return (
    <BaseTabs.Panel keepMounted={keepMounted} value={value} className={cn("pt-4 outline-none", className)}>
      {children}
    </BaseTabs.Panel>
  );
}
