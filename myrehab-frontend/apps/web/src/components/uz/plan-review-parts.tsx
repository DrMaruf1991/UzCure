"use client";

/**
 * The generated-plan review screen's parts ("step 3"), drawn in the Align UI
 * language the composer's three screens share (composer-shell.tsx, align.tsx).
 *
 * The information architecture is the owner's reference: the verdict as a lead
 * row, the plan's figures and phase timeline at the head of the panel, the
 * sections one under the other with a hairline between them (never floating
 * cards), each with a chevron toggle, a Remix icon, its title, a count and its
 * edit tools, a section index with scroll-spy and a decision bar at the panel's
 * foot.
 *
 * Everything here is presentation: every value comes from the plan record
 * through PlanWorkspace, and a part never computes a clinical value.
 *
 * MEASURED ROOTS THIS FILE OWNS (visual critique 2026-09-29, 20 captures):
 *   R3  a section title with `flex-1 basis-0` was crushed by its toolbar —
 *       Cyrillic titles wrapped to three lines inside ~90px. The title now
 *       keeps a 20rem basis, the tools sit at the row's end and wrap under it
 *       as a whole, and the count is outside the heading so an accessible
 *       name is never "What the case states22".
 *   R4  the verdict was one tile among six and broke mid-word. It is a lead
 *       row (VerdictLead) with its reason; the figures are a balanced grid.
 *   R6  an empty section either sprawled (five ghost rows) or vanished. It is
 *       one primitive (EmptySection): one line saying "none recorded", one
 *       action.
 *   R7  the scroll-spy measured against the window while the plan scrolled in
 *       a pane, and the rail never scrolled its current item into view. Both
 *       are rooted at the pane now (useScrollSpy, SectionNav).
 *   R11 a collapsed body was mounted in full (20 sections at once). A body
 *       mounts on first open (never before); print opens everything first
 *       (PlanWorkspace's beforeprint hook). content-visibility:auto was tried
 *       and withdrawn: its placeholder box resized after scrollIntoView, which
 *       moved the pane under the reader (and under the capture's screenshots).
 */
import { useEffect, useRef, type HTMLAttributes, type ReactNode } from "react";

import { RiIcon } from "@/components/uz/align";
import { cn } from "@/lib/utils";
import { sectionAtReadingLine } from "@/lib/plan-review-navigation";

/* STICKY GEOMETRY. The plan's pane (.rehab-workflow) is the one vertical
   scroller; the identity strip is sticky at its top (--plan-strip-h, 56px) and
   sections keep a scroll margin under it. */
export const SECTION_SCROLL_MARGIN = "scroll-mt-[calc(var(--plan-strip-h,3.5rem)+0.75rem)]";

/** The nearest ancestor that scrolls vertically, else null (the window scrolls). */
export function scrollPaneOf(node: Element | null): HTMLElement | null {
  let current = node?.parentElement ?? null;
  while (current && current !== document.body) {
    const overflow = getComputedStyle(current).overflowY;
    if ((overflow === "auto" || overflow === "scroll") && current.scrollHeight > current.clientHeight) return current;
    current = current.parentElement;
  }
  return null;
}

/** Rendered: laid out and not hidden by a closed disclosure or display:none. */
function isRendered(node: HTMLElement): boolean {
  return typeof node.checkVisibility === "function" ? node.checkVisibility() : node.getClientRects().length > 0;
}

/* WHICH PART IS BEING READ — decided from where every observed element IS in
   the PANE, not the window. The rule: the current element is the rendered one
   whose top most recently passed the ANCHOR line — the pane top plus the
   anchor's own scroll margin, with a few pixels of tolerance — wherever it sits
   in the list of ids (sectionAtReadingLine); at the end of the pane the last
   rendered element is current. A line 40 % down the pane (Astra S-1) could never
   mark a section shorter than that as current at its own anchor: the next
   section had already passed the line. The observer and the pane's own scroll
   events only say WHEN to look; the reads are batched into one animation frame
   so a scroll never forces layout twice. */
const ANCHOR_TOLERANCE = 6;
export function useScrollSpy(ids: readonly string[], onChange: (index: number) => void) {
  const key = ids.join("|");
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const nodes = key.split("|").map((id) => (id ? document.getElementById(id) : null)).filter((n): n is HTMLElement => !!n);
    if (!nodes.length) return;
    const pane = scrollPaneOf(nodes[0]);
    let frame = 0;
    const decide = () => {
      frame = 0;
      const top = pane ? pane.getBoundingClientRect().top : 0;
      /* Where an anchor lands: the pane's scroll padding plus the element's scroll
         margin under the pane's top edge (both keep it clear of the sticky strip). */
      const padding = parseFloat(getComputedStyle(pane ?? document.documentElement).scrollPaddingTop) || 0;
      const margin = parseFloat(getComputedStyle(nodes[0]).scrollMarginTop) || 0;
      const line = top + padding + margin + ANCHOR_TOLERANCE;
      /* By geometry, not by the order of `ids` (lib/plan-review-navigation). An
         element that is not rendered (a closed disclosure keeps a stale box)
         takes no part. */
      const tops = nodes.map((node) => (isRendered(node) ? node.getBoundingClientRect().top : null));
      const atEnd = pane
        ? pane.scrollTop + pane.clientHeight >= pane.scrollHeight - ANCHOR_TOLERANCE
        : window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - ANCHOR_TOLERANCE;
      let last = -1;
      tops.forEach((value, index) => { if (value !== null) last = index; });
      onChange(atEnd && last >= 0 ? last : sectionAtReadingLine(tops, line));
    };
    const schedule = () => {
      if (!frame) frame = window.requestAnimationFrame(decide);
    };
    const observer = new IntersectionObserver(schedule, { root: pane, rootMargin: `-${ANCHOR_TOLERANCE}px 0px 0px 0px`, threshold: [0, 1] });
    nodes.forEach((node) => observer.observe(node));
    /* Scroll does not bubble; a capture listener on the document hears the pane,
       the window and any inner scroller alike, so a jump that moves no element
       across the observer's edge still re-decides. */
    document.addEventListener("scroll", schedule, { capture: true, passive: true });
    schedule();
    return () => {
      observer.disconnect();
      document.removeEventListener("scroll", schedule, { capture: true } as EventListenerOptions);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [key, onChange]);
}

/* ------------------------------------------------------------- section -- */

/**
 * One section of the plan. The chevron, icon and title are the toggle (a real
 * button with aria-expanded); the count and the section's edit tools share the
 * row; badges take their own line under the title. The body is mounted only
 * while the section is open; print opens every section first.
 */
export function PlanSection({
  id,
  icon,
  title,
  count,
  countLabel,
  badges,
  open,
  onToggle,
  tools,
  tone,
  children,
  className,
  level = 2,
}: {
  id: string;
  icon: string;
  title: string;
  count?: ReactNode;
  /** What the count counts, for assistive technology ("22 case facts"). */
  countLabel?: string;
  badges?: ReactNode;
  open: boolean;
  onToggle?: (next: boolean) => void;
  tools?: ReactNode;
  tone?: "danger";
  children: ReactNode;
  className?: string;
  level?: 2 | 3;
}) {
  const danger = tone === "danger";
  const Heading = level === 3 ? "h3" : "h2";
  // Disclosure controls visibility, never clinical document completeness.
  const heading = (
    <>
      <RiIcon className={cn("text-xl", danger ? "text-danger" : "text-primary")} name={icon} />
      <span className="min-w-0 text-label-md text-foreground hyphens-none" id={`${id}-title`}>
        {title}
      </span>
    </>
  );
  return (
    <section aria-labelledby={`${id}-title`} className={cn(SECTION_SCROLL_MARGIN, "grid min-w-0 gap-y-2 outline-none", className)} data-open={open ? "true" : "false"} data-plan-section={id} id={id}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-section-head={id}>
        <Heading className="m-0 flex min-w-0 flex-[1_1_20rem] items-center gap-x-2">
          {onToggle ? (
            <button
              aria-controls={`${id}-body`}
              aria-expanded={open}
              className="-ml-2 flex min-h-10 min-w-0 items-center gap-2 rounded-[10px] py-1.5 pr-2.5 pl-1.5 text-left transition-colors duration-200 hover:bg-weak"
              data-section-toggle={id}
              onClick={() => onToggle(!open)}
              type="button"
            >
              <RiIcon className={cn("text-xl text-soft-foreground transition-transform duration-200 motion-reduce:transition-none", !open && "-rotate-90")} name="arrow-down-s-line" />
              {heading}
            </button>
          ) : (
            <span className="flex min-h-10 min-w-0 items-center gap-2">{heading}</span>
          )}
        </Heading>
        {count ? (
          <span className="inline-flex min-h-6 items-center rounded-md bg-surface-1 px-2 text-label-xs text-muted-foreground tabular-nums ring-1 ring-line ring-inset" data-section-count={id}>
            {countLabel ? <span className="sr-only">{countLabel}: </span> : null}
            {count}
          </span>
        ) : null}
        {tools ? (
          <div className="ml-auto flex flex-wrap items-center gap-2" data-section-toolbar={id}>
            {tools}
          </div>
        ) : null}
      </div>
      {badges ? (
        <div className="flex flex-wrap items-center gap-2 pl-9" data-section-badges={id}>
          {badges}
        </div>
      ) : null}
      {/* A CLOSED BODY IS NOT MOUNTED (UI-R4, 2026-10-11: 85% of the review
          page was mounted but hidden). Print opens every section first
          (PlanWorkspace's beforeprint, flushed). */}
      <div
        className={cn("min-w-0 gap-5 pt-2", open ? "grid" : "hidden")}
        data-section-body={id}
        id={`${id}-body`}
      >
        {open ? children : null}
      </div>
    </section>
  );
}

/* ------------------------------------------------------- empty section -- */

/** An empty section is one line that says so, and the one thing to do about it. */
export function EmptySection({ id, icon, text, action, ...props }: { id: string; icon?: string; text: string; action?: ReactNode } & Omit<HTMLAttributes<HTMLDivElement>, "id">) {
  return (
    <div className="flex min-h-12 flex-wrap items-center gap-x-3 gap-y-2 rounded-[10px] bg-weak/60 px-4 py-2.5" data-section-empty={id} {...props}>
      <RiIcon className="text-lg text-soft-foreground" name={icon ?? "inbox-line"} />
      <span className="min-w-[12rem] flex-1 text-paragraph-sm text-muted-foreground">{text}</span>
      {action ? <span className="flex flex-wrap items-center gap-2">{action}</span> : null}
    </div>
  );
}

/* ------------------------------------------------------------ callouts -- */

const CALLOUT_BORDER = {
  primary: "border-primary",
  success: "border-success",
  warning: "border-warning",
  danger: "border-danger",
  neutral: "border-line-strong",
} as const;
/* Small text never wears the base status hue: text-warning (4.02:1) and
   text-success (4.27:1) fail AA at label size; the soft-foreground steps
   (warning 36%, success 24%) are the text tokens (a11y audit 2026-09-29). */
const CALLOUT_LABEL = {
  primary: "text-primary",
  success: "text-success-soft-foreground",
  warning: "text-warning-soft-foreground",
  danger: "text-danger",
  neutral: "text-muted-foreground",
} as const;

export type CalloutTone = keyof typeof CALLOUT_BORDER;

/** A statement with a 3px coloured left border on the weak ground. */
export function Callout({
  tone = "neutral",
  label,
  children,
  className,
  ...props
}: { tone?: CalloutTone; label?: ReactNode; children: ReactNode; className?: string } & Omit<HTMLAttributes<HTMLDivElement>, "children">) {
  return (
    <div className={cn("grid min-w-0 gap-0.5 rounded-[10px] border-l-[3px] bg-weak/60 px-3.5 py-2.5", CALLOUT_BORDER[tone], className)} {...props}>
      {label ? <p className={cn("m-0 text-label-sm", CALLOUT_LABEL[tone])}>{label}</p> : null}
      <div className="min-w-0 text-paragraph-sm text-foreground">{children}</div>
    </div>
  );
}

/* --------------------------------------------------------- verdict lead -- */

const LEAD_BORDER = { success: "border-success", warning: "border-warning", danger: "border-danger" } as const;
const LEAD_TEXT = { success: "text-success-soft-foreground", warning: "text-warning-soft-foreground", danger: "text-danger" } as const;
const LEAD_ICON = { success: "text-success", warning: "text-warning", danger: "text-danger" } as const;

/**
 * The verdict as the first thing read: the word, never broken, the reason
 * beside it, and the plan's state on the right. It replaces the verdict tile.
 */
export function VerdictLead({
  status,
  icon,
  label,
  verdict,
  reason,
  aside,
}: {
  status: "success" | "warning" | "danger";
  icon: string;
  /** "Verdict". */
  label: string;
  /** The verdict word ("With caution"). */
  verdict: string;
  /** Why, in one sentence, or nothing. */
  reason?: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <div className={cn("flex flex-wrap items-center gap-x-4 gap-y-2 rounded-[10px] border-l-[3px] bg-weak/60 py-3 pr-4 pl-3.5", LEAD_BORDER[status])} data-plan-verdict={status}>
      <RiIcon className={cn("text-2xl", LEAD_ICON[status])} name={icon} />
      <p className="m-0 flex min-w-0 items-baseline gap-x-2">
        <span className="text-label-xs text-muted-foreground uppercase">{label}</span>
        <strong className={cn("text-label-lg whitespace-nowrap", LEAD_TEXT[status])} data-plan-tile="verdict">
          {verdict}
        </strong>
      </p>
      {reason ? <p className="m-0 min-w-[16rem] flex-1 text-paragraph-sm text-muted-foreground [overflow-wrap:normal]">{reason}</p> : null}
      {aside ? <div className="ml-auto flex flex-wrap items-center gap-2">{aside}</div> : null}
    </div>
  );
}

/* --------------------------------------------------------- stat strip -- */

export type Stat = { id: string; label: string; value: ReactNode };

/** The plan's figures as ONE bordered strip, hairlines between the stats, a
    balanced grid so no figure is orphaned on a row of its own. */
/**
 * The plan's numbers on the verdict's own line: one glance, not a band of
 * three near-empty 6.5rem tiles under a separate verdict band (the first
 * 1366x768 screen held no clinical content, staging 30 Sep 2026). Same
 * data-plan-tiles / data-plan-tile hooks as the strip it replaces.
 */
export function StatInline({ stats }: { stats: Stat[] }) {
  if (!stats.length) return null;
  return (
    <dl className="m-0 flex flex-wrap items-baseline gap-x-5 gap-y-1" data-plan-tiles="">
      {stats.map((stat) => (
        <div className="flex min-w-0 items-baseline gap-1.5" data-plan-tile={stat.id} key={stat.id}>
          <dt className="text-paragraph-xs text-muted-foreground">{stat.label}</dt>
          <dd className="m-0 text-label-md text-foreground tabular-nums">{stat.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/* ------------------------------------------------------------ timeline -- */

/* A sequential ramp of the brand colour, mixed toward the panel's surface so
   it reads first-to-last in either theme: one hue, four real colours, the
   deepest reused past the fourth phase. */
const PHASE_STEP_BG = [
  "bg-[color-mix(in_oklab,var(--color-primary)_50%,var(--color-surface-1))]",
  "bg-[color-mix(in_oklab,var(--color-primary)_68%,var(--color-surface-1))]",
  "bg-[color-mix(in_oklab,var(--color-primary)_85%,var(--color-surface-1))]",
  "bg-primary",
] as const;
export const phaseStepClass = (index: number) => PHASE_STEP_BG[Math.min(index, PHASE_STEP_BG.length - 1)];

export type TimelinePhase = { name: ReactNode; label: string; span: number; weeks: string; count: string; exercises: number };

/**
 * The phase plan: one segment per phase, its width the phase's weeks, the
 * number of exercises above it, the week axis under it and a legend. Each
 * segment and legend entry is a way into its phase.
 */
export function PhaseTimeline({
  title,
  note,
  phases,
  axisStart,
  axisEnd,
  active,
  onSelect,
  segmentLabel,
}: {
  title: string;
  note: string;
  phases: TimelinePhase[];
  axisStart: string;
  axisEnd: string;
  active: number;
  onSelect: (index: number) => void;
  segmentLabel: (phase: TimelinePhase) => string;
}) {
  if (!phases.length) return null;
  return (
    <figure className="plan-phase-navigation" data-plan-timeline="">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-label-sm text-foreground">{title}</span>
        <span className="text-paragraph-xs text-muted-foreground">{axisStart} · {axisEnd}</span>
        <span className="sr-only">{note}</span>
      </figcaption>
      <ol className="plan-phase-options">
        {phases.map((phase, index) => (
          <li key={index}>
            <button
              aria-current={active === index ? "step" : undefined}
              aria-label={segmentLabel(phase)}
              className="plan-phase-option"
              data-phase-segment={index}
              onClick={() => onSelect(index)}
              type="button"
            >
              <span className="plan-phase-number" aria-hidden="true">{index + 1}</span>
              <span className="grid min-w-0 gap-0.5">
                <span className="text-label-sm">{phase.name}</span>
                <span className="text-paragraph-xs text-muted-foreground">{[phase.weeks, phase.count].filter(Boolean).join(" · ")}</span>
              </span>
            </button>
          </li>
        ))}
      </ol>
    </figure>
  );
}

/* --------------------------------------------------------- section nav -- */

export type NavItem = { id: string; label: string; icon: string; count?: string; tone?: "danger" };

/**
 * The section index. In the rail (xl) an Align list of compact rows on the
 * weak ground, the row in view lifted onto white like the stepper's active
 * step and kept in view; below xl a horizontally scrolling chip bar at the top
 * of the panel. The section in view is marked (aria-current), and a click
 * opens the section and moves to it.
 */
export function SectionNav({
  items,
  active,
  onSelect,
  title,
  label,
  variant,
  aside,
}: {
  items: NavItem[];
  active: string;
  onSelect: (id: string) => void;
  title: string;
  label: string;
  variant: "rail" | "chips";
  /** One line beside the title (the review's progress). */
  aside?: ReactNode;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  /* Keep the current item in view in its own scroller, without moving the page. */
  useEffect(() => {
    const bar = scroller.current;
    const current = bar?.querySelector<HTMLElement>('[aria-current="true"]');
    if (!bar || !current) return;
    if (variant === "chips") {
      if (!bar.clientWidth) return;
      const left = current.offsetLeft - bar.offsetLeft;
      if (left < bar.scrollLeft || left + current.offsetWidth > bar.scrollLeft + bar.clientWidth) bar.scrollTo({ left: Math.max(0, left - 16), behavior: "auto" });
      return;
    }
    // Below xl the rail follows the plan in the workflow's document. It
    // has no independent scroll area: keeping its selected item visible
    // there would drag the doctor's plan to the bottom on every spy update.
    const pane = current.closest<HTMLElement>("[data-composer-rail]");
    if (!pane || !["auto", "scroll"].includes(getComputedStyle(pane).overflowY) || pane.scrollHeight <= pane.clientHeight) return;
    const box = current.getBoundingClientRect();
    const frame = pane.getBoundingClientRect();
    const offset = box.top < frame.top ? box.top - frame.top : box.bottom > frame.bottom ? box.bottom - frame.bottom : 0;
    if (offset) pane.scrollBy({ top: offset, behavior: "auto" });
  }, [active, variant]);
  if (variant === "chips") {
    return (
      <nav aria-label={label} className="min-w-0 [overflow-anchor:none]" data-plan-nav-strip="chips">
        <div className="flex gap-1.5 overflow-x-auto [scrollbar-width:none]" ref={scroller}>
          {items.map((item) => (
            <button
              aria-current={active === item.id ? "true" : undefined}
              className={cn(
                "inline-flex min-h-10 shrink-0 items-center gap-1.5 rounded-[10px] px-3 text-label-sm whitespace-nowrap ring-1 ring-inset transition-colors duration-200",
                active === item.id ? "bg-surface-1 text-foreground shadow-regular-xs ring-line" : "bg-weak text-muted-foreground ring-transparent hover:text-foreground",
              )}
              data-plan-nav={item.id}
              key={item.id}
              onClick={() => onSelect(item.id)}
              type="button"
            >
              <RiIcon className={cn("text-base", item.tone === "danger" ? "text-danger" : active === item.id ? "text-primary" : "text-soft-foreground")} name={item.icon} />
              {item.label}
              {item.count ? <span className="text-paragraph-xs text-muted-foreground tabular-nums">{item.count}</span> : null}
            </button>
          ))}
        </div>
      </nav>
    );
  }
  return (
    <nav aria-label={label} className="grid gap-1.5 [overflow-anchor:none]" data-plan-nav-strip="rail">
      <div className="flex items-baseline justify-between gap-2 px-2">
        <p className="m-0 text-label-sm text-foreground">{title}</p>
        {aside}
      </div>
      <div className="grid gap-px rounded-[10px] bg-weak p-1" ref={scroller}>
        {items.map((item) => (
          <button
            aria-current={active === item.id ? "true" : undefined}
            className={cn(
              "flex min-h-10 w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-paragraph-sm leading-tight transition-colors duration-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
              active === item.id ? "bg-surface-1 text-foreground shadow-regular-xs ring-1 ring-line ring-inset" : "text-muted-foreground hover:text-foreground",
            )}
            data-plan-nav={item.id}
            key={item.id}
            onClick={() => onSelect(item.id)}
            type="button"
          >
            <RiIcon className={cn("text-base", item.tone === "danger" ? "text-danger" : active === item.id ? "text-primary" : "text-soft-foreground")} name={item.icon} />
            <span className={cn("min-w-0 flex-1 [overflow-wrap:anywhere]", active === item.id && "text-label-sm")}>{item.label}</span>
            {item.count ? <span className="shrink-0 text-paragraph-xs text-muted-foreground tabular-nums">{item.count}</span> : null}
          </button>
        ))}
      </div>
    </nav>
  );
}

/* ------------------------------------------------------- dose day chart -- */

export type HourCount = { minutes: number; label: string; count: number };

/**
 * Doses across the day: a 24-hour axis with a stem and a count at every
 * scheduled time. HTML rather than a scaled SVG, so its words stay 12px at
 * every width; the numbers are the schedule's own.
 */
export function DoseDayChart({ points, label, peakMinutes }: { points: HourCount[]; label: string; peakMinutes: number | null }) {
  const max = Math.max(1, ...points.map((point) => point.count));
  const left = (minutes: number) => `${(minutes / 1440) * 100}%`;
  return (
    <div aria-label={label} className="relative h-40 select-none" data-dose-chart="" role="img">
      <div aria-hidden="true" className="absolute inset-x-0 top-0 bottom-10">
        {[0, 6, 12, 18, 24].map((hour) => (
          <span className="absolute inset-y-0 w-px bg-line" key={hour} style={{ left: left(hour * 60) }} />
        ))}
        <span className="absolute inset-x-0 bottom-0 h-px bg-line-strong" />
        {points.map((point) => {
          const peak = point.minutes === peakMinutes && points.length > 1;
          const height = `${14 + (point.count / max) * 70}%`;
          return (
            <span className="absolute bottom-0 flex -translate-x-1/2 flex-col items-center" key={point.minutes} style={{ left: left(point.minutes), height }}>
              <span className="text-label-sm text-foreground tabular-nums">{point.count}</span>
              <span className={cn("size-2 shrink-0 rounded-full", peak ? "bg-warning" : "bg-primary")} />
              <span className={cn("w-0.5 flex-1", peak ? "bg-warning" : "bg-primary")} />
            </span>
          );
        })}
      </div>
      <div aria-hidden="true" className="absolute inset-x-0 bottom-5 hidden h-5 sm:block">
        {points.map((point) => (
          <span className="absolute -translate-x-1/2 text-paragraph-xs text-muted-foreground tabular-nums" key={point.minutes} style={{ left: left(point.minutes) }}>
            {point.label}
          </span>
        ))}
      </div>
      <div aria-hidden="true" className="absolute inset-x-0 bottom-0 flex justify-between text-paragraph-xs text-muted-foreground tabular-nums">
        {["00:00", "06:00", "12:00", "18:00", "24:00"].map((tick) => (
          <span key={tick}>{tick}</span>
        ))}
      </div>
    </div>
  );
}
