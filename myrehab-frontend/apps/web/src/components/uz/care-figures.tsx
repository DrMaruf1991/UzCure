/**
 * The one way a community-care screen prints a figure.
 *
 * GP, patronage-nurse and caregiver screens print counts, doses and vital
 * signs. Three contracts hold for every one of them, whatever shape it takes:
 *
 *   value === null  is the server not having said. It renders through `Absent`
 *                   — an em dash to the eye, real words to a screen reader —
 *                   and NEVER as 0, "0%", "—" or an empty cell.
 *
 *   source          names the response field the figure was read from, emitted
 *                   as `data-uz-source`. The community-care barrier refuses a
 *                   figure whose named field is in no response the page
 *                   received, which is how "traceable to the API response"
 *                   stops being a promise and becomes an assertion.
 *
 *   unit            an atom: it never breaks across lines ("зарба/дақ" split at
 *                   its slash in uz-Cyrl at 1920x1080 before this rule).
 *
 *   CareFigures  a list of labelled figures on the workbench row grammar: the
 *                label on the left, the value on the right, hairlines between
 *                rows, each row at least 48px — the shape a record drawer or a
 *                facts card reads in.
 *   CareValue    one figure inside a table cell or a sentence.
 */
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";
import { Absent } from "./primitives";

export type CareFigure = {
  /** Translated, in all four languages, by the caller. */
  label: string;
  /** `null` means the server did not state this. It is not zero. */
  value: number | string | null;
  /** Rendered beside the value: "days", "%", "/10". Dropped when absent. */
  unit?: string;
  /**
   * The field this came from, dotted from the root of the response body
   * (`summary.total`, `recent_compliance.rate`), or `<endpoint>.length` where
   * the figure counts the rows that arrived.
   */
  source: string;
  /**
   * What assistive technology hears where the value is absent — "no streak
   * recorded", not "dash". Required whenever `value` can be null.
   */
  absentLabel?: string;
};

export function CareFigures({
  figures,
  className,
  label,
}: {
  figures: readonly CareFigure[];
  className?: string;
  /** The accessible name of the list itself, e.g. "Vitals". */
  label?: string;
}) {
  const shown = figures.filter(Boolean);
  if (!shown.length) return null;
  return (
    <dl aria-label={label} className={cn("m-0 grid divide-y divide-line", className)}>
      {shown.map((figure) => (
        <div key={`${figure.source}:${figure.label}`} className="flex min-h-12 items-center justify-between gap-4 py-3">
          <dt className="min-w-0 text-paragraph-sm text-muted-foreground">{figure.label}</dt>
          {/* break-normal: a figure is never split, whatever the dd default allows. */}
          <dd className="m-0 shrink-0 text-label-sm break-normal text-foreground tabular-nums" data-uz-source={figure.source}>
            {figure.value === null ? <Absent label={figure.absentLabel ?? figure.label} /> : <FigureValue value={figure.value} unit={figure.unit} />}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function FigureValue({ value, unit }: { value: number | string; unit?: string }) {
  return (
    <>
      {value}
      {unit ? <span className="ml-1 font-normal whitespace-nowrap text-muted-foreground">{unit}</span> : null}
    </>
  );
}

/**
 * One figure outside a list — inside a table cell or a sentence.
 * Same contract, same absence primitive.
 */
export function CareValue({ value, unit, source, absentLabel }: Omit<CareFigure, "label"> & { absentLabel: string }): ReactNode {
  if (value === null) return <Absent label={absentLabel} />;
  return (
    <span className="tabular" data-uz-source={source}>
      {value}
      {/* data-care-unit: a table that names the unit in its column header hides it here. */}
      {unit ? (
        <span data-care-unit="" className="ml-0.5 whitespace-nowrap text-muted-foreground">
          {unit}
        </span>
      ) : null}
    </span>
  );
}
