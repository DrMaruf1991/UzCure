/**
 * Align UI patterns the plan composer is drawn with, on the workspace tokens.
 *
 * These follow Align UI's own components (alignui.com code library) rather
 * than the generic card grammar: the vertical stepper, the fancy button, the
 * progress circle, the settings-style section row, stroke status badges and
 * tags, the dashed file-upload area, the divider. Icons are Remix Icon, the
 * set Align UI ships with (loaded once in globals.css as the `ri-*` font).
 *
 * Token map (Align UI → workspace): bg-white-0 → surface-1, bg-weak-50 →
 * weak, stroke-soft-200 → line, stroke-sub-300 → line-strong, text-strong-950
 * → foreground, text-sub-600 → muted-foreground, text-soft-400 →
 * soft-foreground, primary-base → primary. Radius stays within the owner's
 * 12px ceiling: 10px controls, 12px surfaces.
 */
import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode, Ref } from "react";

import { cn } from "@/lib/utils";

/* ------------------------------------------------------------------ icon -- */

/** A Remix Icon glyph (`ri-…-line` / `-fill`), decorative unless labelled. */
export function RiIcon({ name, className, label }: { name: string; className?: string; label?: string }) {
  return (
    <i
      aria-hidden={label ? undefined : true}
      aria-label={label}
      data-icon={name}
      className={cn(`ri-${name} inline-flex shrink-0 items-center justify-center leading-none`, className)}
      role={label ? "img" : undefined}
    />
  );
}

/* ---------------------------------------------------------- fancy button -- */

/**
 * Align UI FancyButton: a filled button with a light top gradient, a 1px
 * darker ring and an inner top highlight — the committing action of a flow.
 */
export function FancyButton({
  className,
  tone = "primary",
  size = "md",
  type = "button",
  ref,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { tone?: "primary" | "neutral" | "danger"; size?: "md" | "lg"; ref?: Ref<HTMLButtonElement> }) {
  return (
    <button
      ref={ref}
      type={type}
      className={cn(
        "group/fancy relative isolate inline-flex shrink-0 items-center justify-center gap-2 overflow-hidden rounded-[10px] px-4 text-label-sm font-medium whitespace-nowrap text-on-brand transition duration-200 ease-out outline-none",
        "before:pointer-events-none before:absolute before:inset-0 before:-z-10 before:rounded-[inherit] before:bg-linear-to-b before:from-white/16 before:to-transparent before:transition-opacity before:duration-200 hover:before:opacity-60",
        "after:pointer-events-none after:absolute after:inset-0 after:rounded-[inherit] after:shadow-[inset_0_1px_0_0_rgb(255_255_255/0.18)]",
        "focus-visible:shadow-focus-primary disabled:pointer-events-none disabled:bg-weak! disabled:text-disabled! disabled:shadow-none! disabled:before:hidden disabled:after:hidden",
        size === "lg" ? "h-11" : "h-10",
        tone === "primary" && "bg-primary shadow-[0_0_0_1px_hsl(var(--uz-primary)),0_1px_2px_0_hsl(var(--uz-primary)/0.48)] hover:bg-primary-hover",
        tone === "neutral" && "bg-strong text-on-strong shadow-[0_0_0_1px_hsl(var(--uz-strong)),0_1px_2px_0_hsl(var(--uz-shadow-ink)/0.4)]",
        tone === "danger" && "bg-danger-solid text-on-solid shadow-[0_0_0_1px_hsl(var(--uz-danger)),0_1px_2px_0_hsl(var(--uz-danger)/0.4)]",
        className,
      )}
      {...props}
    />
  );
}

/* ------------------------------------------------------- vertical stepper -- */

export type StepState = "completed" | "active" | "default";

/**
 * Align UI VerticalStepper: stacked 40px items on a weak ground; the active
 * one is lifted onto white with the xs shadow and ends in an arrow, a
 * completed one carries a green check. Orientation only — never a control
 * that starts or skips work.
 */
export function VerticalStepper({ label, steps, className }: { label: string; steps: ReadonlyArray<{ id: string; title: ReactNode; description?: ReactNode; state: StepState }>; className?: string }) {
  return (
    <nav aria-label={label} className={className}>
      <ol className="m-0 grid list-none gap-1.5 p-0">
        {steps.map((step, index) => (
          <li
            aria-current={step.state === "active" ? "step" : undefined}
            className={cn(
              "flex min-h-10 items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-paragraph-sm transition-colors duration-200",
              step.state === "active" ? "bg-surface-1 text-foreground shadow-regular-xs ring-1 ring-line ring-inset" : "text-muted-foreground",
            )}
            data-step={step.id}
            key={step.id}
          >
            <span
              aria-hidden="true"
              className={cn(
                "grid size-5 shrink-0 place-content-center rounded-full text-[0.6875rem] leading-none font-semibold tabular-nums",
                step.state === "completed" && "bg-success-solid text-on-solid",
                step.state === "active" && "bg-primary text-on-brand",
                step.state === "default" && "bg-surface-1 text-muted-foreground ring-1 ring-line ring-inset",
              )}
            >
              {step.state === "completed" ? <RiIcon className="text-xs" name="check-line" /> : index + 1}
            </span>
            <span className="grid min-w-0 flex-1 gap-0.5">
              <span className={cn("truncate", step.state === "active" ? "text-label-sm" : "")}>{step.title}</span>
              {step.description ? <span className="line-clamp-2 text-paragraph-xs text-soft-foreground">{step.description}</span> : null}
            </span>
            {step.state === "active" ? <RiIcon className="text-lg text-soft-foreground" name="arrow-right-s-line" /> : null}
          </li>
        ))}
      </ol>
    </nav>
  );
}

/* -------------------------------------------------------- progress circle -- */

/** Align UI ProgressCircle: a track ring and a value arc, the value inside. */
export function ProgressCircle({ value, max, size = 40, tone = "primary", children, className }: { value: number; max: number; size?: number; tone?: "primary" | "success" | "warning" | "danger"; children?: ReactNode; className?: string }) {
  const stroke = Math.max(3, Math.round(size / 11));
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const fraction = max > 0 ? Math.min(1, Math.max(0, value / max)) : 0;
  return (
    <span className={cn("relative inline-grid shrink-0 place-content-center", className)} style={{ width: size, height: size }}>
      <svg aria-hidden="true" className="absolute inset-0 -rotate-90" height={size} viewBox={`0 0 ${size} ${size}`} width={size}>
        <circle className="stroke-weak" cx={size / 2} cy={size / 2} fill="none" r={radius} strokeWidth={stroke} />
        <circle
          className={cn(
            "transition-[stroke-dashoffset] duration-500 ease-out",
            tone === "primary" && "stroke-primary",
            tone === "success" && "stroke-success-solid",
            tone === "warning" && "stroke-warning-solid",
            tone === "danger" && "stroke-danger-solid",
          )}
          cx={size / 2}
          cy={size / 2}
          fill="none"
          r={radius}
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - fraction)}
          strokeLinecap="round"
          strokeWidth={stroke}
        />
      </svg>
      <span className="relative text-label-xs text-foreground tabular-nums">{children}</span>
    </span>
  );
}

/* ------------------------------------------------------------ section row -- */

/**
 * Align UI's settings section: the title and its description on the left
 * third, the controls on the right; one column on narrow screens. Sections
 * are separated by a hairline, never boxed as separate cards.
 */
export function SectionRow({
  title,
  titleId,
  description,
  aside,
  children,
  className,
  ...props
}: Omit<HTMLAttributes<HTMLElement>, "title"> & { title: ReactNode; titleId?: string; description?: ReactNode; aside?: ReactNode }) {
  return (
    <section
      aria-labelledby={titleId}
      className={cn("grid gap-x-8 gap-y-4 py-6 first:pt-0 last:pb-0 @2xl:grid-cols-[minmax(0,15rem)_minmax(0,1fr)]", className)}
      {...props}
    >
      <div className="grid content-start gap-1">
        <h3 className="text-label-md text-foreground" id={titleId}>
          {title}
        </h3>
        {description ? <p className="m-0 text-paragraph-sm text-muted-foreground">{description}</p> : null}
        {aside}
      </div>
      <div className="grid min-w-0 content-start gap-4">{children}</div>
    </section>
  );
}

/* ------------------------------------------------------- badges and tags -- */

/**
 * Align UI StatusBadge, stroke variant: white ground, hairline ring, the
 * status carried by a coloured icon or dot while the text stays neutral.
 */
export function StatusBadge({
  status = "neutral",
  icon,
  children,
  className,
  ...props
}: HTMLAttributes<HTMLSpanElement> & { status?: "neutral" | "success" | "warning" | "danger" | "information"; icon?: string }) {
  const tone = {
    neutral: "text-soft-foreground",
    success: "text-success",
    warning: "text-warning",
    danger: "text-danger",
    information: "text-primary",
  }[status];
  return (
    <span
      className={cn("inline-flex min-h-6 items-center gap-1 rounded-md bg-surface-1 py-0.5 pr-2 pl-1 text-label-xs text-muted-foreground ring-1 ring-line ring-inset", !icon && "pl-2", className)}
      {...props}
    >
      {icon ? <RiIcon className={cn("text-base", tone)} name={icon} /> : <span aria-hidden="true" className={cn("mr-0.5 size-1.5 rounded-full bg-current", tone)} />}
      {children}
    </span>
  );
}

/** Align UI Tag: a quiet label, optionally with a leading icon. */
export function Tag({ icon, children, className, ...props }: HTMLAttributes<HTMLSpanElement> & { icon?: string }) {
  return (
    <span className={cn("inline-flex min-h-6 items-center gap-1 rounded-md bg-surface-1 px-2 py-0.5 text-label-xs text-muted-foreground ring-1 ring-line ring-inset", className)} {...props}>
      {icon ? <RiIcon className="text-sm text-soft-foreground" name={icon} /> : null}
      {children}
    </span>
  );
}

/* ---------------------------------------------------------------- divider -- */

export function Divider({ label, className }: { label?: ReactNode; className?: string }) {
  if (!label) return <hr className={cn("m-0 h-px border-0 bg-line", className)} />;
  return (
    <div className={cn("flex items-center gap-2.5 text-paragraph-xs text-soft-foreground", className)} role="separator">
      <span className="h-px flex-1 bg-line" />
      {label}
      <span className="h-px flex-1 bg-line" />
    </div>
  );
}

/* --------------------------------------------------------------- key icon -- */

/** Align UI's 40px icon box that leads a list row or a widget title. */
export function KeyIcon({ name, tone = "neutral", className }: { name: string; tone?: "neutral" | "primary" | "success" | "warning" | "danger"; className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid size-10 shrink-0 place-content-center rounded-full bg-surface-1 ring-1 ring-line ring-inset",
        tone === "neutral" && "text-muted-foreground",
        tone === "primary" && "text-primary",
        tone === "success" && "text-success",
        tone === "warning" && "text-warning",
        tone === "danger" && "text-danger",
        className,
      )}
    >
      <RiIcon className="text-xl" name={name} />
    </span>
  );
}
