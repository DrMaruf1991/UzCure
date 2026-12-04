"use client";

/**
 * Align UI Tooltip (alignui tooltip.tsx, "dark" style): 12px label on the
 * strong ground, 6px radius, tooltip shadow, fade + zoom entry. Base UI keeps
 * it off touch devices and wires aria-describedby. A tooltip only ever
 * restates — never carry information that exists nowhere else on screen.
 */
import type { ReactElement, ReactNode } from "react";
import { Tooltip as BaseTooltip } from "@base-ui/react/tooltip";

export function Tooltip({
  content,
  children,
  side = "top",
}: {
  content: ReactNode;
  /** The trigger element; it keeps its own semantics. */
  children: ReactElement;
  side?: "top" | "bottom" | "left" | "right";
}) {
  return (
    <BaseTooltip.Root>
      <BaseTooltip.Trigger render={children} delay={250} />
      <BaseTooltip.Portal>
        <BaseTooltip.Positioner side={side} sideOffset={6} className="z-[var(--uz-z-menu)]">
          <BaseTooltip.Popup className="uz-popup max-w-64 rounded-md bg-strong px-2 py-1 text-xs text-on-strong shadow-tooltip">
            {content}
          </BaseTooltip.Popup>
        </BaseTooltip.Positioner>
      </BaseTooltip.Portal>
    </BaseTooltip.Root>
  );
}
