"use client";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** PLAN AT A GLANCE (owner directive 2026-10-17; owner rule of the same day:
 * nothing hardcoded in the plan screen, every element from the individual,
 * evidence-based record): one horizontal line under the header whose cells
 * are the record's OWN fields - a goal, the phases it names, its duration, its
 * reassessment, its current concern. A field the record does not hold has no
 * cell: no "not supplied", no "not applicable", no synthetic state such as a
 * current phase the record never recorded. A long value is clamped at four
 * lines and says so with its own "show all" control: nothing is hidden silently
 * (Astra G-1/G-1b). The line itself is absent when the record holds none. */
export type GlanceCell = {
  id: "goal" | "phases" | "duration" | "monitoring" | "concern";
  label: string;
  value: ReactNode;
  tone?: "danger" | "warning";
};

function GlanceValue({ cell, showAll, showLess }: { cell: GlanceCell; showAll: string; showLess: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [overflowing, setOverflowing] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setOverflowing(el.scrollHeight > el.clientHeight + 1);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [cell.value]);
  /* The control is part of the <dd> (Astra AX-1: a <dl> allows only dt, dd and
     div as children); the clamped box is the value's own inner element. */
  return (
    <dd
      className="plan-glance-value"
      data-plan-glance-expanded={expanded ? "true" : "false"}
      data-plan-glance-overflowing={overflowing || expanded ? "true" : "false"}
      data-plan-glance-value=""
    >
      <div className={cn("plan-glance-text", !expanded && "plan-glance-value-clamped")} data-plan-glance-text="" ref={box}>
        {cell.value}
      </div>
      {overflowing || expanded ? (
        <button aria-expanded={expanded} className="plan-glance-more" data-plan-glance-more="" onClick={() => setExpanded(!expanded)} type="button">
          {expanded ? showLess : showAll}
        </button>
      ) : null}
    </dd>
  );
}

export function PlanGlance({ cells, label, showAll, showLess, className }: { cells: readonly GlanceCell[]; label: string; showAll: string; showLess: string; className?: string }) {
  if (!cells.length) return null;
  /* The line's own box is the container its columns are decided from (Astra G-1d:
     a query on the main, which holds the review panel too, gave six columns to an
     857 px column). */
  return (
    <div className="plan-glance-box" data-plan-glance-box="">
    <dl aria-label={label} className={cn("plan-glance", className)} data-plan-glance="" data-plan-glance-cells={cells.length}>
      {cells.map((cell) => (
        <div className="plan-glance-cell" data-plan-glance-cell={cell.id} data-plan-glance-tone={cell.tone} key={cell.id}>
          <dt className="plan-glance-label">{cell.label}</dt>
          <GlanceValue cell={cell} showAll={showAll} showLess={showLess} />
        </div>
      ))}
    </dl>
    </div>
  );
}
