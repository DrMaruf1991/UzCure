/**
 * Inline chart marks for the patient pages.
 *
 * Colours resolve through the --uz-* custom properties rather than being
 * baked into markup, so a theme switch repaints without a re-render.
 *
 * These are pure functions of their props and hold no state, so they stay
 * server components.
 *
 * Sparkline and RiskDonut were removed: no route rendered them (import graph
 * and `grep` over src, e2e and scripts), and the donut announced an
 * English-only label. Restore from history with a real consumer and a
 * numerical oracle (FINAL ledger VIZ-002) rather than as idle inventory.
 */
import { cn } from "@/lib/utils";

export type Tone = "primary" | "success" | "warning" | "danger" | "violet";

const toneVar: Record<Tone, string> = {
  primary: "var(--uz-primary)",
  success: "var(--uz-success)",
  warning: "var(--uz-warning)",
  danger: "var(--uz-danger)",
  violet: "var(--uz-violet)",
};

/**
 * A horizontal proportion bar — completion, adherence, a score out of its
 * maximum. A 6px track (the workbench's thin bar) with the value printed at
 * its end; `showValue={false}` when the figure is already on the same line.
 */
export function ProgressBar({
  value,
  max = 100,
  tone = "primary",
  label,
  showValue = true,
  className,
}: {
  value: number;
  max?: number;
  tone?: Tone;
  label?: string;
  showValue?: boolean;
  className?: string;
}) {
  const pct = Math.max(0, Math.min(100, (value / (max || 1)) * 100));
  return (
    <div
      className={cn("flex min-w-0 items-center gap-3", className)}
      role="meter"
      aria-valuenow={Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label}
    >
      <div className="h-1.5 min-w-14 flex-1 overflow-hidden rounded-full bg-weak">
        <div
          className="h-full rounded-full transition-[width] duration-300 ease-out motion-reduce:transition-none"
          style={{ width: `${pct}%`, background: `hsl(${toneVar[tone]})` }}
        />
      </div>
      {showValue ? <span className="w-10 shrink-0 text-right text-label-sm text-foreground tabular-nums">{Math.round(pct)}%</span> : null}
    </div>
  );
}
