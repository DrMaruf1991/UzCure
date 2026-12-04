"use client";

/**
 * A longitudinal clinical trend, end to end: the frame, the five states, the
 * line, the readout and the table.
 *
 * This is what a screen renders. It takes a PARSED series (clinical-series.ts)
 * and localised copy; it performs no arithmetic on clinical values and it holds
 * no knowledge of any endpoint. The state it lands in is decided here, once, so
 * every trend chart in the product answers "nothing recorded", "one reading" and
 * "some rows unusable" the same way:
 *
 *   failed           the caller says the request failed, or the payload did not
 *                    meet its contract
 *   no-data-yet      zero plottable observations
 *   empty-by-design  exactly one observation — a trend needs two, so the honest
 *                    output is the number, and the number is what it ships
 *   partial          rows were unusable, or the readings do not share one scale
 *                    (two different `max` values are two different measurements
 *                    and must not share an axis)
 *   ready            everything the server sent is on screen
 *
 * The library is behind `next/dynamic` with `ssr: false`. That is deliberate on
 * two counts: the chart chunk never enters the bundle of a route that shows no
 * chart, and a chart whose width is only known after layout cannot be rendered
 * on the server without either guessing a width or shifting when it learns the
 * real one. The container reserves its height from the first paint, so the
 * placeholder and the chart occupy exactly the same box and the swap costs no
 * layout shift.
 */
import dynamic from "next/dynamic";
import { useMemo, useState } from "react";

import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { ChartFrame, type ChartState } from "./chart-frame";
import { ObservationTable } from "./observation-table";
import { domain as computeDomain, hasGap, type ParsedSeries } from "./clinical-series";

const LazyObservationLine = dynamic(() => import("./observation-line"), {
  ssr: false,
  loading: () => <div aria-hidden="true" className="uz-shimmer h-56 w-full rounded-xl bg-weak" />,
});

export type ObservationTrendProps = {
  chartId: string;
  title: string;
  question: string;
  timeframe: string;
  source: string;
  /** ISO timestamp of the read, or null while unknown. */
  readAt: string | null;
  series: ParsedSeries;
  failed: boolean;
  loading: boolean;
  onRetry?: () => void;
  emptyTitle?: string;
  emptyBody?: string;
};

export function ObservationTrend({
  chartId,
  title,
  question,
  timeframe,
  source,
  readAt,
  series,
  failed,
  loading,
  onRetry,
  emptyTitle,
  emptyBody,
}: ObservationTrendProps) {
  const { t, lang } = useLanguage();
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const { observations, unit, rejected } = series;
  const domain = useMemo(() => computeDomain(observations), [observations]);

  const dateLabels = useMemo(
    () => observations.map((o) => formatDateTime(lang, o.date, { day: "numeric", month: "short" }) || o.date),
    [observations, lang],
  );

  const valueText = useMemo(
    () => observations.map((o) => (unit ? `${o.value} ${unit}` : String(o.value))),
    [observations, unit],
  );

  const pointLabels = useMemo(
    () =>
      observations.map((o, i) =>
        fill(t("chartPointLabel", "{date}: {value}"), {
          date: formatDateTime(lang, o.date, { day: "numeric", month: "short", year: "numeric" }) || o.date,
          value: valueText[i],
        }),
      ),
    [observations, lang, t, valueText],
  );

  const state: ChartState = failed
    ? "failed"
    : loading
      ? "loading"
      : observations.length === 0
        ? "no-data-yet"
        : observations.length === 1
          ? "empty-by-design"
          : rejected > 0 || domain === null
            ? "partial"
            : "ready";

  const partialNote =
    domain === null && observations.length > 1
      ? t("chartMixedScales", "These readings were recorded on different scales, so they are not drawn as one line. The values are in the table below.")
      : rejected > 0
        ? fill(
            t("chartRejectedRows", "Readings in this period that carried no value: {count}. They are not shown, and they are not zeros."),
            { count: rejected },
          )
        : null;

  const freshness = readAt
    ? formatDateTime(lang, readAt, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) || readAt
    : t("chartFreshnessUnknown", "not recorded");

  const table = (
    <ObservationTable
      caption={title}
      empty={<p className="text-sm text-muted-foreground">{t("chartTableEmpty", "No readings to list.")}</p>}
      observations={observations}
      tableId={`${chartId}-table`}
      unit={unit}
    />
  );

  const legend =
    domain !== null && hasGap(observations) ? (
      <>
        <span className="inline-flex items-center gap-1.5">
          <svg aria-hidden="true" className="h-2 w-6" viewBox="0 0 24 8">
            <line stroke="hsl(var(--uz-primary))" strokeWidth="2" x1="0" x2="24" y1="4" y2="4" />
          </svg>
          {t("chartLegendSolid", "Readings on consecutive days")}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <svg aria-hidden="true" className="h-2 w-6" viewBox="0 0 24 8">
            <line stroke="hsl(var(--uz-primary))" strokeDasharray="4 4" strokeWidth="2" x1="0" x2="24" y1="4" y2="4" />
          </svg>
          {t("chartLegendDashed", "No measurement between these dates")}
        </span>
      </>
    ) : null;

  const scaleNote =
    domain?.fromServer === false && observations.length > 0
      ? t("chartScaleObserved", "The vertical axis runs from zero to the highest value recorded, because the source did not state a scale.")
      : null;

  return (
    <ChartFrame
      chartId={chartId}
      emptyBody={emptyBody}
      emptyTitle={emptyTitle}
      freshness={freshness}
      legend={
        legend || scaleNote ? (
          <>
            {legend}
            {scaleNote ? <span data-chart-scale-note="">{scaleNote}</span> : null}
          </>
        ) : null
      }
      onRetry={onRetry}
      partialNote={partialNote}
      question={question}
      readout={activeIndex !== null ? pointLabels[activeIndex] : null}
      source={source}
      state={state}
      table={table}
      timeframe={timeframe}
      title={title}
      unit={unit}
    >
      {state === "empty-by-design" ? (
        <p className="text-2xl font-semibold text-foreground [font-variant-numeric:tabular-nums]" data-chart-single-value={observations[0]?.value}>
          {valueText[0]}
          <span className="ms-2 align-middle text-sm font-normal text-muted-foreground">{dateLabels[0]}</span>
        </p>
      ) : null}

      {(state === "ready" || state === "partial") && domain !== null ? (
        <LazyObservationLine
          activeIndex={activeIndex}
          dateLabels={dateLabels}
          domain={domain}
          groupLabel={fill(t("chartCanvasLabel", "{title}. Readings: {count}. Use Tab to move between them."), {
            title,
            count: observations.length,
          })}
          observations={observations}
          onActiveChange={setActiveIndex}
          pointLabels={pointLabels}
        />
      ) : null}
    </ChartFrame>
  );
}
