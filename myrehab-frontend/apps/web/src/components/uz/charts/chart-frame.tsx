"use client";

/**
 * The frame every clinical chart is rendered inside. No screen draws a chart
 * without one, and no screen imports the chart library directly.
 *
 * It exists because the things that make a clinical chart safe are not part of
 * the chart. A line is just a line; what stops it misleading someone is the
 * title, the question it answers, the timeframe, the unit, where the numbers
 * came from and when, what the dashes mean, what is missing, and a table for the
 * reader who cannot see it. Those belong in one place, in four languages, or
 * they will be present on the first chart and absent on the ninth.
 *
 * THE FIVE STATES are a closed union, so a caller cannot forget one:
 *
 *   loading          the request is in flight
 *   no-data-yet      the server answered, and the answer is "nothing recorded".
 *                    This is a CORRECT answer and is designed as one — calm,
 *                    explicit, never a 0 and never an error.
 *   empty-by-design  there is data, and a chart is still the wrong shape for it.
 *                    A trend needs two observations; with one the honest output
 *                    is the number itself, and this state ships the number.
 *   partial          some of what the server sent could not be plotted. What can
 *                    be shown is shown, and what could not is SAID — never
 *                    silently dropped and never filled in.
 *   failed           the request failed, or the payload did not meet its
 *                    contract. Nothing is drawn; a retry is offered.
 *
 * ACCESSIBILITY. The canvas is a labelled group, every observation inside it is
 * focusable and carries its exact value in its accessible name, and the exact
 * value also appears in a polite live region on hover AND on keyboard focus —
 * the same text for both, so a keyboard user is not reading a second-class
 * summary. The table equivalent is always present in the DOM behind a
 * `<details>`, which is keyboard reachable and announced, so the numbers are
 * never only in a picture.
 *
 * MOTION. Nothing in a clinical chart animates. The mandate caps chart motion at
 * 200ms and forbids it outright on a value being read for a decision, which is
 * what every value in here is; and the library draws its line animation by
 * animating `stroke-dasharray`, the attribute this layer uses to mean "no
 * measurement between these dates". An animated solid segment would therefore
 * render dashed for the length of the animation. There is nothing left for
 * prefers-reduced-motion to switch off, which is the correct end state.
 */
import { useId, type ReactNode } from "react";
import { AlertTriangle, Inbox, Info } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";
import { Button } from "../primitives";

export type ChartState = "loading" | "no-data-yet" | "empty-by-design" | "partial" | "failed" | "ready";

export type ChartFrameProps = {
  /** Stable id — DOM hook for tests and the aria wiring. */
  chartId: string;
  state: ChartState;
  /** What this chart is. */
  title: string;
  /** THE QUESTION IT ANSWERS, in the reader's language. Required: a chart that
   *  answers no question is deleted, and making the author write it down is the
   *  cheapest way to find that out. */
  question: string;
  /** The window the data covers, already localised (e.g. "Last 30 days"). */
  timeframe: string;
  /** The unit the values carry, or null when the server sent none. */
  unit: string | null;
  /** Where the numbers came from — the endpoint, named for the reader. */
  source: string;
  /** When they were read. */
  freshness: string;
  /** The legend, including what a dashed segment means where one can occur. */
  legend?: ReactNode;
  /** Said in the `partial` state: what could not be shown, and why. */
  partialNote?: ReactNode;
  /** Said in `no-data-yet`. */
  emptyTitle?: string;
  emptyBody?: string;
  /** Said in `empty-by-design`, together with `children` (which is the number). */
  byDesignNote?: string;
  onRetry?: () => void;
  /** The exact value under the pointer or the keyboard focus, already formatted. */
  readout?: string | null;
  /** The accessible equivalent. Always rendered; never the only copy of a value. */
  table: ReactNode;
  /** The chart itself. */
  children?: ReactNode;
  className?: string;
};

export function ChartFrame({
  chartId,
  state,
  title,
  question,
  timeframe,
  unit,
  source,
  freshness,
  legend,
  partialNote,
  emptyTitle,
  emptyBody,
  byDesignNote,
  onRetry,
  readout,
  table,
  children,
  className,
}: ChartFrameProps) {
  const { t } = useLanguage();
  const titleId = useId();
  const questionId = useId();

  const meta = (
    <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" data-chart-meta="">
      <div className="flex gap-1">
        <dt className="font-medium">{t("chartTimeframe", "Timeframe")}</dt>
        <dd data-chart-timeframe="">{timeframe}</dd>
      </div>
      <div className="flex gap-1">
        <dt className="font-medium">{t("chartUnit", "Unit")}</dt>
        <dd data-chart-unit="">{unit ?? t("chartUnitNone", "not stated by the source")}</dd>
      </div>
      <div className="flex gap-1">
        <dt className="font-medium">{t("chartSource", "Source")}</dt>
        <dd data-chart-source="">{source}</dd>
      </div>
      <div className="flex gap-1">
        <dt className="font-medium">{t("chartFreshness", "Read")}</dt>
        <dd data-chart-freshness="">{freshness}</dd>
      </div>
    </dl>
  );

  return (
    <figure
      aria-labelledby={`${titleId} ${questionId}`}
      /* A clinical label never breaks mid-word — "adheren/ce", "Ўлчан/ган".
         `hyphens` and `overflow-wrap` are inherited properties, so declaring
         them once on the figure covers the title, the question, the legend, the
         metadata and the readout, and no future addition inside the frame can
         forget. `manual`, the CSS initial value, would behave correctly today
         and silently stop doing so the moment anything above sets
         `hyphens: auto`. */
      className={cn("uz-surface m-0 grid gap-3 p-4 sm:p-5 [hyphens:none] [overflow-wrap:normal]", className)}
      data-chart={chartId}
      data-chart-state={state}
    >
      <figcaption className="min-w-0">
        <h3 className="text-base font-medium text-foreground" id={titleId}>
          {title}
        </h3>
        <p className="mt-0.5 max-w-[70ch] text-sm text-muted-foreground" data-chart-question="" id={questionId}>
          {question}
        </p>
        {meta}
      </figcaption>

      {state === "loading" ? (
        <div aria-busy="true" className="grid gap-2" data-chart-body="loading" role="status">
          <span className="sr-only">{t("chartVizLoading", "Loading the chart")}</span>
          <div className="uz-shimmer h-56 rounded-xl bg-weak" />
        </div>
      ) : null}

      {state === "failed" ? (
        <div className="grid justify-items-start gap-2" data-chart-body="failed" role="alert">
          <p className="flex items-start gap-2 text-sm text-foreground">
            <AlertTriangle aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger" />
            {t("chartFailed", "This chart could not be loaded. Nothing was estimated or substituted.")}
          </p>
          {onRetry ? (
            <Button onClick={onRetry} size="sm" variant="secondary">
              {t("sharedStateRetry", "Try again")}
            </Button>
          ) : null}
        </div>
      ) : null}

      {state === "no-data-yet" ? (
        <div className="grid justify-items-start gap-1.5" data-chart-body="no-data-yet" role="status">
          <p className="flex items-start gap-2 font-medium text-foreground">
            <Inbox aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            {emptyTitle ?? t("chartNoDataTitle", "No measurements in this period.")}
          </p>
          <p className="max-w-[70ch] text-sm text-muted-foreground">
            {emptyBody ?? t("chartNoDataBody", "Nothing was recorded in this window. This is not a zero — it means no reading was taken.")}
          </p>
        </div>
      ) : null}

      {state === "empty-by-design" ? (
        <div className="grid justify-items-start gap-2" data-chart-body="empty-by-design">
          {children}
          <p className="flex max-w-[70ch] items-start gap-2 text-sm text-muted-foreground" role="note">
            <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            {byDesignNote ?? t("chartByDesign", "One reading is a value, not a trend. A line appears once there are two.")}
          </p>
        </div>
      ) : null}

      {state === "ready" || state === "partial" ? (
        <div className="grid gap-2" data-chart-body={state}>
          {state === "partial" && partialNote ? (
            <p className="flex max-w-[70ch] items-start gap-2 text-sm text-warning-soft-foreground" data-chart-partial="" role="note">
              <AlertTriangle aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              {partialNote}
            </p>
          ) : null}
          {children}
          {legend ? (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground" data-chart-legend="">
              {legend}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* The exact value under the pointer or the keyboard focus. Polite, so it
          never interrupts, and identical for mouse and keyboard. */}
      <p
        aria-live="polite"
        className="min-h-5 text-sm font-medium text-foreground [font-variant-numeric:tabular-nums]"
        data-chart-readout=""
      >
        {readout ?? ""}
      </p>

      {/* Nothing measured, nothing to list: the toggle appears with the readings (Patient 360 Astra R14). */}
      {state === "ready" || state === "partial" || state === "empty-by-design" ? (
      <details className="text-sm" data-chart-table="">
        <summary data-chart-table-toggle="" className="inline-flex min-h-10 cursor-pointer items-center rounded-lg px-2 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground">
          {t("chartShowTable", "Show these numbers as a table")}
        </summary>
        <div className="mt-2">{table}</div>
      </details>
      ) : null}
    </figure>
  );
}
