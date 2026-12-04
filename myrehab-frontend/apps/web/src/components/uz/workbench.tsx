/**
 * The clinical workbench's card grammar.
 *
 * The composer, the generation run and the plan review are assembled from
 * these parts, so every card on those screens has the same edge, the same
 * header and footer height (56px), the same inner padding and the same status
 * marks. Spacing comes from the workspace tokens (uzcure-theme.css): `panel`
 * inside a card and `section` between cards and regions — 16px on a phone,
 * 24px from 640px — so these screens keep the rhythm of every other page.
 *
 *   WbCard      the surface: a column whose body grows, so cards in one grid
 *               row share a height and their footers line up
 *   WbHeader    title (+ inline meta) on the left, actions on the right
 *   WbBody      the padded content; `flush` for lists and tables that run
 *               edge to edge
 *   WbFooter    the action row, pinned to the card's foot
 *   WbFacts     label/value pairs on a responsive grid
 *   WbList      hairline-divided rows, WbListRow one 48px+ row
 *   WbStepMark  one mark for every step on these screens: done, current,
 *               todo, blocked, optional, failed
 *   WbIdentity  the person bar every detail screen opens with: avatar,
 *               name, one meta line, badges, actions
 */
import type { HTMLAttributes, ReactNode, Ref } from "react";
import { AlertTriangle, Check, X } from "lucide-react";

import { cn } from "@/lib/utils";
import { Avatar } from "./primitives";

type Level = 2 | 3;

export function WbCard({
  as: Tag = "section",
  className,
  ref,
  ...props
}: HTMLAttributes<HTMLElement> & { as?: "section" | "div" | "article" | "aside" | "header" | "form"; ref?: Ref<HTMLElement> }) {
  // `ref` is an ordinary prop in React 19; the cast only widens the tag union.
  return <Tag ref={ref as Ref<never>} className={cn("uz-surface flex min-w-0 flex-col", className)} {...props} />;
}

export function WbHeader({
  title,
  titleId,
  level = 2,
  meta,
  description,
  actions,
  leading,
  className,
}: {
  title: ReactNode;
  titleId?: string;
  /** h2 for a card of the page; h3 for a card inside a titled region. */
  level?: Level;
  /** Quiet text on the title's line: a count, an id, a date. */
  meta?: ReactNode;
  /** One quiet line under the title (the header then grows past 56px). */
  description?: ReactNode;
  actions?: ReactNode;
  /** A mark before the title (a status mark, an avatar) — never a decorative icon disc. */
  leading?: ReactNode;
  className?: string;
}) {
  const Heading = level === 2 ? "h2" : "h3";
  return (
    <div data-wb-header="" className={cn("flex min-h-14 shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-panel py-3", className)}>
      {leading}
      <div className="grid min-w-[min(100%,8rem)] flex-1 gap-0.5">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <Heading id={titleId} className="min-w-0 text-foreground">
            {title}
          </Heading>
          {meta ? <span className="text-paragraph-xs text-muted-foreground tabular-nums">{meta}</span> : null}
        </div>
        {description ? <p className="m-0 text-paragraph-xs text-muted-foreground">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function WbBody({ className, flush = false, ...props }: HTMLAttributes<HTMLDivElement> & { flush?: boolean }) {
  return <div className={cn("min-h-0 min-w-0 flex-1", flush ? "p-0" : "p-panel", className)} {...props} />;
}

export function WbFooter({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("mt-auto flex min-h-14 shrink-0 flex-wrap items-center gap-3 border-t border-line px-panel py-3", className)} {...props} />;
}

const FACT_COLUMNS = {
  1: "",
  2: "sm:grid-cols-2",
  3: "sm:grid-cols-2 lg:grid-cols-3",
  4: "sm:grid-cols-2 xl:grid-cols-4",
} as const;

export type WbFact = { key: string; label: ReactNode; value: ReactNode; lang?: string };

export function WbFacts({ items, columns = 2, className }: { items: ReadonlyArray<WbFact | null | false>; columns?: keyof typeof FACT_COLUMNS; className?: string }) {
  const shown = items.filter((item): item is WbFact => Boolean(item));
  if (!shown.length) return null;
  return (
    <dl className={cn("m-0 grid gap-x-6 gap-y-4", FACT_COLUMNS[columns], className)}>
      {shown.map((item) => (
        <div key={item.key} className="grid min-w-0 content-start gap-1" data-fact={item.key}>
          <dt className="text-paragraph-xs text-muted-foreground" data-fact-label="">{item.label}</dt>
          <dd className="m-0 text-paragraph-sm break-words text-foreground" data-fact-value="" lang={item.lang}>
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function WbList({ className, ...props }: HTMLAttributes<HTMLUListElement>) {
  return <ul className={cn("m-0 grid list-none divide-y divide-line p-0", className)} data-list="" {...props} />;
}

export function WbListRow({ className, ...props }: HTMLAttributes<HTMLLIElement>) {
  /* data-list-row: the test contract for a list row (check-e2e-selectors.mjs). */
  return <li className={cn("flex min-h-12 min-w-0 items-center gap-3 px-panel py-3", className)} data-list-row="" {...props} />;
}

export type WbStepState = "done" | "current" | "todo" | "blocked" | "optional" | "failed";

/** A 20px mark; `index` is printed inside todo/current marks when given. */
export function WbStepMark({ state, index, className }: { state: WbStepState; index?: number; className?: string }) {
  const base = "grid size-5 shrink-0 place-content-center rounded-full text-xs leading-none font-semibold tabular-nums";
  if (state === "done")
    return (
      <span aria-hidden="true" className={cn(base, "bg-success-solid text-on-solid", className)}>
        <Check className="size-3" strokeWidth={3} />
      </span>
    );
  if (state === "failed")
    return (
      <span aria-hidden="true" className={cn(base, "bg-danger-solid text-on-solid", className)}>
        <X className="size-3" strokeWidth={3} />
      </span>
    );
  if (state === "blocked")
    return (
      <span aria-hidden="true" className={cn(base, "bg-warning-soft text-warning", className)}>
        <AlertTriangle className="size-3" strokeWidth={2.5} />
      </span>
    );
  if (state === "current")
    return (
      <span aria-hidden="true" className={cn(base, "bg-primary-soft text-primary ring-1 ring-primary ring-inset", className)}>
        {index ?? <span className="size-1.5 rounded-full bg-current" />}
      </span>
    );
  if (state === "optional")
    return <span aria-hidden="true" className={cn(base, "border border-dashed border-line-strong text-soft-foreground", className)} />;
  return (
    <span aria-hidden="true" className={cn(base, "text-soft-foreground ring-1 ring-line-strong ring-inset", className)}>
      {index ?? null}
    </span>
  );
}

/**
 * The person bar a detail screen opens with (patient, doctor, clinic): a
 * 40px avatar, the name as the card's heading, one quiet meta line, up to a
 * couple of badges after the name and the screen's actions on the right.
 * `min-h-16` so every such bar in the workspace is the same height.
 */
export function WbIdentity({
  name,
  meta,
  badges,
  actions,
  titleId,
  level = 2,
  avatar,
  className,
  ...props
}: Omit<HTMLAttributes<HTMLElement>, "children"> & {
  name: string;
  meta?: ReactNode;
  badges?: ReactNode;
  actions?: ReactNode;
  titleId?: string;
  level?: Level;
  /** Replaces the initials avatar (e.g. a clinic or device mark). */
  avatar?: ReactNode;
}) {
  const Heading = level === 2 ? "h2" : "h3";
  return (
    <WbCard as="header" className={cn("min-h-16 flex-row flex-wrap items-center gap-3 px-panel py-3", className)} {...props}>
      {avatar ?? <Avatar name={name} className="size-10" />}
      <div className="grid min-w-[min(100%,10rem)] flex-1 gap-0.5">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <Heading id={titleId} className="min-w-0 text-foreground" translate="no">
            {name}
          </Heading>
          {badges}
        </div>
        {meta ? <p className="m-0 min-w-0 truncate text-paragraph-xs text-muted-foreground">{meta}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </WbCard>
  );
}
