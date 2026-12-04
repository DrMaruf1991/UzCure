/**
 * Align UI Alert (alignui alert.tsx): status × variant × size.
 *
 *   status   error · warning · success · information · feature
 *   variant  lighter (tinted ground, the default)  · light (stronger tint)
 *            filled (solid, white text)            · stroke (white card, md shadow)
 *   size     xsmall (8px pad, 12px text) · small (10px, 14px) · large (14px, title + body)
 *
 * The status icon leads, the text column follows, then optional actions and
 * a dismiss button. `role` is the caller's decision: "alert" interrupts a
 * screen reader and belongs only to something that just went wrong; a
 * standing notice is "status" or no role at all.
 */
import type { HTMLAttributes, ReactNode } from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { AlertCircle, AlertTriangle, CheckCircle2, Info, Sparkles, X } from "lucide-react";

import { cn } from "@/lib/utils";

const alertVariants = cva("grid w-full grid-cols-[auto_minmax(0,1fr)_auto] items-start", {
  variants: {
    status: { error: "", warning: "", success: "", information: "", feature: "" },
    variant: {
      lighter: "",
      light: "",
      filled: "text-on-solid",
      stroke: "bg-surface-1 text-foreground shadow-regular-md ring-1 ring-inset ring-line",
    },
    size: {
      xsmall: "gap-2 rounded-lg p-2 text-xs",
      small: "gap-2 rounded-lg px-2.5 py-2 text-sm",
      large: "gap-3 rounded-xl p-3.5 pb-4 text-sm",
    },
  },
  compoundVariants: [
    { variant: "lighter", status: "error", class: "bg-danger-soft text-danger-soft-foreground" },
    { variant: "lighter", status: "warning", class: "bg-warning-soft text-warning-soft-foreground" },
    { variant: "lighter", status: "success", class: "bg-success-soft text-success-soft-foreground" },
    { variant: "lighter", status: "information", class: "bg-primary-soft text-primary-soft-foreground" },
    { variant: "lighter", status: "feature", class: "bg-caution-soft text-caution-soft-foreground" },
    { variant: "light", status: "error", class: "bg-danger-soft text-danger-soft-foreground ring-1 ring-inset ring-danger/30" },
    { variant: "light", status: "warning", class: "bg-warning-soft text-warning-soft-foreground ring-1 ring-inset ring-warning/30" },
    { variant: "light", status: "success", class: "bg-success-soft text-success-soft-foreground ring-1 ring-inset ring-success/30" },
    { variant: "light", status: "information", class: "bg-primary-soft text-primary-soft-foreground ring-1 ring-inset ring-primary/30" },
    { variant: "light", status: "feature", class: "bg-caution-soft text-caution-soft-foreground ring-1 ring-inset ring-caution/30" },
    { variant: "filled", status: "error", class: "bg-danger-solid" },
    { variant: "filled", status: "warning", class: "bg-warning-solid" },
    { variant: "filled", status: "success", class: "bg-success-solid" },
    { variant: "filled", status: "information", class: "bg-brand-solid" },
    { variant: "filled", status: "feature", class: "bg-caution" },
  ],
  defaultVariants: { status: "information", variant: "lighter", size: "small" },
});

const ICONS = { error: AlertCircle, warning: AlertTriangle, success: CheckCircle2, information: Info, feature: Sparkles } as const;

/** Icon colour on the white (stroke) variant, where the text is neutral. */
const STROKE_ICON = {
  error: "text-danger",
  warning: "text-warning",
  success: "text-success",
  information: "text-primary",
  feature: "text-caution",
} as const;

export type AlertStatus = keyof typeof ICONS;

export function Alert({
  status = "information",
  variant = "lighter",
  size = "small",
  title,
  children,
  action,
  onDismiss,
  dismissLabel = "Dismiss",
  icon,
  className,
  ...props
}: Omit<HTMLAttributes<HTMLDivElement>, "title"> &
  VariantProps<typeof alertVariants> & {
    title?: ReactNode;
    action?: ReactNode;
    onDismiss?: () => void;
    dismissLabel?: string;
    /** Replace the status icon, or pass null for none. */
    icon?: ReactNode | null;
  }) {
  const resolvedStatus = status ?? "information";
  const Icon = ICONS[resolvedStatus];
  const iconSize = size === "xsmall" ? "size-4" : "size-5";
  return (
    <div className={cn(alertVariants({ status, variant, size }), className)} {...props}>
      {icon === null ? (
        <span />
      ) : (
        <span aria-hidden="true" className={cn("grid shrink-0 place-content-center", variant === "stroke" && STROKE_ICON[resolvedStatus])}>
          {icon ?? <Icon className={iconSize} />}
        </span>
      )}
      <div className={cn("min-w-0", size !== "large" && "flex flex-wrap items-baseline gap-x-2 gap-y-1")}>
        {title ? <p className={cn("font-medium", variant === "stroke" && "text-foreground")} data-alert-title="">{title}</p> : null}
        {children ? (
          <div className={cn(size === "large" && title ? "mt-1" : null, variant === "stroke" && "text-muted-foreground")} data-alert-body="">
            {children}
          </div>
        ) : null}
        {action ? <div className={cn("flex flex-wrap items-center gap-3", size === "large" ? "mt-2.5" : null)}>{action}</div> : null}
      </div>
      {onDismiss ? (
        <button
          type="button"
          onClick={onDismiss}
          aria-label={dismissLabel}
          title={dismissLabel}
          className="-m-2 grid size-10 place-content-center rounded-lg opacity-60 transition-opacity duration-200 hover:opacity-100"
        >
          <X aria-hidden="true" className={iconSize} />
        </button>
      ) : (
        <span />
      )}
    </div>
  );
}
