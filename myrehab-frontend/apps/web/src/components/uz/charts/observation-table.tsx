"use client";

/**
 * The accessible equivalent of an observation line — the same facts, as numbers.
 *
 * This is not a fallback. A clinician who wants the exact value, a screen-reader
 * user, a printout and a reader at 200% zoom all end up here, and the mandate is
 * explicit that a beautiful inaccessible chart fails. It is built on the same
 * column contract as every other table in the product (table/column-spec.ts), so
 * the date sorts on its epoch and the score on its number, not on the text.
 *
 * The "days since previous reading" column is the gap the line draws as a dash,
 * written out. It is a subtraction of two dates the server sent — it asserts
 * nothing about the patient, and it is the one place a reader who cannot see the
 * dashes learns that six days went unmeasured.
 */
import { useMemo } from "react";

import { useLanguage, fill } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { Absent } from "../primitives";
import { DataTable } from "../table/data-table";
import type { ColumnSpec } from "../table/column-spec";
import type { Observation } from "./clinical-series";

type Row = Observation & { index: number; gapDays: number | null };

export function ObservationTable({
  tableId,
  caption,
  unit,
  observations,
  empty,
}: {
  tableId: string;
  caption: string;
  unit: string | null;
  observations: readonly Observation[];
  empty: React.ReactNode;
}) {
  const { t } = useLanguage();

  const rows = useMemo<Row[]>(
    () =>
      observations.map((o, i) => ({
        ...o,
        index: i,
        gapDays: i === 0 ? null : Math.round((o.time - observations[i - 1].time) / 86_400_000),
      })),
    [observations],
  );

  const columns = useMemo<ColumnSpec<Row>[]>(
    () => [
      {
        id: "observed-on",
        labelKey: "chartColObservedOn",
        labelFallback: "Recorded on",
        sourceField: "outcomes/my/chart-data → data[].date",
        type: "date",
        sortValue: (row) => row.time,
        format: (row, ctx) =>
          formatDateTime(ctx.lang, row.date, { day: "numeric", month: "short", year: "numeric" }) || row.date,
        unit: null,
        align: "start",
        width: "11rem",
        priority: 1,
        hideable: false,
        importance: "identifying",
      },
      {
        id: "score",
        labelKey: "chartColScore",
        labelFallback: "Score",
        sourceField: "outcomes/my/chart-data → data[].value",
        type: "number",
        sortValue: (row) => row.value,
        /* Printed exactly as the server sent it. No rounding, no percentage, no
           conversion into the reader's locale numerals beyond the browser's own
           digit shaping. */
        format: (row) => <span data-cell-value={row.value}>{row.value}</span>,
        unit,
        align: "end",
        width: "7rem",
        priority: 1,
        hideable: false,
        importance: "clinical",
      },
      {
        id: "scale",
        labelKey: "chartColScale",
        labelFallback: "Scale maximum",
        sourceField: "outcomes/my/chart-data → data[].max",
        type: "number",
        sortValue: (row) => row.max,
        format: (row, ctx) =>
          row.max === null ? <Absent label={ctx.t("chartScaleAbsent", "The source did not state a scale")} /> : row.max,
        unit: null,
        align: "end",
        width: "9rem",
        priority: 2,
        hideable: true,
        importance: "contextual",
      },
      {
        id: "gap-days",
        labelKey: "chartColGapDays",
        labelFallback: "Days since previous reading",
        sourceField: "derived from two consecutive data[].date values",
        type: "count",
        sortValue: (row) => row.gapDays,
        format: (row, ctx) =>
          row.gapDays === null ? (
            <Absent label={ctx.t("chartGapFirst", "First reading in this period")} />
          ) : (
            row.gapDays
          ),
        unit: null,
        align: "end",
        width: "14rem",
        priority: 2,
        hideable: true,
        importance: "clinical",
      },
    ],
    [unit],
  );

  return (
    <DataTable
      caption={unit ? fill(t("chartTableCaptionUnit", "{caption} — values in {unit}"), { caption, unit }) : caption}
      columns={columns}
      empty={empty}
      rowKey={(row) => `${row.date}-${row.index}`}
      rows={rows}
      tableId={tableId}
    />
  );
}
