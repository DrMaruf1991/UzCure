"use client";

/**
 * The plan review's local grammar, on top of the workbench card parts.
 *
 * Every section of the generated plan is read the same way — one card, a
 * 56px header with its count and a disclosure, a body — so the doctor learns
 * the page once. This file holds the few pieces that repeat across sections:
 * the payload readers, the language-of-parts markers, the collapsible section
 * card, the table geometry (a real table from 56rem of card width, stacked
 * rows below it) and the small group title.
 */
import { createContext, useContext, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/uz/primitives";
import { Tooltip } from "@/components/uz/ui/tooltip";
import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";
import { cn } from "@/lib/utils";

export type Dict = Record<string, unknown>;

export const isDict = (value: unknown): value is Dict =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

/** Text a clinician can read, or "" — never "undefined" or "[object Object]". */
export function text(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

/* LANGUAGE OF PARTS. The plan body is written in the patient's language; the
   interface is in the reader's. Clinical fragments are marked with the plan's
   tag so assistive technology pronounces them correctly, and labels stay in
   the interface language (WCAG 3.1.2; board round 2, D19). The tag travels by
   context so every row and helper marks its own values without threading a
   prop through every component. */
export const DocLangContext = createContext<string | null>(null);

export function Clin({ children }: { children: ReactNode }) {
  const lang = useContext(DocLangContext);
  return <span lang={lang ?? undefined}>{children}</span>;
}

/* A GUIDELINE BODY IS NOT THE PLAN'S LANGUAGE EITHER. "World Physio 2020" and
   "ESO 2022" are the names of real organisations, correct in Latin in all four
   languages; translating them would break the citation. They are English, and
   they say so. */
export function Cite({ children }: { children: ReactNode }) {
  return <span lang="en">{children}</span>;
}

/**
 * One section of the plan as a collapsible card. `plan-acc` / `plan-acc-btn` /
 * `plan-acc-body` and the `{id}-body` region are the hooks the print sheet and
 * the specs read; the body stays in the document when shut (`hidden`), so a
 * collapsed section is still printed, searched and asserted on.
 */
export function SectionCard({
  id,
  title,
  meta,
  badge,
  open,
  onToggle,
  labels,
  flush = false,
  children,
}: {
  id: string;
  title: string;
  meta?: ReactNode;
  /** One status Badge beside the disclosure (a danger count on the safety card). */
  badge?: ReactNode;
  open: boolean;
  onToggle: (next: boolean) => void;
  labels: { expand: string; collapse: string };
  /** Tables and lists run edge to edge. */
  flush?: boolean;
  children: ReactNode;
}) {
  const titleId = `${id}-title`;
  return (
    <WbCard id={id} className="plan-acc scroll-mt-20" aria-labelledby={titleId}>
      <WbHeader
        title={title}
        titleId={titleId}
        meta={meta}
        className={open ? undefined : "border-b-0"}
        actions={
          <>
            {badge}
            <Tooltip content={open ? labels.collapse : labels.expand}>
              <Button
                aria-controls={`${id}-body`}
                aria-expanded={open}
                aria-labelledby={titleId}
                className="plan-acc-btn size-10"
                onClick={() => onToggle(!open)}
                size="icon"
                variant="ghost"
              >
                <ChevronDown aria-hidden="true" className={cn("size-5 transition-transform duration-200 motion-reduce:transition-none", open && "rotate-180")} />
              </Button>
            </Tooltip>
          </>
        }
      />
      <WbBody className="plan-acc-body" flush={flush} hidden={!open} id={`${id}-body`}>
        {children}
      </WbBody>
    </WbCard>
  );
}

/** A titled group inside a card body: 14px semibold, 12px to its content. */
export function Group({ id, title, titleId, tone, children, className }: { id?: string; title: ReactNode; titleId?: string; tone?: "danger"; children: ReactNode; className?: string }) {
  return (
    <section aria-labelledby={titleId} className={cn("grid min-w-0 content-start gap-3", className)} id={id}>
      <h3 className={cn("text-label-sm", tone === "danger" ? "text-danger" : "text-foreground")} id={titleId}>
        {title}
      </h3>
      {children}
    </section>
  );
}

/** Prose items as a plain bulleted list, 4px apart. */
export function Bullets({ items, lang, className }: { items: string[]; lang?: string | null; className?: string }) {
  if (!items.length) return null;
  return (
    <ul className={cn("m-0 grid list-disc gap-1 pl-5 text-paragraph-sm text-foreground marker:text-soft-foreground", className)} lang={lang ?? undefined}>
      {items.map((item, index) => (
        <li key={item.slice(0, 24) + index}>{item}</li>
      ))}
    </ul>
  );
}

/* ---- TABLE GEOMETRY ----
   A plan table is a real <table> once its card is 56rem wide (the whole
   document column at 1920px), and a list of stacked rows below that, where
   each cell prints its column name above its value. The container is the
   card body (`@container/ex`), because the document column is narrower than
   the viewport by the outline and the inspector. */
export const TBL = {
  wrap: "@container/ex min-w-0",
  table: "block w-full border-collapse text-left @4xl/ex:table",
  head: "sr-only @4xl/ex:not-sr-only @4xl/ex:table-header-group",
  th: "h-10 border-b border-line bg-surface-2 px-3 text-left align-middle text-label-xs font-medium text-muted-foreground first:pl-panel last:pr-panel",
  body: "block border-b border-line last:border-b-0 @4xl/ex:table-row-group",
  /** A row's cells as a 4-column grid while stacked. */
  row: "grid grid-cols-2 gap-x-4 gap-y-3 px-panel pt-3 @lg/ex:grid-cols-4 @4xl/ex:table-row @4xl/ex:p-0",
  /** A row that is the whole record (no band follows it). */
  rowSolo: "pb-3 @4xl/ex:pb-0",
  td: "block min-w-0 align-top text-paragraph-sm text-foreground before:mb-1 before:block before:text-paragraph-xs before:text-muted-foreground before:content-[attr(data-label)] @4xl/ex:table-cell @4xl/ex:px-3 @4xl/ex:py-3 @4xl/ex:before:hidden @4xl/ex:first:pl-panel @4xl/ex:last:pr-panel",
  /** The identity cell: full width while stacked, no label. */
  lead: "col-span-full before:hidden @4xl/ex:col-auto",
  /** The band under a row: the whole width, 12px under the row. */
  band: "block @4xl/ex:table-row",
  bandCell: "block px-panel pt-3 pb-3 @4xl/ex:table-cell @4xl/ex:pt-0",
} as const;
