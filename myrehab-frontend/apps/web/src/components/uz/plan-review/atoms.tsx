"use client";

/**
 * Small presentational atoms of the plan review screen: language-of-parts
 * markers, a facts cell, a stacked-table cell label.
 */
import type { ReactNode } from "react";

import { Clin, type HeldSentenceMarker } from "@/components/uz/plan-doc-lang";
import { cn } from "@/lib/utils";
import { attributeValueLabel } from "./model";

/* A GUIDELINE BODY IS NOT THE PLAN'S LANGUAGE EITHER. "World Physio 2020" and
   "ESO 2022" are the names of real organisations: they are correct in Latin in
   every one of the four languages, and translating them would break the
   citation. Measured on the deployed Russian plan screen they carried no `lang`
   marker at all, in neither the exercise badge nor the reference list, so a
   Russian screen reader pronounced Latin letters with Russian phonemes. They
   are not `Clin` either — `Clin` says "the plan's language", and the plan here
   is Uzbek Cyrillic. They are English, and they say so. */
export function Cite({ children }: { children: ReactNode }) {
  return <span lang="en">{children}</span>;
}

/* A vocabulary value ("left", "WBAT", "supervised") is rendered through the
   interface's own translation and is therefore interface text; a free-text
   value ("Use arm support if the knee gives way") is the plan's text. Only the
   latter is tagged with the plan language (board round 3, item 6). */
export function AttrValue({ field, value, t, held }: { field: string; value: string; t: (k: string, f?: string) => string; held?: HeldSentenceMarker }) {
  const label = attributeValueLabel(t, field, value);
  const translated = label !== value && label !== value + "/10";
  return translated && !held ? <>{label}</> : <Clin held={held} interfaceText={translated}>{label}</Clin>;
}

/** One label/value cell of a bordered facts grid. */
export function Fact({
  label,
  children,
  interfaceText = false,
  held,
  className,
  ...props
}: {
  label: ReactNode;
  children: ReactNode;
  /** The value is interface text (a number, a date, a translated word), not the plan's own words. */
  interfaceText?: boolean;
  held?: HeldSentenceMarker;
  className?: string;
} & Omit<React.HTMLAttributes<HTMLDivElement>, "children">) {
  return (
    <div className={cn("grid min-w-0 content-start gap-1 bg-surface-1 px-4 py-3", className)} {...props}>
      <dt className="text-label-xs text-muted-foreground">{label}</dt>
      <dd className="m-0 text-paragraph-sm break-words text-foreground">{interfaceText ? children : <Clin held={held}>{children}</Clin>}</dd>
    </div>
  );
}

/** A cell's label, shown only where the table has become a stack of cards. */
export function CellLabel({ children }: { children: ReactNode }) {
  return <span className="mb-0.5 block text-label-xs text-muted-foreground @3xl:hidden">{children}</span>;
}
