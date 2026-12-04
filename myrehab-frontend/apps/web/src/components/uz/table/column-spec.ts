/**
 * The column contract — section 8 of the visual-transformation mandate.
 *
 * A clinical table is not markup. Twenty-eight `<table>` elements shipped in
 * this product with the column's meaning spread across three places: the header
 * cell held the label, the body cell held the formatting, and the sort order —
 * where one existed at all — held whatever `Array.prototype.sort` does to
 * strings. That is how a money column ends up ordering "1 000 000 UZS" before
 * "999 UZS", and how a header ships in English on a Russian screen.
 *
 * So a column is DECLARED, once, as data. Every property the mandate names is a
 * required field, which means the type system refuses a column that omits one:
 *
 *   id          stable semantic identifier — DOM hooks, saved preferences, tests
 *   labelKey    corpus key; four languages by construction, never a literal
 *   labelFallback English, for the corpus-missing path only
 *   sourceField the exact API field this column reads, so a number on screen can
 *               be traced back to the response that produced it
 *   type        what the value IS, which decides alignment and sort semantics
 *   sortValue   THE RAW SORTER. Returns the underlying value — a number, an
 *               epoch, a canonical string — NEVER the formatted text. Returns
 *               null for "no value", and the table always sorts nulls last in
 *               both directions so absence never masquerades as the smallest
 *               number.
 *   format      what the reader sees. May return a node; is never sorted on.
 *   unit        the unit the value carries, or null when it is unitless
 *   align       "end" for numbers (right, tabular), "start" for everything else
 *   width       a CSS width for the column, sized from the LONGEST translation
 *   priority    1 never hidden · 2 hidden below the wide profiles · 3 optional
 *   hideable    whether the reader may turn it off
 *   importance  why the column exists clinically — the field that makes an
 *               unjustified column obvious in review
 *
 * `rowKey` and the specs together are everything the renderer needs; the
 * renderer holds no knowledge of any particular table.
 */
import type { ReactNode } from "react";

import type { LanguageCode } from "@/lib/i18n";

export type ColumnType = "text" | "number" | "money" | "date" | "enum" | "count" | "ratio";

/** 1 is shown at every supported viewport; 3 is the first to go. */
export type ColumnPriority = 1 | 2 | 3;

export type ClinicalImportance =
  /** Identifies the row — patient, ledger entry, event. Never hidden. */
  | "identifying"
  /** A value a clinician reads to make a decision. */
  | "clinical"
  /** Money, payout state, workload — operational truth. */
  | "operational"
  /** Provenance, references, audit context. */
  | "contextual";

export type FormatContext = {
  lang: LanguageCode;
  t: (key: string, fallback: string) => string;
};

export type ColumnSpec<Row> = {
  id: string;
  labelKey: string;
  labelFallback: string;
  sourceField: string;
  type: ColumnType;
  /** The RAW value to order by. Never the formatted string. Null sorts last. */
  sortValue: (row: Row) => number | string | null;
  format: (row: Row, ctx: FormatContext) => ReactNode;
  unit: string | null;
  align: "start" | "end";
  width: string;
  priority: ColumnPriority;
  hideable: boolean;
  importance: ClinicalImportance;
};

/**
 * Numbers align right and are declared right by their type, so a table cannot
 * drift into left-aligned money. Used by the declarations rather than by the
 * renderer, so an author sees the alignment they are getting.
 */
export const alignFor = (type: ColumnType): "start" | "end" =>
  type === "number" || type === "money" || type === "count" || type === "ratio" ? "end" : "start";

/** True for the types that must render with tabular figures so digits line up. */
export const isNumeric = (type: ColumnType): boolean => alignFor(type) === "end";

/**
 * A decimal money string as the ledger holds it, as a number for ordering ONLY.
 *
 * The displayed value stays the server's own string — this product does not
 * re-round money — but "1000.00" must order above "999.00", which string
 * comparison gets exactly wrong. A value that is not a number sorts as absent.
 */
export function moneySortValue(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** An ISO timestamp as an epoch for ordering. Unparseable or absent sorts last. */
export function dateSortValue(value: string | null | undefined): number | null {
  if (typeof value !== "string" || value === "") return null;
  const t = Date.parse(value);
  return Number.isFinite(t) ? t : null;
}

/**
 * Compare two raw sort values. Nulls are ALWAYS last, in both directions:
 * "this row has no amount" is not "this row has the smallest amount", and a
 * descending sort that floats every unknown to the top is worse than no sort.
 */
export function compareRaw(a: number | string | null, b: number | string | null, desc: boolean): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  let order: number;
  if (typeof a === "number" && typeof b === "number") order = a - b;
  else order = String(a).localeCompare(String(b));
  return desc ? -order : order;
}

/** Columns visible at a given priority cut. Priority 1 is never dropped. */
export function visibleAtPriority<Row>(columns: readonly ColumnSpec<Row>[], cut: ColumnPriority): ColumnSpec<Row>[] {
  return columns.filter((c) => c.priority <= cut);
}
