"use client";

/**
 * The one clinical table renderer.
 *
 * It knows nothing about any particular table: it is handed `ColumnSpec`s
 * (column-spec.ts) and rows, and it supplies the behaviour every serious
 * clinical table needs and almost none of the twenty-eight in this product had —
 * sorting on the RAW value, a sticky header, column visibility, saved
 * preferences, keyboard reachability, right-aligned tabular numbers, and a
 * caption that says what the table is.
 *
 * WHY TANSTACK TABLE, AND WHERE IT STOPS. `@tanstack/react-table` is headless:
 * it owns sort state, visibility state and row models, and emits no markup and
 * no class names at all. That is the whole reason it is here — a table library
 * with opinions about appearance would recreate, at library scale, the exact
 * `globals.css` vs `uzcure-theme.css` conflict this codebase is trying to shrink.
 * Every element below is ours, on the product's own tokens.
 *
 * NO NEW STYLESHEET RULES. This component adds not one line to either
 * stylesheet. `.doctor-priority-table` is declared in globals.css on the legacy
 * light-only palette and restated in uzcure-theme.css under `.uz-app` because
 * the legacy version is invisible in dark theme — a live duplication that
 * OPUS VISUAL SYSTEM owns removing. Adding a third rule set for tables would
 * make that worse, so the table is built from utilities that resolve to the
 * themed tokens, and every table converted to this renderer is one fewer caller
 * depending on the duplicated pair.
 *
 * SORTING IS A CLINICAL PROPERTY. `sortValue` is the raw value; `format` is the
 * text. They are different functions and the renderer never confuses them, so
 * "1000.00 UZS" cannot sort below "999.00 UZS" and 2026-01-09 cannot sort below
 * 2025-12-31 because "0" < "3". Absent values sort last in both directions
 * (compareRaw), because "no amount recorded" is not "the smallest amount".
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
  type VisibilityState,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ChevronsUpDown, Columns3 } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";
import { compareRaw, isNumeric, type ColumnSpec } from "./column-spec";
import { buttonVariants } from "../primitives";

const PREFS_PREFIX = "uzcure.table.";

function readPrefs(tableId: string): VisibilityState {
  try {
    const raw = window.localStorage.getItem(PREFS_PREFIX + tableId);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return {};
    const out: VisibilityState = {};
    for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) if (typeof v === "boolean") out[k] = v;
    return out;
  } catch {
    return {};
  }
}

function writePrefs(tableId: string, value: VisibilityState): void {
  try {
    window.localStorage.setItem(PREFS_PREFIX + tableId, JSON.stringify(value));
  } catch {
    /* storage unavailable — the choice still applies for this session */
  }
}

export type DataTableProps<Row> = {
  /** Stable id — DOM hooks, saved column preferences, tests. */
  tableId: string;
  /** What this table is, in the reader's language. Rendered as the caption. */
  caption: string;
  columns: readonly ColumnSpec<Row>[];
  rows: readonly Row[];
  rowKey: (row: Row) => string | number;
  /** Shown instead of the table when `rows` is empty. */
  empty: React.ReactNode;
  className?: string;
};

export function DataTable<Row>({ tableId, caption, columns, rows, rowKey, empty, className }: DataTableProps<Row>) {
  "use no memo";
  // TanStack Table v8 mutates its stable instance internally; compiler memoization
  // can freeze row/sort/visibility reads. Keep this integration uncompiled until
  // its API is compiler-compatible; retain the explicit input memos below.
  // https://react.dev/reference/eslint-plugin-react-hooks/lints/incompatible-library
  const { t, lang } = useLanguage();
  const [sorting, setSorting] = useState<SortingState>([]);
  const [visibility, setVisibility] = useState<VisibilityState>({});
  const [chooserOpen, setChooserOpen] = useState(false);
  const [hydrated, setHydrated] = useState(false);

  /* Preferences are read after mount, never during render: the server has no
     localStorage, and reading it in render is how a hydration mismatch ships. */
  useEffect(() => {
    setVisibility(readPrefs(tableId));
    setHydrated(true);
  }, [tableId]);

  const onVisibilityChange = useCallback(
    (updater: VisibilityState | ((old: VisibilityState) => VisibilityState)) => {
      setVisibility((old) => {
        const next = typeof updater === "function" ? updater(old) : updater;
        if (hydrated) writePrefs(tableId, next);
        return next;
      });
    },
    [hydrated, tableId],
  );

  const defs = useMemo<ColumnDef<Row>[]>(
    () =>
      columns.map((spec) => ({
        id: spec.id,
        /* The accessor IS the raw sorter. TanStack orders by the accessor value,
           so wiring it here is what makes "sort the value, never the formatted
           string" structural rather than a convention someone has to remember. */
        accessorFn: (row: Row) => spec.sortValue(row),
        enableSorting: true,
        enableHiding: spec.hideable,
        sortingFn: (a, b, columnId) =>
          compareRaw(
            a.getValue(columnId) as number | string | null,
            b.getValue(columnId) as number | string | null,
            false,
          ),
        sortUndefined: "last",
        /* One direction on the first click, for every column. TanStack's default
           is descending-first for a numeric accessor and ascending-first for a
           string one, so in a ten-column ledger the same gesture reverses
           meaning depending on which header you hit. The arrow always says which
           way it went; what it must not do is vary. */
        sortDescFirst: false,
        cell: (ctx) => spec.format(ctx.row.original, { lang, t }),
        meta: spec,
      })),
    [columns, lang, t],
  );

  /* The generic is threaded explicitly: without it the row and cell
     callbacks below infer `any`, which silences exactly the type errors a
     clinical table most needs — a column id that no longer exists, or a
     cell value read off the wrong shape. */
  // eslint-disable-next-line react-hooks/incompatible-library -- The function-level "use no memo" above isolates TanStack v8; no table instance escapes this renderer.
  const table = useReactTable<Row>({
    data: rows as Row[],
    columns: defs,
    state: { sorting, columnVisibility: visibility },
    onSortingChange: setSorting,
    onColumnVisibilityChange: onVisibilityChange,
    getRowId: (row) => String(rowKey(row)),
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    enableSortingRemoval: true,
  });

  const specById = useMemo(() => new Map(columns.map((c) => [c.id, c])), [columns]);
  const hideable = columns.filter((c) => c.hideable);

  if (rows.length === 0) return <>{empty}</>;

  return (
    <div className={cn("grid gap-2", className)} data-table-id={tableId}>
      {hideable.length > 0 ? (
        <div className="flex justify-end">
          <button
            aria-expanded={chooserOpen}
            className={buttonVariants({ variant: "secondary", size: "sm" })}
            data-testid={`${tableId}-columns`}
            onClick={() => setChooserOpen((v) => !v)}
            type="button"
          >
            <Columns3 aria-hidden="true" className="size-4" />
            {t("tableColumns", "Columns")}
          </button>
        </div>
      ) : null}

      {chooserOpen ? (
        <fieldset className="grid animate-uz-pop gap-1.5 rounded-2xl border border-line bg-surface-1 p-3 shadow-regular-md sm:grid-cols-2 lg:grid-cols-3">
          <legend className="px-1 text-xs font-semibold text-muted-foreground">{t("tableColumnsLegend", "Columns to show")}</legend>
          {hideable.map((spec) => {
            const column = table.getColumn(spec.id);
            return (
              <label className="flex min-h-10 cursor-pointer items-center gap-2.5 rounded-lg px-2 text-sm text-foreground transition-colors duration-200 hover:bg-weak" key={spec.id}>
                <input
                  checked={column?.getIsVisible() ?? true}
                  onChange={(e) => column?.toggleVisibility(e.target.checked)}
                  type="checkbox"
                />
                {t(spec.labelKey, spec.labelFallback)}
              </label>
            );
          })}
        </fieldset>
      ) : null}

      {/* One scroll container for this region, reachable from the keyboard
          because a horizontally scrolling area that only a mouse can pan hides
          columns from a keyboard user entirely. */}
      <div
        className="relative max-w-full overflow-x-auto rounded-2xl border border-line bg-surface-1 shadow-regular-xs"
        role="region"
        aria-label={caption}
        tabIndex={0}
      >
        <table className="w-full border-collapse text-left" data-table="">
          <caption className="sr-only">{caption}</caption>
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => {
                  const spec = specById.get(header.column.id);
                  if (!spec) return null;
                  const sorted = header.column.getIsSorted();
                  const Icon = sorted === "asc" ? ArrowUp : sorted === "desc" ? ArrowDown : ChevronsUpDown;
                  return (
                    <th
                      aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none"}
                      className={cn(
                        // sticky so a clinician scrolling 200 ledger rows never
                        // loses which column they are reading. The stacking
                        // value comes from the named scale (7c984f7e), not from
                        // a number invented here; `z-raised` is not a Tailwind
                        // utility in this repo because the scale lives on
                        // --uz-z-*, so it is applied as the custom property.
                        "sticky top-0 border-b border-line bg-weak p-0 align-bottom",
                        spec.align === "end" ? "text-right" : "text-left",
                      )}
                      data-col-head={spec.id}
                      data-column={spec.id}
                      data-priority={spec.priority}
                      key={header.id}
                      scope="col"
                      style={{ width: spec.width, minWidth: spec.width, zIndex: "var(--uz-z-raised)" }}
                    >
                      <button
                        className={cn(
                          "flex min-h-10 w-full items-center gap-1 px-3 py-2 text-[0.8125rem] font-medium text-muted-foreground transition-colors duration-200 hover:text-foreground",
                          // a label never breaks mid-word, in any of the four
                          // languages: the column width above is sized from the
                          // longest translation, and hyphenation is off
                          "[hyphens:none] [overflow-wrap:normal]",
                          spec.align === "end" ? "justify-end text-right" : "justify-start text-left",
                        )}
                        data-col-sort={spec.id}
                        onClick={header.column.getToggleSortingHandler()}
                        type="button"
                      >
                        <span>{t(spec.labelKey, spec.labelFallback)}</span>
                        <Icon aria-hidden="true" className="size-3.5 shrink-0 opacity-70" />
                        <span className="sr-only">
                          {sorted === "asc"
                            ? t("tableSortedAsc", "sorted ascending")
                            : sorted === "desc"
                              ? t("tableSortedDesc", "sorted descending")
                              : t("tableSortable", "sortable")}
                        </span>
                      </button>
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.map((row) => (
              <tr className="border-b border-line last:border-b-0 transition-colors duration-200 hover:bg-weak" data-row="" key={row.id}>
                {row.getVisibleCells().map((cell) => {
                  const spec = specById.get(cell.column.id);
                  if (!spec) return null;
                  return (
                    <td
                      className={cn(
                        "px-3 py-3 align-middle text-sm text-foreground",
                        spec.align === "end" ? "text-right" : "text-left",
                        isNumeric(spec.type) ? "tabular" : null,
                      )}
                      data-cell={spec.id}
                      data-column={spec.id}
                      key={cell.id}
                    >
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
