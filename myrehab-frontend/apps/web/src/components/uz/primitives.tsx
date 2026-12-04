/**
 * UzCure workspace primitives.
 *
 * Kept separate from `components/ui/*`, which is on the legacy marketing palette
 * and is load-bearing for the public landing and doctor-preview routes. This kit
 * is built on the ported design tokens and is what the clinical workspace uses.
 */
import Link from "next/link";
import type { AnchorHTMLAttributes, ButtonHTMLAttributes, HTMLAttributes, ReactNode, Ref } from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

/* --------------------------------------------------------------- surfaces -- */

/** A panel is the workspace's one container: Align UI's card — white, a
 *  stroke-soft-200 hairline, 16px radius, the regular-xs resting shadow. */
export function Panel({ className, ...props }: HTMLAttributes<HTMLElement>) {
  /* data-panel: the test contract for a panel (check-e2e-selectors.mjs). */
  return <section className={cn("uz-surface min-w-0", className)} data-panel="" {...props} />;
}

/** Align UI widget header: optional inline icon, label-md title, a sub-600
 *  description, actions on the right, a hairline beneath. */
export function PanelHeader({
  title,
  description,
  action,
  icon,
  eyebrow,
  titleId,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  icon?: ReactNode;
  /** A small uppercase context line above the title. */
  eyebrow?: ReactNode;
  /** Id for the h2, so a region can be aria-labelledby its title. */
  titleId?: string;
  className?: string;
}) {
  return (
    <div data-panel-header="" className={cn("flex flex-wrap items-center justify-between gap-3 border-b border-line px-panel py-3.5", className)}>
      {/* The title keeps at least 14rem (or the full row): when an action
          would squeeze it on a phone, the action wraps onto its own line. */}
      <div className="flex min-w-[min(100%,14rem)] flex-1 items-center gap-3">
        {icon ? (
          <span
            aria-hidden="true"
            className="grid shrink-0 place-content-center text-muted-foreground [&_svg]:size-5"
          >
            {icon}
          </span>
        ) : null}
        <div className="min-w-0">
          {eyebrow ? <p className="mb-0.5 text-xs font-medium tracking-wide text-soft-foreground uppercase">{eyebrow}</p> : null}
          {/* Wraps between words, never truncates: Russian and Uzbek titles
              run 25-40% longer than English and lost their ends to an
              ellipsis on a phone. */}
          <h2 id={titleId} className="break-normal hyphens-none text-foreground">
            {title}
          </h2>
          {description ? <p className="mt-0.5 text-sm text-muted-foreground">{description}</p> : null}
        </div>
      </div>
      {action ? <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div> : null}
    </div>
  );
}

export function PanelBody({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("p-panel", className)} {...props} />;
}

/* ---------------------------------------------------------------- actions -- */

/* THE BUTTON FAMILY IS ALIGN UI'S (alignui button.tsx: variant × mode).
   Every variant moves colour, ring and shadow together in 200ms ease-out, and
   disables to Align UI's quiet ground (bg-weak-50, text-disabled-300, no ring)
   rather than a translucent copy of itself, so a disabled action never reads
   as a faded live one.

     primary    primary · filled   the one committing action on a surface
     outline    primary · stroke   a second action that is still primary-coloured
     lighter    primary · lighter  tertiary: tinted, gains a ring on hover
     secondary  neutral · stroke   the default: white, hairline ring, xs shadow
     ghost      neutral · ghost    toolbar and inline actions
     neutral    neutral · filled   a dark, emphatic action that is not "primary"
     danger     error   · filled   destructive
     danger-outline  error · stroke

   Focus keeps the workspace ring (the global :focus-visible outline below):
   2px of ground, then 2px of ring — the same geometry as Align UI's
   button-*-focus halo, drawn solid so it is visible on its own. */
const buttonVariants = cva(
  "relative inline-flex shrink-0 items-center justify-center gap-2 rounded-[10px] text-sm font-medium whitespace-nowrap ring-inset transition duration-200 ease-out disabled:pointer-events-none disabled:bg-weak disabled:text-disabled disabled:shadow-none disabled:ring-transparent active:translate-y-px aria-pressed:bg-primary-soft aria-pressed:text-primary-soft-foreground aria-pressed:ring-1 aria-pressed:ring-primary/40 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        primary: "bg-brand-solid text-on-brand shadow-brand hover:bg-primary-hover",
        outline: "bg-surface-1 text-primary ring-1 ring-primary hover:bg-primary-soft hover:ring-transparent",
        lighter: "bg-primary-soft text-primary-soft-foreground ring-1 ring-transparent hover:bg-surface-1 hover:ring-primary",
        secondary:
          "bg-surface-1 text-muted-foreground shadow-regular-xs ring-1 ring-line hover:bg-weak hover:text-foreground hover:shadow-none hover:ring-transparent",
        ghost: "bg-transparent text-muted-foreground hover:bg-weak hover:text-foreground",
        neutral: "bg-strong text-on-strong hover:bg-strong-hover",
        danger: "bg-danger-solid text-on-solid hover:bg-danger-solid-hover",
        "danger-outline": "bg-surface-1 text-danger ring-1 ring-danger hover:bg-danger-soft hover:ring-transparent",
      },
      size: {
        // Every visible control stays at or above the 40px target floor at every
        // breakpoint. 40px is UzCure's INTERNAL policy (route-sweep and
        // authenticated-target-size gates), stricter than WCAG 2.2 SC 2.5.8
        // Target Size (Minimum), Level AA: 24x24 CSS px with its listed
        // exceptions; and not SC 2.5.5 Target Size (Enhanced), Level AAA:
        // 44x44 CSS px, which md/icon (44px) meet and sm (40px) does not.
        // Passing the policy is not a claim about either criterion (FINAL
        // ledger F16 / A11Y-002). Shrinking these on wide screens is what
        // previously breached the floor. Align UI's own "medium" is 40px and
        // its "small" 36px; small is held at 40 here for the floor.
        md: "h-11 px-4",
        sm: "h-10 px-3 text-[0.8125rem]",
        icon: "size-11",
      },
    },
    defaultVariants: { variant: "secondary", size: "md" },
  },
);

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof buttonVariants> & { ref?: Ref<HTMLButtonElement> };

export function Button({ className, variant, size, type = "button", ...props }: ButtonProps) {
  return <button type={type} className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}

type LinkButtonProps = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href"> & { href: string } & VariantProps<typeof buttonVariants>;

/** A button-shaped Next link: in-app hrefs keep the configured base path (a
 *  plain anchor dropped it under /next-pilot builds); external hrefs pass through. */
export function LinkButton({ className, variant, size, href, ...props }: LinkButtonProps) {
  return <Link className={cn(buttonVariants({ variant, size }), "no-underline", className)} href={href} prefetch={false} {...props} />;
}

export { buttonVariants };

/* ----------------------------------------------------------------- status -- */

/* Align UI's status badge (status-badge.tsx, "light" variant): 24px, 6px
   radius, label-xs, tinted ground in the status' lighter step. `dot` adds the
   leading 6px status dot Align UI uses for a state rather than a category. */
const badgeVariants = cva(
  "inline-flex h-6 items-center gap-1.5 rounded-sm px-2 text-xs leading-none font-medium whitespace-nowrap",
  {
    variants: {
      tone: {
        neutral: "bg-surface-3 text-muted-foreground",
        brand: "bg-primary-soft text-primary-soft-foreground",
        success: "bg-success-soft text-success-soft-foreground",
        warning: "bg-warning-soft text-warning-soft-foreground",
        danger: "bg-danger-soft text-danger-soft-foreground",
        violet: "bg-caution-soft text-caution-soft-foreground",
        outline: "bg-surface-1 text-muted-foreground ring-1 ring-inset ring-line",
      },
      dot: {
        true: "before:size-1.5 before:shrink-0 before:rounded-full before:bg-current before:content-['']",
        false: "",
      },
    },
    defaultVariants: { tone: "neutral", dot: false },
  },
);

export function Badge({ className, tone, dot, ...props }: HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ tone, dot }), className)} {...props} />;
}

/**
 * How a cell says a value is absent.
 *
 * Four doctor screens printed the words "Not recorded" into table cells — the
 * patient list, Today's roster, the medication table and the chart. Repeated
 * down a column those words read as content: a screen of real clinical data
 * advertising its absences in the same weight as the data itself.
 *
 * An em dash is the table convention and is instantly legible as "nothing
 * here". The words stay for assistive technology, which cannot infer meaning
 * from a dash, so a screen-reader user loses nothing.
 */
export function Absent({ label }: { label: string }) {
  return (
    <span className="text-muted-foreground">
      <span aria-hidden="true">&#8212;</span>
      <span className="sr-only">{label}</span>
    </span>
  );
}

/* ---------------------------------------------------------------- identity -- */

/* Honorifics are not names. The backend returns display names as "Dr. Anvar
   Karimov", so taking the first and last word produced "DK" for a doctor and
   "DT" for Dr. Kamola Tursunova — every clinician's avatar started with the
   same D. Titles are dropped first, and only if something is left, so a record
   that holds nothing but a title still shows something rather than "?". */
const HONORIFICS = new Set(["dr", "dr.", "d-r", "prof", "prof.", "mr", "mr.", "mrs", "mrs.", "ms", "ms."]);

function initialsOf(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const named = words.filter((word) => !HONORIFICS.has(word.toLowerCase()));
  const parts = named.length ? named : words;
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function Avatar({ name, className }: { name: string; className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid size-9 shrink-0 place-content-center rounded-full bg-primary-soft text-xs font-semibold text-primary-soft-foreground",
        className,
      )}
    >
      {initialsOf(name)}
    </span>
  );
}

/* ------------------------------------------------------------------ metric -- */

/**
 * Metric tile — the headline number, its movement, and its shape. The delta
 * states its own direction in words for screen readers rather than relying on
 * the arrow glyph.
 */
/**
 * Metric tile in the UzCure card language: a tinted icon chip identifies the
 * measure, the value leads, its label sits under it, and a movement badge and
 * trend line appear only when the service actually returns them. The chip
 * colour is the measure's identity, which is what makes a row of tiles
 * scannable without reading a single label.
 */
export type TileTone = "brand" | "success" | "warning" | "danger" | "violet";

/* The measure's icon on a tinted 32px chip, coloured by the measure's
   identity — the same chip StatCard (ui/layout.tsx) draws, so a tile and a
   strip read as ONE KPI style: the chip colour makes a row scannable without
   reading a label. */
const tileChip: Record<TileTone, string> = {
  brand: "bg-primary-soft text-primary",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
  violet: "bg-caution-soft text-caution",
};

export function MetricTile({
  label,
  value,
  unit,
  icon,
  tone = "brand",
  delta,
  deltaTone = "neutral",
  chart,
  className,
  valueClassName,
  source,
}: {
  label: string;
  value: ReactNode;
  unit?: string;
  icon?: ReactNode;
  tone?: TileTone;
  delta?: { value: string; direction: "up" | "down" };
  deltaTone?: "neutral" | "good" | "bad";
  chart?: ReactNode;
  className?: string;
  valueClassName?: string;
  /**
   * The response field this figure was read from, dotted from the root of the
   * body (`summary.total`, `recent_compliance.rate`), or the endpoint plus
   * `.length` where the figure counts the rows that arrived
   * (`nurse-visits.length`). It is emitted as `data-uz-source` and the
   * community-care barrier refuses a figure whose named field is in no
   * response the page received. A figure with no source is a figure nobody
   * can trace, which is the defect this product spent months removing from
   * the server.
   */
  source?: string;
}) {
  const deltaClass =
    deltaTone === "good"
      ? "bg-success-soft text-success-soft-foreground"
      : deltaTone === "bad"
        ? "bg-danger-soft text-danger-soft-foreground"
        : "bg-surface-3 text-muted-foreground";
  return (
    <div className={cn("uz-surface uz-kpi flex min-w-0 flex-col gap-4 p-panel", className)} data-uz-metric-tile="">
      {/* Align UI widget grammar: identity row (icon disc, label, movement),
          then the figure. The label now precedes the value in reading order
          too, so a screen reader hears what is measured before the number. */}
      <div className="flex min-w-0 items-start gap-2.5">
        {icon ? (
          <span
            aria-hidden="true"
            className={cn("grid size-8 shrink-0 place-content-center rounded-sm [&_svg]:size-4.5", tileChip[tone])}
          >
            {icon}
          </span>
        ) : null}
        {/* SR-DESIGN-PRIMITIVES: a KPI label must wrap, never truncate with an
            ellipsis — a translated label (Russian and Uzbek run longer than
            English) silently lost words on every tile that used this
            primitive.

            It wraps BETWEEN words only. `break-words` was the licence to split
            one in half, and it is the same licence the metric-strip grammar
            deleted from `.dashboard-session-summary` — measured in Chrome it
            was live on every tile of the nurse's overview, the nurse's day and
            the caregiver's day ("Assigned patients", "Flagged vitals"). The
            tile is a grid child with min-w-0 and the strip tokens set the
            minimum inline size, so wrapping between words is always possible. */}
        <p
          data-uz-metric-label
          className={cn("min-w-0 flex-1 text-label-sm break-normal hyphens-none text-foreground", icon && "self-center")}
        >
          {label}
        </p>
        {delta ? (
          <span className={cn("inline-flex h-6 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium", deltaClass)}>
            <span aria-hidden="true">{delta.direction === "up" ? "↗" : "↘"}</span>
            <span className="tabular">{delta.value}</span>
            <span className="sr-only">{delta.direction === "up" ? "increase" : "decrease"}</span>
          </span>
        ) : null}
      </div>

      {/* MANDATE §5. `text-kpi` carries size, line height, weight and
          tracking together, because the scale is bound in @theme. It is still
          a Tailwind size utility, so a caller's `valueClassName` override
          (patient Today renders a short phrase here, not a figure) still wins
          through tailwind-merge. */}
      <p
        className={cn("uz-kpi-value tabular mt-auto break-normal hyphens-none text-kpi text-foreground", valueClassName)}
        data-uz-metric-value=""
        data-uz-source={source}
      >
        {value}
        {unit ? <span className="ml-1 text-base font-medium text-muted-foreground">{unit}</span> : null}
      </p>

      {chart ? <div className="-mx-1 -mb-1">{chart}</div> : null}
    </div>
  );
}

/** Inline navigational action. Uses the same 40px target floor as Button, since
 *  the target-size rule applies to links as much as to controls. */
export function ActionLink({ className, ...props }: AnchorHTMLAttributes<HTMLAnchorElement>) {
  return (
    <a
      className={cn(
        "inline-flex min-h-10 items-center gap-1 text-sm font-medium text-primary no-underline hover:underline",
        className,
      )}
      {...props}
    />
  );
}
