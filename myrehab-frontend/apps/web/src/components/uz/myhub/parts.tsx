"use client";

/**
 * The small, shared pieces of MyHub: how a server field is read in the
 * reader's language, each item kind's identity (its icon and colour), and the
 * fact grid the reader drawer uses for dates, places and evidence.
 */
import type { ReactNode } from "react";
import { Brain, CalendarDays, Newspaper, Stethoscope } from "lucide-react";

import type { LanguageCode } from "@/lib/i18n";
import { cn } from "@/lib/utils";

export type Dict = Record<string, unknown>;
export type HubKind = "journal" | "question" | "case" | "event";
export type HubTone = "brand" | "neutral" | "success" | "warning" | "danger" | "violet";

export const text = (v: unknown): string => (typeof v === "string" ? v.trim() : typeof v === "number" ? String(v) : "");

/** Server summaries arrive as HTML fragments; they are rendered as text, never injected. */
export const plain = (html: string): string[] =>
  html
    .replace(/<\s*(br|\/p|\/li|\/h\d)[^>]*>/gi, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .split(/\n+/)
    .map((s) => s.trim())
    .filter(Boolean);

/** The reader's language first, then the languages the item was written in. */
export function pick(lang: LanguageCode, item: Dict, base: string): string {
  /* The unsuffixed field is the English original, so it sits right after the
     reader's own language: an English reader must never be handed the Russian
     sibling merely because it exists. */
  const order = lang === "ru" ? ["_ru", "_en", "", "_uz"] : lang === "en" ? ["_en", "", "_uz", "_ru"] : ["_uz", "_en", "", "_ru"];
  for (const suffix of order) {
    const v = text(item[`${base}${suffix}`]);
    if (v) return v;
  }
  return "";
}

/* Each kind keeps one identity everywhere it appears — card, reader header,
   Today's digest: a 16px icon in the kind's colour beside its name. Journals
   brand, board questions violet, cases green, events amber. The colour is
   the kind's identity on the icon only; no card or chip is tinted. */
export const KIND_ICON: Record<HubKind, typeof Newspaper> = {
  journal: Newspaper,
  question: Brain,
  case: Stethoscope,
  event: CalendarDays,
};

export const KIND_TONE: Record<HubKind, HubTone> = {
  journal: "brand",
  question: "violet",
  case: "success",
  event: "warning",
};

export const TONE_TEXT: Record<HubTone, string> = {
  brand: "text-primary",
  neutral: "text-muted-foreground",
  success: "text-success",
  warning: "text-warning",
  danger: "text-danger",
  violet: "text-caution",
};

export function KindIcon({ kind, className }: { kind: HubKind; className?: string }) {
  const Icon = KIND_ICON[kind];
  return <Icon aria-hidden="true" className={cn("size-4 shrink-0", TONE_TEXT[KIND_TONE[kind]], className)} />;
}

export type Fact = { key: string; icon?: ReactNode; label: string; value: ReactNode };

/** Label/value facts on a grid (the workbench fact grammar); nothing is drawn when the server sent none. */
export function FactGrid({ items, className }: { items: Array<Fact | null>; className?: string }) {
  const shown = items.filter((item): item is Fact => item !== null);
  if (!shown.length) return null;
  return (
    <dl className={cn("m-0 grid gap-x-6 gap-y-4 sm:grid-cols-2", className)}>
      {shown.map((fact) => (
        <div key={fact.key} className="grid min-w-0 content-start gap-1">
          <dt className="text-paragraph-xs text-muted-foreground">{fact.label}</dt>
          <dd className="m-0 text-paragraph-sm break-words text-foreground">{fact.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A titled block of the reader: a sentence-case group title over its content. */
export function ReaderSection({ label, icon, children, className }: { label: ReactNode; icon?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cn("grid gap-2", className)}>
      {/* A level-3 heading drawn as a group title. Not an <h3>: inside a
          MyHub item the theme's unlayered `.uz-app h3` size and the legacy
          `.myhub-item h3` clamp would both override it. */}
      <p aria-level={3} className="flex items-center gap-2 text-label-sm text-foreground [&_svg]:size-4 [&_svg]:text-soft-foreground" role="heading">
        {icon}
        {label}
      </p>
      {children}
    </section>
  );
}
